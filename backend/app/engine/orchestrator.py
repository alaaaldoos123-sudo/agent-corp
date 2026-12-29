"""Abstract orchestration contracts for sequential and parallel execution (Phases 2 & 3)."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from app.db.models import ExecutionMode, TaskStatus
from app.schemas.agent import AgentDefinition

__all__ = [
    "ExecutionMode",
    "SubTaskSpec",
    "OrchestrationPlan",
    "ExecutionResult",
    "BaseOrchestrator",
    "DelegatedTask",
    "DelegationPlan",
    "parse_delegation_plan",
    "validate_or_fallback_plan",
    "build_lead_planning_instructions",
    "build_specialist_task_prompt",
    "build_lead_synthesis_prompt",
    "build_follow_up_context",
]


class SubTaskSpec(BaseModel):
    """Planned subtask assigned to an agent persona with optional file scope."""

    key: str
    title: str
    prompt: str
    assigned_agent_slug: str
    depends_on: list[str] = Field(default_factory=list)
    file_scope: list[str] = Field(default_factory=list)


class OrchestrationPlan(BaseModel):
    """Dependency-aware execution plan produced by a planner before running subtasks."""

    goal: str
    execution_mode: ExecutionMode
    subtasks: list[SubTaskSpec] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExecutionResult(BaseModel):
    """Normalized outcome returned after executing a TaskRun."""

    task_id: str
    status: TaskStatus
    summary: str | None = None
    error_message: str | None = None
    branch_name: str | None = None
    worktree_path: str | None = None
    token_usage: dict[str, Any] | None = None


class BaseOrchestrator(ABC):
    """Abstract orchestrator interface decoupled from provider accounts and HTTP routes."""

    @abstractmethod
    async def create_plan(
        self,
        project_id: str,
        goal: str,
        execution_mode: ExecutionMode = ExecutionMode.SEQUENTIAL,
    ) -> OrchestrationPlan:
        """Decompose a project goal into an ordered or parallelizable subtask plan."""

    @abstractmethod
    async def execute_task(
        self,
        task_id: str,
        mode: ExecutionMode = ExecutionMode.SEQUENTIAL,
    ) -> ExecutionResult:
        """Run a TaskRun through its assigned agent persona and resolved account pool."""

    @abstractmethod
    async def cancel_task(self, task_id: str) -> bool:
        """Request cooperative cancellation of an active or queued TaskRun."""


# ---------------------------------------------------------------------------
# Phase 3: Auto-Orchestrator (Tech Lead Mode) & Follow-up Context Builders
# ---------------------------------------------------------------------------

_PLAN_FENCED_RE = re.compile(r"```delegation_plan\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_PLAN_XML_RE = re.compile(
    r"<delegation_plan>\s*(.*?)\s*</delegation_plan>",
    re.DOTALL | re.IGNORECASE,
)
_JSON_BLOCK_RE = re.compile(r"```json\s*(.*?)```", re.DOTALL | re.IGNORECASE)

MAX_SPECIALIST_EXCERPT_CHARS = 2_000
MAX_FOLLOW_UP_CONTEXT_CHARS = 4_000


class DelegatedTask(BaseModel):
    """Single specialist subtask produced by Atlas (`planner`) in orchestrated mode."""

    agent_id: str
    title: str
    task_prompt: str
    focus_files: list[str] = Field(default_factory=list)


class DelegationPlan(BaseModel):
    """Structured delegation plan coordinating parallel specialist runs."""

    overview: str = ""
    tasks: list[DelegatedTask] = Field(default_factory=list)
    used_fallback: bool = False


def _coerce_plan_payload(payload: Any) -> DelegationPlan | None:
    if not isinstance(payload, dict):
        return None
    raw_tasks = payload.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        return None
    overview = str(payload.get("overview") or "").strip()
    tasks: list[DelegatedTask] = []
    for item in raw_tasks:
        if not isinstance(item, dict):
            continue
        agent_id = str(item.get("agent_id") or "").strip()
        task_prompt = str(item.get("task_prompt") or item.get("prompt") or "").strip()
        title = str(item.get("title") or "").strip() or f"Task for {agent_id}"
        if not agent_id or not task_prompt:
            continue
        raw_focus = item.get("focus_files")
        focus_files = (
            [str(f).strip() for f in raw_focus if str(f).strip()]
            if isinstance(raw_focus, list)
            else []
        )
        tasks.append(
            DelegatedTask(
                agent_id=agent_id,
                title=title[:180],
                task_prompt=task_prompt,
                focus_files=focus_files[:20],
            )
        )
    if not tasks:
        return None
    return DelegationPlan(overview=overview, tasks=tasks, used_fallback=False)


def parse_delegation_plan(text: str) -> DelegationPlan | None:
    """Extract a `DelegationPlan` from fenced `delegation_plan`, XML, or JSON block."""
    match = _PLAN_FENCED_RE.search(text) or _PLAN_XML_RE.search(text)
    if match:
        try:
            payload = json.loads(match.group(1).strip())
        except json.JSONDecodeError:
            return None
        return _coerce_plan_payload(payload)

    for json_match in _JSON_BLOCK_RE.finditer(text):
        try:
            payload = json.loads(json_match.group(1).strip())
        except json.JSONDecodeError:
            continue
        plan = _coerce_plan_payload(payload)
        if plan is not None:
            return plan
    return None


def validate_or_fallback_plan(
    parsed: DelegationPlan | None,
    allowed_agents: list[AgentDefinition],
    original_prompt: str,
    *,
    fallback_default_all: bool = False,
) -> DelegationPlan:
    """Keep only valid tasks for allowed specialists, falling back cleanly if empty."""
    allowed_slugs = {agent.slug for agent in allowed_agents}
    valid_tasks: list[DelegatedTask] = []
    if parsed is not None:
        seen_pairs: set[tuple[str, str]] = set()
        for task in parsed.tasks:
            if task.agent_id not in allowed_slugs:
                continue
            key = (task.agent_id, task.task_prompt[:120])
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            valid_tasks.append(task)

    if valid_tasks:
        return DelegationPlan(
            overview=parsed.overview if parsed else "",
            tasks=valid_tasks,
            used_fallback=False,
        )

    if fallback_default_all:
        defaults = [a for a in allowed_agents if a.slug in ("code_reviewer", "security_auditor")]
        fallback_agents = defaults or allowed_agents[:2]
    else:
        fallback_agents = allowed_agents

    fallback_tasks = [
        DelegatedTask(
            agent_id=agent.slug,
            title=f"{agent.role_title} review",
            task_prompt=original_prompt.strip(),
            focus_files=[],
        )
        for agent in fallback_agents
    ]
    return DelegationPlan(
        overview="Fallback direct specialist delegation.",
        tasks=fallback_tasks,
        used_fallback=True,
    )


def build_lead_planning_instructions(
    specialists: list[AgentDefinition],
    mode: str,
) -> str:
    """Build planning-stage instructions so `planner` outputs a `delegation_plan` block."""
    roster_lines = [
        f"- `{a.slug}` — **{a.name}** ({a.role_title}, {a.department})"
        for a in specialists
    ]
    roster_text = "\n".join(roster_lines) or "- (none)"
    return (
        "You are acting as the **Tech Lead (Planning Stage)**.\n"
        f"Requested execution mode for specialists: `{mode}`.\n\n"
        "Available specialists you may delegate to (use ONLY these `agent_id` values):\n"
        f"{roster_text}\n\n"
        "Instructions:\n"
        "1. If you need to verify project structure or specific files, make 1–2 targeted "
        "`tool_call` requests (`read_file` / `search_code`) first.\n"
        "2. Do NOT perform the entire specialist implementation yourself.\n"
        "3. When ready, output a SINGLE fenced `delegation_plan` JSON block assigning "
        "clear, non-overlapping sub-tasks to the most relevant specialists:\n"
        "```delegation_plan\n"
        "{\n"
        '  "overview": "Brief strategy explaining how the work is divided",\n'
        '  "tasks": [\n'
        "    {\n"
        f'      "agent_id": "{specialists[0].slug if specialists else "code_reviewer"}",\n'
        '      "title": "Short subtask title",\n'
        '      "task_prompt": "Specific instructions for this specialist",\n'
        '      "focus_files": ["path/to/file.py"]\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "```\n"
        "Match the user's language (e.g., Arabic or English) inside `overview`, `title`, and "
        "`task_prompt`."
    )


def build_specialist_task_prompt(original_goal: str, task: DelegatedTask) -> str:
    """Combine the overall goal with the specialist's tailored delegated assignment."""
    focus_section = (
        "\n- **Focus Files:** " + ", ".join(f"`{f}`" for f in task.focus_files)
        if task.focus_files
        else ""
    )
    return (
        f"## Overall Team Goal\n{original_goal.strip()}\n\n"
        f"## Your Delegated Assignment: {task.title}\n"
        f"{task.task_prompt.strip()}{focus_section}\n\n"
        "Stay focused on your assignment and ground every claim in inspected workspace files."
    )


