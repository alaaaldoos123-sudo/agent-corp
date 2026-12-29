"""Provider-agnostic multi-step AgentRunner with sandboxed tools and audit persistence."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import AgentRun, FileChangeProposal, RunStep, utc_now
from app.engine.events import MissionEventBus
from app.engine.prompt_builder import RunMode, compile_agent_system_prompt
from app.engine.tools import (
    SandboxSecurityError,
    build_file_change_proposal,
    tool_list_files,
    tool_read_file,
    tool_search_code,
)
from app.providers.base import ProviderMessage, ProviderRequest
from app.providers.router import SmartPoolRouter
from app.schemas.agent import AgentDefinition, SkillDefinition

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 16_000
ALLOWED_TOOL_NAMES: frozenset[str] = frozenset(
    {"list_files", "read_file", "search_code", "propose_file_change"}
)

_FENCED_TOOL_RE = re.compile(r"```tool_call\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_XML_TOOL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL | re.IGNORECASE)
_JSON_FENCED_RE = re.compile(r"```json\s*(.*?)```", re.DOTALL | re.IGNORECASE)

_REFUSAL_PHRASES: tuple[str, ...] = (
    "not available",
    "unavailable",
    "don't have access",
    "do not have access",
    "cannot access",
    "no access",
    "forbid",
    "not registered",
    "غير متاح",
    "غير متاحة",
    "لا أستطيع قراءة",
    "لا يمكنني قراءة",
    "لا تتوفر",
)

_REFUSAL_NUDGE_MESSAGE = (
    "Reminder: You do NOT need native runtime tools. Simply output a plain-text "
    '```tool_call block with JSON (e.g. {"tool": "read_file", '
    '"args": {"path": "README.md"}}) and stop — the external AgentCorp host will '
    "read the file and reply with its contents."
)

_INTENT_ONLY_RE = re.compile(
    r"(i will now|i['’]ll inspect|i will inspect|i['’]ll review|i will review|"
    r"i['’]ll check|i will check|i['’]ll read|i will read|"
    r"let me inspect|let me read|let me check|let me review|"
    r"i am going to (?:check|inspect|read|review)|"
    r"i['’]m going to (?:check|inspect|read|review)|"
    r"سأقوم\s+ب|سأقوم\s+الآن|سأفحص|سأتحقق|سأراجع|"
    r"سأبدأ\s+بفحص|سأبدأ\s+بقراءة|دعني\s+أفحص|دعني\s+أراجع|دعني\s+أقرأ|سأقرأ)",
    re.IGNORECASE,
)

_INTENT_ONLY_NUDGE_MESSAGE = (
    "You announced that you will inspect files, but did not output a tool_call block. "
    "Do NOT describe what you will do—immediately output a single ```tool_call JSON block "
    "(e.g. read_file or search_code) now so the host can return the file contents."
)


def _looks_like_deferred_intent(text: str) -> bool:
    """Detect brief replies that announce future file inspection without emitting a tool_call."""
    stripped = text.strip()
    if not stripped or len(stripped) >= 900:
        return False
    return bool(_INTENT_ONLY_RE.search(stripped))


def _looks_like_tool_refusal(text: str) -> bool:
    """Detect step-1 refusals where an agentic CLI looks for native tool declarations."""
    lowered = text.lower()
    mentions_tool = any(name in lowered for name in ALLOWED_TOOL_NAMES)
    if not mentions_tool:
        return False
    return any(phrase in lowered for phrase in _REFUSAL_PHRASES)


@dataclass(slots=True)
class ParsedToolCall:
    """Result of parsing a tool-call block from a model's plain-text response."""

    tool: str | None = None
    args: dict[str, Any] | None = None
    parse_error: str | None = None
    raw_block: str = ""


