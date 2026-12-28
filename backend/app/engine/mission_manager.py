"""Parallel TeamMission coordinator tracking background asyncio tasks and cancellation."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import AgentBinding, AgentRun, TeamMission, Workspace, utc_now
from app.engine.agent_loader import AgentLoader
from app.engine.prompt_builder import RunMode
from app.engine.runner import AgentRunner
from app.providers.router import SmartPoolRouter
from app.schemas.agent import AgentDefinition, SkillDefinition

logger = logging.getLogger(__name__)


class MissionManager:
    """Launches and monitors concurrent multi-agent TeamMissions inside FastAPI."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        pool_router: SmartPoolRouter,
        agent_loader: AgentLoader,
    ) -> None:
        self._session_factory = session_factory
        self._pool_router = pool_router
        self._agent_loader = agent_loader
        self._runner = AgentRunner(session_factory=session_factory, pool_router=pool_router)
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def _resolve_agent(self, agent_id: str) -> AgentDefinition:
        for agent in self._agent_loader.agents:
            if agent.slug == agent_id:
                return agent
        raise LookupError(f"Agent blueprint '{agent_id}' was not found.")

    def _resolve_skills(self, skill_slugs: list[str]) -> list[SkillDefinition]:
        by_slug = {skill.slug: skill for skill in self._agent_loader.skills}
        return [by_slug[slug] for slug in skill_slugs if slug in by_slug]

    async def launch_mission(
        self,
        *,
        workspace_id: str,
        prompt: str,
        agent_ids: list[str],
        mode: RunMode = "safe_review",
    ) -> str:
        """Persist a TeamMission + child AgentRuns and start them concurrently."""
        deduped_ids = list(dict.fromkeys(aid.strip() for aid in agent_ids if aid.strip()))
        if not deduped_ids:
            raise ValueError("Select at least one virtual employee to launch a mission.")

        agents = [self._resolve_agent(aid) for aid in deduped_ids]

        async with self._session_factory() as session:
            workspace = await session.get(Workspace, workspace_id)
            if workspace is None:
                raise LookupError(f"Workspace '{workspace_id}' was not found.")
            ws_name = workspace.name
            ws_root = Path(workspace.root_path)

            bindings_result = await session.execute(
                select(AgentBinding).where(AgentBinding.agent_id.in_(deduped_ids))
            )
            bindings_by_id = {b.agent_id: b for b in bindings_result.scalars().all()}

            mission = TeamMission(
                workspace_id=workspace_id,
                prompt=prompt.strip(),
                mode=mode,
                status="running",
            )
            session.add(mission)
            await session.flush()

            run_specs: list[
                tuple[str, AgentDefinition, list[SkillDefinition], str, str | None, int]
            ] = []
            for agent in agents:
                binding = bindings_by_id.get(agent.slug)
                pool_name = binding.target_pool_name if binding else "default"
                model_override = binding.model_override if binding else agent.model_override
                skill_slugs = (
                    list(binding.enabled_skills_json)
                    if binding is not None
                    else list(agent.skills)
                )
                max_steps = binding.max_steps if binding else 6

                run = AgentRun(
                    mission_id=mission.id,
                    agent_id=agent.slug,
                    pool_name=pool_name,
                    status="queued",
                )
                session.add(run)
                await session.flush()
                run_specs.append(
                    (
                        run.id,
                        agent,
                        self._resolve_skills(skill_slugs),
                        pool_name,
                        model_override,
                        max_steps,
                    )
                )

            await session.commit()
            mission_id = mission.id

        task = asyncio.create_task(
            self._run_mission_parallel(
                mission_id=mission_id,
                workspace_id=workspace_id,
                workspace_name=ws_name,
                workspace_root=ws_root,
                prompt=prompt.strip(),
                mode=mode,
                run_specs=run_specs,
            )
        )
        self._tasks[mission_id] = task
        return mission_id

    async def _run_mission_parallel(
        self,
        *,
        mission_id: str,
        workspace_id: str,
        workspace_name: str,
        workspace_root: Path,
        prompt: str,
        mode: RunMode,
        run_specs: list[tuple[str, AgentDefinition, list[SkillDefinition], str, str | None, int]],
    ) -> None:
        child_tasks = [
            asyncio.create_task(
                self._runner.execute_run(
                    run_id=run_id,
                    agent=agent,
                    skills=skills,
                    workspace_id=workspace_id,
                    workspace_name=workspace_name,
                    workspace_root=workspace_root,
                    prompt=prompt,
                    mode=mode,
                    pool_name=pool_name,
                    model_override=model_override,
                    max_steps=max_steps,
                )
            )
            for run_id, agent, skills, pool_name, model_override, max_steps in run_specs
        ]
        try:
            outcomes = await asyncio.gather(*child_tasks, return_exceptions=True)
            statuses = [
                outcome if isinstance(outcome, str) else "failed"
                for outcome in outcomes
            ]
            if all(s == "completed" for s in statuses):
                final_status = "completed"
            elif all(s == "cancelled" for s in statuses):
                final_status = "cancelled"
            elif any(s == "completed" for s in statuses):
                final_status = "partial"
            else:
                final_status = "failed"
        except asyncio.CancelledError:
            for child in child_tasks:
                if not child.done():
                    child.cancel()
            await asyncio.gather(*child_tasks, return_exceptions=True)
            final_status = "cancelled"
            await self._set_mission_status(mission_id, final_status)
            raise
        else:
            await self._set_mission_status(mission_id, final_status)
        finally:
            self._tasks.pop(mission_id, None)

    async def _set_mission_status(self, mission_id: str, status: str) -> None:
        for attempt in range(3):
            try:
                async with self._session_factory() as session:
                    await session.execute(
                        update(TeamMission)
                        .where(TeamMission.id == mission_id)
                        .values(status=status, completed_at=utc_now())
                    )
                    await session.commit()
                return
            except Exception:
                if attempt == 2:
                    logger.exception("Failed updating TeamMission %s to %s.", mission_id, status)
                    raise
                await asyncio.sleep(0.05 * (attempt + 1))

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
