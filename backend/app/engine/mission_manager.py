"""Parallel & Auto-Orchestrated TeamMission coordinator with follow-up threads & SSE events."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.db.models import (
    AgentBinding,
    AgentRun,
    TeamMission,
    Workspace,
    utc_now,
)
from app.engine.agent_loader import AgentLoader
from app.engine.events import MissionEventBus
from app.engine.orchestrator import (
    DelegationPlan,
    build_follow_up_context,
    build_lead_planning_instructions,
    build_lead_synthesis_prompt,
    build_specialist_task_prompt,
    parse_delegation_plan,
    validate_or_fallback_plan,
)
from app.engine.prompt_builder import RunMode
from app.engine.runner import AgentRunner
from app.providers.base import ProviderMessage, ProviderRequest
from app.providers.router import SmartPoolRouter
from app.schemas.agent import AgentDefinition, SkillDefinition

logger = logging.getLogger(__name__)

ExecutionStrategy = Literal["direct_parallel", "orchestrated"]

_PLAN_RETRY_PROMPT = (
    "Your previous reply did not contain a valid `delegation_plan` JSON block. "
    "Do NOT call any tools. Reply ONLY with a single fenced block:\n"
    "```delegation_plan\n"
    '{"overview": "...", "tasks": [{"agent_id": "...", "title": "...", '
    '"task_prompt": "...", "focus_files": []}]}\n'
    "```"
)


class MissionManager:
    """Launches and monitors concurrent direct or auto-orchestrated TeamMissions."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        pool_router: SmartPoolRouter,
        agent_loader: AgentLoader,
        event_bus: MissionEventBus | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._pool_router = pool_router
        self._agent_loader = agent_loader
        self._event_bus = event_bus
        self._runner = AgentRunner(
            session_factory=session_factory,
            pool_router=pool_router,
            event_bus=event_bus,
        )
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def _emit(self, mission_id: str, event: str, data: dict[str, Any]) -> None:
        if self._event_bus is not None:
            self._event_bus.publish(mission_id, event, data)

    def _resolve_agent(self, agent_id: str) -> AgentDefinition:
        for agent in self._agent_loader.agents:
            if agent.slug == agent_id:
                return agent
        raise LookupError(f"Agent blueprint '{agent_id}' was not found.")

    def _resolve_skills(self, skill_slugs: list[str]) -> list[SkillDefinition]:
        by_slug = {skill.slug: skill for skill in self._agent_loader.skills}
        return [by_slug[slug] for slug in skill_slugs if slug in by_slug]

    def _binding_tuple(
        self,
        agent: AgentDefinition,
        bindings_by_id: dict[str, AgentBinding],
    ) -> tuple[list[SkillDefinition], str, str | None, str | None, int]:
        binding = bindings_by_id.get(agent.slug)
        pool_name = binding.target_pool_name if binding else "default"
        model_override = binding.model_override if binding else agent.model_override
        effort_override = binding.effort_override if binding else agent.effort_override
        skill_slugs = (
            list(binding.enabled_skills_json)
            if binding is not None
            else list(agent.skills)
        )
        max_steps = binding.max_steps if binding else 6
        return (
            self._resolve_skills(skill_slugs),
            pool_name,
            model_override,
            effort_override,
            max_steps,
        )

    async def launch_mission(
        self,
        *,
        workspace_id: str,
        prompt: str,
        agent_ids: list[str],
        mode: RunMode = "safe_review",
        execution_strategy: ExecutionStrategy = "direct_parallel",
        parent_mission_id: str | None = None,
        iteration_number: int = 1,
        effective_prompt: str | None = None,
    ) -> str:
        """Persist a TeamMission and start either direct parallel or orchestrated execution."""
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("Mission prompt cannot be empty.")
        run_prompt = (effective_prompt or clean_prompt).strip()
        deduped_ids = list(dict.fromkeys(aid.strip() for aid in agent_ids if aid.strip()))

        if execution_strategy == "direct_parallel":
            if not deduped_ids:
                raise ValueError("Select at least one virtual employee to launch a mission.")
            return await self._launch_direct_parallel(
                workspace_id=workspace_id,
                prompt=clean_prompt,
                run_prompt=run_prompt,
                agent_ids=deduped_ids,
                mode=mode,
                parent_mission_id=parent_mission_id,
                iteration_number=iteration_number,
            )

        return await self._launch_orchestrated(
            workspace_id=workspace_id,
            prompt=clean_prompt,
            run_prompt=run_prompt,
            requested_agent_ids=deduped_ids,
            mode=mode,
            parent_mission_id=parent_mission_id,
            iteration_number=iteration_number,
        )

    async def _launch_direct_parallel(
        self,
        *,
        workspace_id: str,
        prompt: str,
        run_prompt: str,
        agent_ids: list[str],
        mode: RunMode,
        parent_mission_id: str | None,
        iteration_number: int,
    ) -> str:
        agents = [self._resolve_agent(aid) for aid in agent_ids]

        async with self._session_factory() as session:
            workspace = await session.get(Workspace, workspace_id)
            if workspace is None:
                raise LookupError(f"Workspace '{workspace_id}' was not found.")
            ws_name = workspace.name
            ws_root = Path(workspace.root_path)

            bindings_result = await session.execute(
                select(AgentBinding).where(AgentBinding.agent_id.in_(agent_ids))
            )
            bindings_by_id = {b.agent_id: b for b in bindings_result.scalars().all()}

            mission = TeamMission(
                workspace_id=workspace_id,
                prompt=prompt,
                mode=mode,
                status="running",
                execution_strategy="direct_parallel",
                orchestration_phase=None,
                parent_mission_id=parent_mission_id,
                iteration_number=iteration_number,
            )
            session.add(mission)
            await session.flush()

            run_specs: list[
                tuple[str, AgentDefinition, list[SkillDefinition], str, str | None, str | None, int]
            ] = []
            for agent in agents:
                skills, pool_name, model_override, effort_override, max_steps = self._binding_tuple(
                    agent, bindings_by_id
                )
                run = AgentRun(
                    mission_id=mission.id,
                    agent_id=agent.slug,
                    pool_name=pool_name,
                    role_stage="specialist",
                    status="queued",
                )
                session.add(run)
                await session.flush()
                run_specs.append(
                    (run.id, agent, skills, pool_name, model_override, effort_override, max_steps)
                )

            await session.commit()
            mission_id = mission.id

        self._emit(
            mission_id,
            "mission_status",
            {"status": "running", "orchestration_phase": None},
        )
        task = asyncio.create_task(
            self._run_mission_parallel(
                mission_id=mission_id,
                workspace_id=workspace_id,
                workspace_name=ws_name,
                workspace_root=ws_root,
                prompt=run_prompt,
                mode=mode,
                run_specs=run_specs,
            )
        )
        self._tasks[mission_id] = task
        return mission_id

    async def _launch_orchestrated(
        self,
        *,
        workspace_id: str,
        prompt: str,
        run_prompt: str,
        requested_agent_ids: list[str],
        mode: RunMode,
        parent_mission_id: str | None,
        iteration_number: int,
    ) -> str:
        planner = self._resolve_agent("planner")
        filtered_ids = [aid for aid in requested_agent_ids if aid != "planner"]
        fallback_default_all = len(filtered_ids) == 0
        if filtered_ids:
            allowed_specialists = [self._resolve_agent(aid) for aid in filtered_ids]
        else:
            allowed_specialists = [
                a for a in self._agent_loader.agents if a.slug != "planner"
            ]
        if not allowed_specialists:
            raise ValueError("No specialist agents are available for orchestration.")

        all_ids = list({planner.slug, *(a.slug for a in allowed_specialists)})

        async with self._session_factory() as session:
            workspace = await session.get(Workspace, workspace_id)
            if workspace is None:
                raise LookupError(f"Workspace '{workspace_id}' was not found.")
            ws_name = workspace.name
            ws_root = Path(workspace.root_path)

            bindings_result = await session.execute(
                select(AgentBinding).where(AgentBinding.agent_id.in_(all_ids))
            )
            bindings_by_id = {b.agent_id: b for b in bindings_result.scalars().all()}
            p_skills, p_pool, p_model, p_effort, p_max_steps = self._binding_tuple(
                planner, bindings_by_id
            )

            mission = TeamMission(
                workspace_id=workspace_id,
                prompt=prompt,
                mode=mode,
                status="running",
                execution_strategy="orchestrated",
                orchestration_phase="planning",
                parent_mission_id=parent_mission_id,
                iteration_number=iteration_number,
            )
            session.add(mission)
            await session.flush()

            lead_run = AgentRun(
                mission_id=mission.id,
                agent_id=planner.slug,
                pool_name=p_pool,
                role_stage="lead_plan",
                status="queued",
            )
            session.add(lead_run)
            await session.commit()
            mission_id = mission.id
            lead_run_id = lead_run.id

        self._emit(
            mission_id,
            "mission_status",
            {"status": "running", "orchestration_phase": "planning"},
        )
        task = asyncio.create_task(
            self._run_mission_orchestrated(
                mission_id=mission_id,
                lead_run_id=lead_run_id,
                planner=planner,
                planner_skills=p_skills,
                planner_pool=p_pool,
                planner_model=p_model,
                planner_effort=p_effort,
                planner_max_steps=p_max_steps,
                allowed_specialists=allowed_specialists,
                fallback_default_all=fallback_default_all,
                workspace_id=workspace_id,
                workspace_name=ws_name,
                workspace_root=ws_root,
                prompt=run_prompt,
                mode=mode,
            )
        )
        self._tasks[mission_id] = task
        return mission_id

    async def launch_follow_up(
        self,
        mission_id: str,
        *,
        prompt: str,
        mode: RunMode | None = None,
        execution_strategy: ExecutionStrategy | None = None,
        agent_ids: list[str] | None = None,
    ) -> str:
        """Create and launch a follow-up iteration linked to an existing mission thread."""
        async with self._session_factory() as session:
            prior = await session.scalar(
                select(TeamMission)
                .options(
                    selectinload(TeamMission.runs).selectinload(AgentRun.proposals),
                )
                .where(TeamMission.id == mission_id)
            )
            if prior is None:
                raise LookupError(f"Mission '{mission_id}' was not found.")

            root_id = prior.parent_mission_id or prior.id
            iter_result = await session.execute(
                select(TeamMission.iteration_number).where(
                    or_(TeamMission.id == root_id, TeamMission.parent_mission_id == root_id)
                )
            )
            max_iter = max(iter_result.scalars().all() or [prior.iteration_number])
            next_iteration = int(max_iter) + 1

            prior_snapshot: dict[str, Any] = {
                "iteration_number": prior.iteration_number,
                "prompt": prior.prompt,
                "executive_summary": prior.executive_summary,
                "runs": [
                    {
                        "agent_id": r.agent_id,
                        "role_stage": r.role_stage,
                        "final_output": r.final_output,
                    }
                    for r in prior.runs
                ],
                "proposals": [
                    {
                        "relative_path": p.relative_path,
                        "action": p.action,
                        "status": p.status,
                        "summary": p.summary,
                    }
                    for r in prior.runs
                    for p in r.proposals
                ],
            }

            effective_mode: RunMode = mode or prior.mode  # type: ignore[assignment]
            effective_strategy: ExecutionStrategy = (
                execution_strategy or prior.execution_strategy  # type: ignore[assignment]
            )
            inherited_agents = list(
                dict.fromkeys(
                    r.agent_id for r in prior.runs if r.role_stage == "specialist"
                )
            )
            selected_agents = agent_ids if agent_ids is not None else inherited_agents
            if effective_strategy == "direct_parallel" and not selected_agents:
                selected_agents = ["code_reviewer"]
            workspace_id = prior.workspace_id

        combined_prompt = build_follow_up_context(prior_snapshot, prompt, next_iteration)
        return await self.launch_mission(
            workspace_id=workspace_id,
            prompt=prompt,
            agent_ids=selected_agents,
            mode=effective_mode,
            execution_strategy=effective_strategy,
            parent_mission_id=root_id,
            iteration_number=next_iteration,
            effective_prompt=combined_prompt,
        )

    async def _run_mission_parallel(
        self,
        *,
        mission_id: str,
        workspace_id: str,
        workspace_name: str,
        workspace_root: Path,
        prompt: str,
        mode: RunMode,
        run_specs: list[
            tuple[str, AgentDefinition, list[SkillDefinition], str, str | None, str | None, int]
        ],
    ) -> None:
        child_tasks = [
            asyncio.create_task(
                self._runner.execute_run(
                    run_id=run_id,
                    mission_id=mission_id,
                    role_stage="specialist",
                    agent=agent,
                    skills=skills,
                    workspace_id=workspace_id,
                    workspace_name=workspace_name,
                    workspace_root=workspace_root,
                    prompt=prompt,
                    mode=mode,
                    pool_name=pool_name,
                    model_override=model_override,
                    effort_override=effort_override,
                    max_steps=max_steps,
                )
            )
            for (
                run_id,
                agent,
                skills,
                pool_name,
                model_override,
                effort_override,
                max_steps,
            ) in run_specs
        ]
        try:
            outcomes = await asyncio.gather(*child_tasks, return_exceptions=True)
            statuses = [
                outcome if isinstance(outcome, str) else "failed"
                for outcome in outcomes
            ]
            final_status = _aggregate_statuses(statuses)
        except asyncio.CancelledError:
            for child in child_tasks:
                if not child.done():
                    child.cancel()
            await asyncio.gather(*child_tasks, return_exceptions=True)
            await self._set_mission_state(mission_id, status="cancelled")
            raise
        else:
            await self._set_mission_state(mission_id, status=final_status)
        finally:
            self._tasks.pop(mission_id, None)

    async def _retry_delegation_plan(
        self,
        *,
        mission_id: str,
        lead_run_id: str,
        planner_slug: str,
        planner_pool: str,
        planner_model: str | None,
        planner_effort: str | None = None,
        previous_output: str,
        specialists: list[AgentDefinition],
    ) -> DelegationPlan | None:
        allowed_hint = ", ".join(a.slug for a in specialists)
        retry_messages = [
            ProviderMessage(
                role="system",
                content=(
                    f"Allowed specialist agent_id values: {allowed_hint}. "
                    "Output valid JSON only inside a ```delegation_plan block."
                ),
            ),
            ProviderMessage(role="assistant", content=previous_output[:2000]),
            ProviderMessage(role="user", content=_PLAN_RETRY_PROMPT),
        ]
        try:
            routed = await self._pool_router.complete(
                planner_pool,
                ProviderRequest(
                    messages=retry_messages,
                    model=planner_model,
                    effort=planner_effort,
                ),
                agent_id=planner_slug,
                source="orchestrator",
            )
            retry_text = routed.response.content.strip()
            async with self._session_factory() as session:
                lead = await session.get(AgentRun, lead_run_id)
                next_step = (lead.total_steps if lead else 1) + 1
                if lead is not None:
                    lead.total_steps = next_step
                    lead.total_latency_ms = round(lead.total_latency_ms + routed.latency_ms, 2)
                await session.commit()
            await self._runner._record_step(
                run_id=lead_run_id,
                mission_id=mission_id,
                agent_id=planner_slug,
                step_number=next_step,
                kind="llm_call",
                content=retry_text,
                account_label=routed.used_account_label,
                model_used=routed.response.model,
                latency_ms=routed.latency_ms,
            )
            return parse_delegation_plan(retry_text)
        except Exception as exc:
            logger.warning("Delegation plan corrective retry failed for %s: %s", mission_id, exc)
            return None

    async def _run_mission_orchestrated(
        self,
        *,
        mission_id: str,
        lead_run_id: str,
        planner: AgentDefinition,
        planner_skills: list[SkillDefinition],
        planner_pool: str,
        planner_model: str | None,
        planner_effort: str | None,
        planner_max_steps: int,
        allowed_specialists: list[AgentDefinition],
        fallback_default_all: bool,
        workspace_id: str,
        workspace_name: str,
        workspace_root: Path,
        prompt: str,
        mode: RunMode,
    ) -> None:
        child_tasks: list[asyncio.Task[str]] = []
        try:
            # Stage 1: Lead planning
            planning_instructions = build_lead_planning_instructions(allowed_specialists, mode)
            plan_status = await self._runner.execute_run(
                run_id=lead_run_id,
                mission_id=mission_id,
                role_stage="lead_plan",
                agent=planner,
                skills=planner_skills,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                workspace_root=workspace_root,
                prompt=prompt,
                mode="read_only",
                pool_name=planner_pool,
                model_override=planner_model,
                effort_override=planner_effort,
                max_steps=min(planner_max_steps, 4),
                extra_instructions=planning_instructions,
                allow_tools=True,
            )
            if plan_status != "completed":
                await self._set_mission_state(
                    mission_id,
                    status="failed" if plan_status == "failed" else plan_status,
                    orchestration_phase="done",
                )
                return

            async with self._session_factory() as session:
                lead_run = await session.get(AgentRun, lead_run_id)
                lead_output = (lead_run.final_output or "") if lead_run else ""

            parsed_plan = parse_delegation_plan(lead_output)
            allowed_slugs = {a.slug for a in allowed_specialists}
            has_valid_task = bool(
                parsed_plan and any(t.agent_id in allowed_slugs for t in parsed_plan.tasks)
            )
            if not has_valid_task:
                parsed_plan = await self._retry_delegation_plan(
                    mission_id=mission_id,
                    lead_run_id=lead_run_id,
                    planner_slug=planner.slug,
                    planner_pool=planner_pool,
                    planner_model=planner_model,
                    planner_effort=planner_effort,
                    previous_output=lead_output,
                    specialists=allowed_specialists,
                )

            plan = validate_or_fallback_plan(
                parsed_plan,
                allowed_specialists,
                prompt,
                fallback_default_all=fallback_default_all,
            )
            plan_json = json.dumps(plan.model_dump())
            await self._set_mission_state(
                mission_id,
                orchestration_phase="running_specialists",
                delegation_plan_json=plan_json,
            )
            self._emit(mission_id, "plan_ready", plan.model_dump())

            # Stage 2: Parallel specialist execution
            async with self._session_factory() as session:
                spec_ids = list({t.agent_id for t in plan.tasks})
                bindings_res = await session.execute(
                    select(AgentBinding).where(AgentBinding.agent_id.in_(spec_ids))
                )
                bindings_by_id = {b.agent_id: b for b in bindings_res.scalars().all()}
                specialist_specs: list[
                    tuple[
                        str,
                        AgentDefinition,
                        list[SkillDefinition],
                        str,
                        str | None,
                        str | None,
                        int,
                        str,
                    ]
                ] = []
                for delegated in plan.tasks:
                    spec_agent = self._resolve_agent(delegated.agent_id)
                    s_skills, s_pool, s_model, s_effort, s_max_steps = self._binding_tuple(
                        spec_agent, bindings_by_id
                    )
                    spec_run = AgentRun(
                        mission_id=mission_id,
                        agent_id=spec_agent.slug,
                        pool_name=s_pool,
                        role_stage="specialist",
                        assigned_task=delegated.task_prompt,
                        status="queued",
                    )
                    session.add(spec_run)
                    await session.flush()
                    specialist_specs.append(
                        (
                            spec_run.id,
                            spec_agent,
                            s_skills,
                            s_pool,
                            s_model,
                            s_effort,
                            s_max_steps,
                            build_specialist_task_prompt(prompt, delegated),
                        )
                    )
                await session.commit()

            child_tasks = [
                asyncio.create_task(
                    self._runner.execute_run(
                        run_id=s_run_id,
                        mission_id=mission_id,
                        role_stage="specialist",
                        agent=s_agent,
                        skills=s_skills,
                        workspace_id=workspace_id,
                        workspace_name=workspace_name,
                        workspace_root=workspace_root,
                        prompt=s_prompt,
                        mode=mode,
                        pool_name=s_pool,
                        model_override=s_model,
                        effort_override=s_effort,
                        max_steps=s_max_steps,
                    )
                )
                for (
                    s_run_id,
                    s_agent,
                    s_skills,
                    s_pool,
                    s_model,
                    s_effort,
                    s_max_steps,
                    s_prompt,
                ) in specialist_specs
            ]
            outcomes = await asyncio.gather(*child_tasks, return_exceptions=True)
            spec_statuses = [
                outcome if isinstance(outcome, str) else "failed"
                for outcome in outcomes
            ]

            # Stage 3: Executive Synthesis
            await self._set_mission_state(mission_id, orchestration_phase="synthesizing")
            async with self._session_factory() as session:
                spec_runs_db = (
                    await session.execute(
                        select(AgentRun)
                        .options(selectinload(AgentRun.proposals))
                        .where(
                            AgentRun.mission_id == mission_id,
                            AgentRun.role_stage == "specialist",
                        )
                    )
                ).scalars().all()
                run_dicts = [
                    {
                        "agent_id": r.agent_id,
                        "status": r.status,
                        "final_output": r.final_output,
                        "error_message": r.error_message,
                    }
                    for r in spec_runs_db
                ]
                prop_dicts = [
                    {
                        "relative_path": p.relative_path,
                        "action": p.action,
                        "status": p.status,
                        "summary": p.summary,
                        "agent_id": r.agent_id,
                    }
                    for r in spec_runs_db
                    for p in r.proposals
                ]
                synth_run = AgentRun(
                    mission_id=mission_id,
                    agent_id=planner.slug,
                    pool_name=planner_pool,
                    role_stage="lead_synthesis",
                    status="queued",
                )
                session.add(synth_run)
                await session.commit()
                synth_run_id = synth_run.id

            synth_prompt = build_lead_synthesis_prompt(prompt, plan, run_dicts, prop_dicts)
            synth_status = await self._runner.execute_run(
                run_id=synth_run_id,
                mission_id=mission_id,
                role_stage="lead_synthesis",
                agent=planner,
                skills=planner_skills,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                workspace_root=workspace_root,
                prompt=synth_prompt,
                mode="read_only",
                pool_name=planner_pool,
                model_override=planner_model,
                effort_override=planner_effort,
                max_steps=1,
                allow_tools=False,
            )
            exec_summary: str | None = None
            if synth_status == "completed":
                async with self._session_factory() as session:
                    synth_db = await session.get(AgentRun, synth_run_id)
                    exec_summary = synth_db.final_output if synth_db else None

            final_status = _aggregate_statuses(spec_statuses)
            await self._set_mission_state(
                mission_id,
                status=final_status,
                orchestration_phase="done",
                executive_summary=exec_summary,
            )
            if exec_summary:
                self._emit(
                    mission_id,
                    "executive_summary_ready",
                    {"executive_summary": exec_summary},
                )
        except asyncio.CancelledError:
            for child in child_tasks:
                if not child.done():
                    child.cancel()
            if child_tasks:
                await asyncio.gather(*child_tasks, return_exceptions=True)
            await self._set_mission_state(
                mission_id,
                status="cancelled",
                orchestration_phase="done",
            )
            raise
        except Exception:
            logger.exception("Orchestrated mission %s failed.", mission_id)
            await self._set_mission_state(
                mission_id,
                status="failed",
                orchestration_phase="done",
            )
        finally:
            self._tasks.pop(mission_id, None)

    async def _set_mission_state(
        self,
        mission_id: str,
        *,
        status: str | None = None,
        orchestration_phase: str | None = None,
        delegation_plan_json: str | None = None,
        executive_summary: str | None = None,
    ) -> None:
        values: dict[str, Any] = {}
        if status is not None:
            values["status"] = status
            if status in ("completed", "partial", "failed", "cancelled"):
                values["completed_at"] = utc_now()
        if orchestration_phase is not None:
            values["orchestration_phase"] = orchestration_phase
        if delegation_plan_json is not None:
            values["delegation_plan_json"] = delegation_plan_json
        if executive_summary is not None:
            values["executive_summary"] = executive_summary
        if not values:
            return

        for attempt in range(3):
            try:
                async with self._session_factory() as session:
                    await session.execute(
                        update(TeamMission)
                        .where(TeamMission.id == mission_id)
                        .values(**values)
                    )
                    await session.commit()
                break
            except Exception:
                if attempt == 2:
                    logger.exception("Failed updating TeamMission %s: %s", mission_id, values)
                    raise
                await asyncio.sleep(0.05 * (attempt + 1))

        if status is not None or orchestration_phase is not None:
            self._emit(
                mission_id,
                "mission_status",
                {
                    "status": status,
                    "orchestration_phase": orchestration_phase,
                },
            )

    async def cancel_mission(self, mission_id: str) -> bool:
        """Cancel a running mission task and wait briefly for cooperative cleanup."""
        task = self._tasks.get(mission_id)
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(task, timeout=3.0)
            return True

        async with self._session_factory() as session:
            mission = await session.get(TeamMission, mission_id)
            if mission is None:
                raise LookupError(f"Mission '{mission_id}' was not found.")
            if mission.status in ("queued", "running"):
                mission.status = "cancelled"
                mission.completed_at = utc_now()
                await session.commit()
                self._emit(
                    mission_id,
                    "mission_status",
                    {"status": "cancelled", "orchestration_phase": mission.orchestration_phase},
                )
                return True
        return False

    async def close_all(self) -> None:
        """Cancel all background mission tasks gracefully during server shutdown."""
        for task in list(self._tasks.values()):
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)
        self._tasks.clear()


def _aggregate_statuses(statuses: list[str]) -> str:
    if not statuses:
        return "completed"
    if all(s == "completed" for s in statuses):
        return "completed"
    if all(s == "cancelled" for s in statuses):
        return "cancelled"
    if any(s == "completed" for s in statuses):
        return "partial"
    return "failed"