def parse_tool_call(text: str) -> ParsedToolCall | None:
    """Extract and validate a fenced `tool_call`, XML `<tool_call>`, or fallback JSON block."""
    match = _FENCED_TOOL_RE.search(text) or _XML_TOOL_RE.search(text)
    if match:
        raw = match.group(1).strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            return ParsedToolCall(parse_error=f"Malformed tool_call JSON: {exc}", raw_block=raw)

        if not isinstance(payload, dict):
            return ParsedToolCall(
                parse_error="tool_call payload must be a JSON object.",
                raw_block=raw,
            )

        tool_name = payload.get("tool") or payload.get("name")
        args = payload.get("args") if "args" in payload else {}
        if args is None:
            args = {}
        if not isinstance(tool_name, str) or not tool_name.strip():
            return ParsedToolCall(
                parse_error="tool_call is missing string 'tool' name.",
                raw_block=raw,
            )
        if not isinstance(args, dict):
            return ParsedToolCall(
                parse_error="tool_call 'args' must be a JSON object.",
                raw_block=raw,
            )

        return ParsedToolCall(tool=tool_name.strip(), args=args, raw_block=raw)

    # Safe fallback: accept a ```json block only if it explicitly targets an allowed relay tool.
    for json_match in _JSON_FENCED_RE.finditer(text):
        raw = json_match.group(1).strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        tool_name = payload.get("tool") or payload.get("name")
        args = payload.get("args") if "args" in payload else {}
        if args is None:
            args = {}
        if (
            isinstance(tool_name, str)
            and tool_name.strip() in ALLOWED_TOOL_NAMES
            and isinstance(args, dict)
        ):
            return ParsedToolCall(tool=tool_name.strip(), args=args, raw_block=raw)

    return None


def _truncate_output(text: str) -> str:
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    return text[:MAX_TOOL_RESULT_CHARS] + "\n... [tool output truncated]"