def build_lead_synthesis_prompt(
    original_goal: str,
    plan: DelegationPlan,
    specialist_runs: list[dict[str, Any]],
    proposals: list[dict[str, Any]],
) -> str:
    """Build the no-tools Executive Summary synthesis prompt for `planner`."""
    sections: list[str] = [
        f"## Original Goal\n{original_goal.strip()}",
    ]
    if plan.overview:
        sections.append(f"## Delegation Overview\n{plan.overview.strip()}")

    run_blocks: list[str] = []
    for run in specialist_runs:
        agent_id = run.get("agent_id", "unknown")
        status = run.get("status", "unknown")
        output = str(run.get("final_output") or run.get("error_message") or "(no output)").strip()
        if len(output) > MAX_SPECIALIST_EXCERPT_CHARS:
            output = output[:MAX_SPECIALIST_EXCERPT_CHARS] + "\n... [excerpt truncated]"
        run_blocks.append(f"### Specialist `{agent_id}` (status: `{status}`)\n{output}")
    sections.append("## Specialist Reports\n" + "\n\n".join(run_blocks))

    if proposals:
        prop_lines = [
            (
                f"- `{p.get('relative_path')}` ({p.get('action')}, "
                f"status=`{p.get('status')}`, by=`{p.get('agent_id') or 'specialist'}`): "
                f"{p.get('summary')}"
            )
            for p in proposals
        ]
        sections.append("## Proposed File Changes\n" + "\n".join(prop_lines))
    else:
        sections.append("## Proposed File Changes\n(None staged.)")

    sections.append(
        "## Your Task\n"
        "Write ONE concise, structured **Executive Summary** in Markdown synthesizing all "
        "specialist findings, highest-priority issues, proposed file changes (including any "
        "conflicting edits to the same file), and concrete recommended next steps.\n"
        "Match the user's language (Arabic or English). Do NOT output any `tool_call` or "
        "`delegation_plan` blocks."
    )
    return "\n\n".join(sections)