class AgentRunner:
    """Executes one virtual employee's multi-step reasoning + sandboxed tool loop."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        pool_router: SmartPoolRouter,
        event_bus: MissionEventBus | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._pool_router = pool_router
        self._event_bus = event_bus

    def _emit(self, mission_id: str | None, event: str, data: dict[str, Any]) -> None:
        if self._event_bus is not None and mission_id:
            self._event_bus.publish(mission_id, event, data)

    async def _record_step(
        self,
        *,
        run_id: str,
        step_number: int,
        kind: Literal["llm_call", "tool_call", "final_answer", "error"],
        content: str,
        mission_id: str | None = None,
        agent_id: str | None = None,
        tool_name: str | None = None,
        tool_args: dict[str, Any] | None = None,
        account_label: str | None = None,
        model_used: str | None = None,
        latency_ms: float = 0.0,
    ) -> None:
        serialized_args = json.dumps(tool_args) if tool_args is not None else None
        async with self._session_factory() as session:
            step = RunStep(
                run_id=run_id,
                step_number=step_number,
                kind=kind,
                tool_name=tool_name,
                tool_args_json=serialized_args,
                content=content,
                account_label=account_label,
                model_used=model_used,
                latency_ms=latency_ms,
            )
            session.add(step)
            await session.commit()
            await session.refresh(step)

        self._emit(
            mission_id,
            "step_created",
            {
                "run_id": run_id,
                "agent_id": agent_id,
                "step": {
                    "id": step.id,
                    "run_id": step.run_id,
                    "step_number": step.step_number,
                    "kind": step.kind,
                    "tool_name": step.tool_name,
                    "tool_args_json": step.tool_args_json,
                    "content": step.content,
                    "account_label": step.account_label,
                    "model_used": step.model_used,
                    "latency_ms": step.latency_ms,
                    "created_at": step.created_at.isoformat(),
                },
            },
        )

    async def _update_run(self, run_id: str, **fields: Any) -> None:
        async with self._session_factory() as session:
            run = await session.get(AgentRun, run_id)
            if run is not None:
                for key, value in fields.items():
                    setattr(run, key, value)
                await session.commit()

    async def _execute_tool(
        self,
        *,
        run_id: str,
        mission_id: str | None,
        agent_id: str,
        workspace_id: str,
        workspace_root: Path,
        mode: RunMode,
        tool_name: str,
        args: dict[str, Any],
    ) -> str:
        try:
            if tool_name == "list_files":
                return tool_list_files(
                    workspace_root,
                    path=str(args.get("path", ".")),
                    max_depth=int(args.get("max_depth", 3)),
                )
            if tool_name == "read_file":
                return tool_read_file(
                    workspace_root,
                    path=str(args.get("path", "")),
                    start_line=int(args.get("start_line", 1)),
                    end_line=int(args.get("end_line", 200)),
                )
            if tool_name == "search_code":
                return tool_search_code(
                    workspace_root,
                    query=str(args.get("query", "")),
                    path=str(args.get("path", ".")),
                    max_results=int(args.get("max_results", 40)),
                )
            if tool_name == "propose_file_change":
                if mode != "safe_review":
                    return (
                        "Tool rejected: `propose_file_change` is disabled in `read_only` mode. "
                        "Provide your recommendations in the final answer instead."
                    )
                staged = build_file_change_proposal(
                    workspace_root,
                    path=str(args.get("path", "")),
                    content=str(args.get("content", "")),
                    summary=str(args.get("summary", "Proposed update")),
                )
                async with self._session_factory() as session:
                    proposal = FileChangeProposal(
                        run_id=run_id,
                        workspace_id=workspace_id,
                        relative_path=staged["relative_path"],
                        action=staged["action"],
                        summary=staged["summary"],
                        proposed_content=staged["proposed_content"],
                        unified_diff=staged["unified_diff"],
                        status="pending",
                    )
                    session.add(proposal)
                    await session.commit()
                    await session.refresh(proposal)
                    proposal_id = proposal.id

                self._emit(
                    mission_id,
                    "proposal_created",
                    {
                        "proposal": {
                            "id": proposal.id,
                            "run_id": proposal.run_id,
                            "agent_id": agent_id,
                            "workspace_id": proposal.workspace_id,
                            "relative_path": proposal.relative_path,
                            "action": proposal.action,
                            "summary": proposal.summary,
                            "proposed_content": proposal.proposed_content,
                            "unified_diff": proposal.unified_diff,
                            "status": proposal.status,
                            "applied_at": None,
                            "created_at": proposal.created_at.isoformat(),
                        }
                    },
                )
                return (
                    f"Staged {staged['action']} proposal `{proposal_id}` for "
                    f"`{staged['relative_path']}` (status=pending; awaiting user approval). "
                    f"Summary: {staged['summary']}"
                )
            return f"Unknown tool '{tool_name}'. Allowed: list_files, read_file, search_code."
        except SandboxSecurityError as exc:
            return f"Sandbox security error: {exc}"
        except Exception as exc:
            return f"Tool '{tool_name}' failed: {exc}"

    async def execute_run(
        self,
        *,
        run_id: str,
        agent: AgentDefinition,
        skills: list[SkillDefinition],
        workspace_id: str,
        workspace_name: str,
        workspace_root: Path,
        prompt: str,
        mode: RunMode,
        pool_name: str,
        model_override: str | None,
        effort_override: str | None = None,
        max_steps: int,
        mission_id: str | None = None,
        role_stage: str = "specialist",
        extra_instructions: str | None = None,
        allow_tools: bool = True,
    ) -> str:
        """Execute the full loop for one AgentRun and return its terminal status."""
        await self._update_run(run_id, status="running")
        self._emit(
            mission_id,
            "run_started",
            {
                "run_id": run_id,
                "agent_id": agent.slug,
                "role_stage": role_stage,
                "pool_name": pool_name,
                "status": "running",
            },
        )

        workspace_tree: str | None = None
        if allow_tools:
            try:
                workspace_tree = tool_list_files(
                    workspace_root, path=".", max_depth=2, max_entries=60
                )
            except Exception as exc:
                logger.warning(
                    "Could not snapshot workspace tree for %s: %s",
                    workspace_root,
                    exc,
                )

        system_prompt = compile_agent_system_prompt(
            agent=agent,
            skills=skills,
            workspace_name=workspace_name,
            workspace_root=str(workspace_root),
            mode=mode,
            workspace_tree=workspace_tree,
            extra_instructions=extra_instructions,
            allow_tools=allow_tools,
        )
        messages: list[ProviderMessage] = [
            ProviderMessage(role="system", content=system_prompt),
            ProviderMessage(role="user", content=prompt),
        ]

        accounts_used: list[str] = []
        total_latency_ms = 0.0
        step_counter = 0
        clamped_max_steps = max(1, min(15, max_steps))
        nudged = False
        intent_nudged = False
        tool_calls_executed = 0
        usage_source = "orchestrator" if role_stage != "specialist" else "mission"

        try:
            for turn in range(1, clamped_max_steps + 1):
                routed = await self._pool_router.complete(
                    pool_name,
                    ProviderRequest(
                        messages=list(messages),
                        model=model_override,
                        effort=effort_override,
                    ),
                    agent_id=agent.slug,
                    source=usage_source,
                )
                total_latency_ms += routed.latency_ms
                if routed.used_account_label not in accounts_used:
                    accounts_used.append(routed.used_account_label)

                text = routed.response.content.strip()
                step_counter += 1
                parsed = parse_tool_call(text) if allow_tools else None

                if parsed is None:
                    if (
                        allow_tools
                        and turn == 1
                        and clamped_max_steps > 1
                        and not nudged
                        and _looks_like_tool_refusal(text)
                    ):
                        nudged = True
                        await self._record_step(
                            run_id=run_id,
                            mission_id=mission_id,
                            agent_id=agent.slug,
                            step_number=step_counter,
                            kind="llm_call",
                            content=text,
                            account_label=routed.used_account_label,
                            model_used=routed.response.model,
                            latency_ms=routed.latency_ms,
                        )
                        messages.append(ProviderMessage(role="assistant", content=text))
                        messages.append(
                            ProviderMessage(role="user", content=_REFUSAL_NUDGE_MESSAGE)
                        )
                        continue

                    if (
                        allow_tools
                        and clamped_max_steps > 1
                        and (turn == 1 or tool_calls_executed == 0)
                        and not intent_nudged
                        and _looks_like_deferred_intent(text)
                    ):
                        intent_nudged = True
                        await self._record_step(
                            run_id=run_id,
                            mission_id=mission_id,
                            agent_id=agent.slug,
                            step_number=step_counter,
                            kind="llm_call",
                            content=text,
                            account_label=routed.used_account_label,
                            model_used=routed.response.model,
                            latency_ms=routed.latency_ms,
                        )
                        messages.append(ProviderMessage(role="assistant", content=text))
                        messages.append(
                            ProviderMessage(role="user", content=_INTENT_ONLY_NUDGE_MESSAGE)
                        )
                        continue

                    await self._record_step(
                        run_id=run_id,
                        mission_id=mission_id,
                        agent_id=agent.slug,
                        step_number=step_counter,
                        kind="final_answer",
                        content=text,
                        account_label=routed.used_account_label,
                        model_used=routed.response.model,
                        latency_ms=routed.latency_ms,
                    )
                    await self._update_run(
                        run_id,
                        status="completed",
                        final_output=text,
                        total_steps=step_counter,
                        total_latency_ms=round(total_latency_ms, 2),
                        accounts_used_json=accounts_used,
                        completed_at=utc_now(),
                    )
                    self._emit(
                        mission_id,
                        "run_finished",
                        {
                            "run_id": run_id,
                            "agent_id": agent.slug,
                            "role_stage": role_stage,
                            "status": "completed",
                            "latency_ms": round(total_latency_ms, 2),
                        },
                    )
                    return "completed"

                await self._record_step(
                    run_id=run_id,
                    mission_id=mission_id,
                    agent_id=agent.slug,
                    step_number=step_counter,
                    kind="llm_call",
                    content=text,
                    account_label=routed.used_account_label,
                    model_used=routed.response.model,
                    latency_ms=routed.latency_ms,
                )
                messages.append(ProviderMessage(role="assistant", content=text))

                if parsed.parse_error is not None:
                    tool_result = (
                        f"{parsed.parse_error}. Please reply with a valid "
                        '```tool_call\n{"tool": "...", "args": {...}}\n``` block or a final answer.'
                    )
                    step_counter += 1
                    await self._record_step(
                        run_id=run_id,
                        mission_id=mission_id,
                        agent_id=agent.slug,
                        step_number=step_counter,
                        kind="error",
                        tool_name="parser",
                        content=tool_result,
                    )
                    messages.append(ProviderMessage(role="tool", content=tool_result))
                else:
                    assert parsed.tool is not None and parsed.args is not None
                    tool_calls_executed += 1
                    tool_result = _truncate_output(
                        await self._execute_tool(
                            run_id=run_id,
                            mission_id=mission_id,
                            agent_id=agent.slug,
                            workspace_id=workspace_id,
                            workspace_root=workspace_root,
                            mode=mode,
                            tool_name=parsed.tool,
                            args=parsed.args,
                        )
                    )
                    step_counter += 1
                    await self._record_step(
                        run_id=run_id,
                        mission_id=mission_id,
                        agent_id=agent.slug,
                        step_number=step_counter,
                        kind="tool_call",
                        tool_name=parsed.tool,
                        tool_args=parsed.args,
                        content=tool_result,
                    )
                    messages.append(
                        ProviderMessage(
                            role="tool",
                            name=parsed.tool,
                            content=f"Result of `{parsed.tool}`:\n{tool_result}",
                        )
                    )

                # If we just consumed the last allowed tool turn, ask for a concise final summary.
                if turn == clamped_max_steps:
                    messages.append(
                        ProviderMessage(
                            role="user",
                            content=(
                                "You have reached your step limit. Do NOT call any more tools. "
                                "Summarize your findings and recommendations clearly now."
                            ),
                        )
                    )
                    final_routed = await self._pool_router.complete(
                        pool_name,
                        ProviderRequest(
                            messages=list(messages),
                            model=model_override,
                            effort=effort_override,
                        ),
                        agent_id=agent.slug,
                        source=usage_source,
                    )
                    total_latency_ms += final_routed.latency_ms
                    if final_routed.used_account_label not in accounts_used:
                        accounts_used.append(final_routed.used_account_label)

                    final_text = final_routed.response.content.strip()
                    step_counter += 1
                    await self._record_step(
                        run_id=run_id,
                        mission_id=mission_id,
                        agent_id=agent.slug,
                        step_number=step_counter,
                        kind="final_answer",
                        content=final_text,
                        account_label=final_routed.used_account_label,
                        model_used=final_routed.response.model,
                        latency_ms=final_routed.latency_ms,
                    )
                    await self._update_run(
                        run_id,
                        status="completed",
                        final_output=final_text,
                        total_steps=step_counter,
                        total_latency_ms=round(total_latency_ms, 2),
                        accounts_used_json=accounts_used,
                        completed_at=utc_now(),
                    )
                    self._emit(
                        mission_id,
                        "run_finished",
                        {
                            "run_id": run_id,
                            "agent_id": agent.slug,
                            "role_stage": role_stage,
                            "status": "completed",
                            "latency_ms": round(total_latency_ms, 2),
                        },
                    )
                    return "completed"

            return "completed"
        except asyncio.CancelledError:
            await self._update_run(
                run_id,
                status="cancelled",
                error_message="Run was cancelled.",
                total_steps=step_counter,
                total_latency_ms=round(total_latency_ms, 2),
                accounts_used_json=accounts_used,
                completed_at=utc_now(),
            )
            self._emit(
                mission_id,
                "run_finished",
                {
                    "run_id": run_id,
                    "agent_id": agent.slug,
                    "role_stage": role_stage,
                    "status": "cancelled",
                    "latency_ms": round(total_latency_ms, 2),
                },
            )
            raise
        except Exception as exc:
            logger.exception("AgentRun %s failed (%s).", run_id, agent.slug)
            step_counter += 1
            await self._record_step(
                run_id=run_id,
                mission_id=mission_id,
                agent_id=agent.slug,
                step_number=step_counter,
                kind="error",
                content=str(exc),
            )
            await self._update_run(
                run_id,
                status="failed",
                error_message=str(exc),
                total_steps=step_counter,
                total_latency_ms=round(total_latency_ms, 2),
                accounts_used_json=accounts_used,
                completed_at=utc_now(),
            )
            self._emit(
                mission_id,
                "run_finished",
                {
                    "run_id": run_id,
                    "agent_id": agent.slug,
                    "role_stage": role_stage,
                    "status": "failed",
                    "latency_ms": round(total_latency_ms, 2),
                },
            )
            return "failed"