def build_follow_up_context(
    prior_mission: dict[str, Any],
    new_prompt: str,
    next_iteration: int,
) -> str:
    """Build compact prior-iteration context prepended to a follow-up mission prompt."""
    parts: list[str] = [
        f"## Prior Iteration Context (Iteration #{prior_mission.get('iteration_number', 1)})",
        f"**Previous Goal:** {str(prior_mission.get('prompt') or '').strip()}",
    ]

    exec_summary = str(prior_mission.get("executive_summary") or "").strip()
    if exec_summary:
        parts.append(f"**Previous Executive Summary:**\n{exec_summary[:2200]}")
    else:
        run_excerpts: list[str] = []
        for run in prior_mission.get("runs") or []:
            if run.get("role_stage") == "lead_plan":
                continue
            out = str(run.get("final_output") or "").strip()
            if out:
                run_excerpts.append(f"- `{run.get('agent_id')}`: {out[:600]}")
        if run_excerpts:
            parts.append("**Previous Agent Summaries:**\n" + "\n".join(run_excerpts))

    proposals = prior_mission.get("proposals") or []
    if proposals:
        prop_lines = [
            f"- `{p.get('relative_path')}` ({p.get('action')}, status=`{p.get('status')}`): "
            f"{p.get('summary')}"
            for p in proposals[:20]
        ]
        parts.append("**Previous File Proposals:**\n" + "\n".join(prop_lines))

    context_block = "\n\n".join(parts)
    if len(context_block) > MAX_FOLLOW_UP_CONTEXT_CHARS:
        context_block = context_block[:MAX_FOLLOW_UP_CONTEXT_CHARS] + "\n... [context truncated]"

    return (
        f"{context_block}\n\n"
        f"## Follow-Up Instruction (Iteration #{next_iteration})\n{new_prompt.strip()}"
    )
