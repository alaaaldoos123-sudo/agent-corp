"""REST & SSE routes for TeamMissions, Orchestration, Follow-ups, Steps, and Batch Diffs."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    AgentRun,
    FileChangeProposal,
    TeamMission,
    Workspace,
    utc_now,
)
from app.db.session import get_db_session
from app.engine.events import MissionEventBus
from app.engine.mission_manager import MissionManager
from app.engine.tools import SandboxSecurityError, apply_proposal_to_disk
from app.schemas.mission import (
    AgentRunRead,
    BatchApplyRequest,
    BatchApplyResponse,
    DelegationPlanRead,
    FileChangeProposalRead,
    MissionCreate,
    MissionDetailRead,
    MissionFollowUpCreate,
    MissionSummaryRead,
    MissionThreadItem,
    RunStepRead,
)

router = APIRouter(tags=["missions"])
logger = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({"completed", "partial", "failed", "cancelled"})
SSE_HEARTBEAT_SECONDS = 15.0


def _serialize_proposal(
    prop: FileChangeProposal,
    *,
    agent_id: str | None = None,
) -> FileChangeProposalRead:
    return FileChangeProposalRead(
        id=prop.id,
        run_id=prop.run_id,
        agent_id=agent_id,
        workspace_id=prop.workspace_id,
        relative_path=prop.relative_path,
        action=prop.action,
        summary=prop.summary,
        proposed_content=prop.proposed_content,
        unified_diff=prop.unified_diff,
        status=prop.status,
        applied_at=prop.applied_at,
        created_at=prop.created_at,
    )


def _parse_delegation_plan_json(raw: str | None) -> DelegationPlanRead | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return DelegationPlanRead.model_validate(data)
    except Exception:
        return None


def _compute_conflicting_paths(proposals: list[FileChangeProposalRead]) -> list[str]:
    counts = Counter(p.relative_path for p in proposals if p.status == "pending")
    return sorted(path for path, count in counts.items() if count >= 2)


def _serialize_mission_detail(
    mission: TeamMission,
    *,
    thread_missions: list[MissionThreadItem] | None = None,
) -> MissionDetailRead:
    runs_out: list[AgentRunRead] = []
    all_proposals: list[FileChangeProposalRead] = []

    for run in mission.runs:
        steps_out = [
            RunStepRead(
                id=step.id,
                run_id=step.run_id,
                step_number=step.step_number,
                kind=step.kind,
                tool_name=step.tool_name,
                tool_args_json=step.tool_args_json,
                content=step.content,
                account_label=step.account_label,
                model_used=step.model_used,
                latency_ms=step.latency_ms,
                created_at=step.created_at,
            )
            for step in run.steps
        ]
        props_out = [_serialize_proposal(p, agent_id=run.agent_id) for p in run.proposals]
        all_proposals.extend(props_out)
        runs_out.append(
            AgentRunRead(
                id=run.id,
                mission_id=run.mission_id,
                agent_id=run.agent_id,
                pool_name=run.pool_name,
                role_stage=run.role_stage,
                assigned_task=run.assigned_task,
                status=run.status,
                final_output=run.final_output,
                error_message=run.error_message,
                total_steps=run.total_steps,
                total_latency_ms=run.total_latency_ms,
                accounts_used=list(run.accounts_used_json or []),
                created_at=run.created_at,
                completed_at=run.completed_at,
                steps=steps_out,
                proposals=props_out,
            )
        )

    return MissionDetailRead(
        id=mission.id,
        workspace_id=mission.workspace_id,
        prompt=mission.prompt,
        mode=mission.mode,
        status=mission.status,
        execution_strategy=mission.execution_strategy,
        orchestration_phase=mission.orchestration_phase,
        delegation_plan=_parse_delegation_plan_json(mission.delegation_plan_json),
        executive_summary=mission.executive_summary,
        parent_mission_id=mission.parent_mission_id,
        iteration_number=mission.iteration_number,
        conflicting_paths=_compute_conflicting_paths(all_proposals),
        thread_missions=thread_missions or [],
        created_at=mission.created_at,
        completed_at=mission.completed_at,
        runs=runs_out,
        proposals=all_proposals,
    )


async def _load_thread_items(
    session: AsyncSession,
    mission: TeamMission,
) -> list[MissionThreadItem]:
    root_id = mission.parent_mission_id or mission.id
    result = await session.execute(
        select(TeamMission)
        .where(or_(TeamMission.id == root_id, TeamMission.parent_mission_id == root_id))
        .order_by(TeamMission.iteration_number.asc(), TeamMission.created_at.asc())
    )
    rows = result.scalars().all()
    if len(rows) <= 1:
        return [
            MissionThreadItem(
                id=mission.id,
                iteration_number=mission.iteration_number,
                prompt=mission.prompt,
                status=mission.status,
                execution_strategy=mission.execution_strategy,
                created_at=mission.created_at,
            )
        ]
    return [
        MissionThreadItem(
            id=row.id,
            iteration_number=row.iteration_number,
            prompt=row.prompt,
            status=row.status,
            execution_strategy=row.execution_strategy,
            created_at=row.created_at,
        )
        for row in rows
    ]


async def _load_mission_detail(session: AsyncSession, mission_id: str) -> MissionDetailRead:
    mission = await session.scalar(
        select(TeamMission)
        .options(
            selectinload(TeamMission.runs).selectinload(AgentRun.steps),
            selectinload(TeamMission.runs).selectinload(AgentRun.proposals),
        )
        .execution_options(populate_existing=True)
        .where(TeamMission.id == mission_id)
    )
    if mission is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Mission '{mission_id}' was not found.",
        )
    thread_items = await _load_thread_items(session, mission)
    return _serialize_mission_detail(mission, thread_missions=thread_items)


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/missions", response_model=MissionDetailRead, status_code=status.HTTP_201_CREATED)
async def create_mission(
    payload: MissionCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> MissionDetailRead:
    """Launch a direct parallel or auto-orchestrated TeamMission on a Workspace prompt."""
    manager: MissionManager = request.app.state.mission_manager
    try:
        mission_id = await manager.launch_mission(
            workspace_id=payload.workspace_id,
            prompt=payload.prompt,
            agent_ids=payload.agent_ids,
            mode=payload.mode,
            execution_strategy=payload.execution_strategy,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return await _load_mission_detail(session, mission_id)


@router.post(
    "/missions/{mission_id}/follow-up",
    response_model=MissionDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def follow_up_mission(
    mission_id: str,
    payload: MissionFollowUpCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> MissionDetailRead:
    """Launch a follow-up iteration preserving prior summaries and proposal context."""
    manager: MissionManager = request.app.state.mission_manager
    try:
        next_mission_id = await manager.launch_follow_up(
            mission_id,
            prompt=payload.prompt,
            mode=payload.mode,
            execution_strategy=payload.execution_strategy,
            agent_ids=payload.agent_ids,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return await _load_mission_detail(session, next_mission_id)


@router.get("/missions", response_model=list[MissionSummaryRead])
async def list_missions(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[MissionSummaryRead]:
    """List recent TeamMissions with run counts and pending proposal totals."""
    result = await session.execute(
        select(TeamMission)
        .options(selectinload(TeamMission.runs).selectinload(AgentRun.proposals))
        .order_by(TeamMission.created_at.desc())
        .limit(50)
    )
    summaries: list[MissionSummaryRead] = []
    for mission in result.scalars().all():
        completed_runs = sum(1 for r in mission.runs if r.status == "completed")
        pending_props = sum(
            1 for r in mission.runs for p in r.proposals if p.status == "pending"
        )
        summaries.append(
            MissionSummaryRead(
                id=mission.id,
                workspace_id=mission.workspace_id,
                prompt=mission.prompt,
                mode=mission.mode,
                status=mission.status,
                execution_strategy=mission.execution_strategy,
                orchestration_phase=mission.orchestration_phase,
                parent_mission_id=mission.parent_mission_id,
                iteration_number=mission.iteration_number,
                run_count=len(mission.runs),
                completed_runs=completed_runs,
                pending_proposals=pending_props,
                created_at=mission.created_at,
                completed_at=mission.completed_at,
            )
        )
    return summaries


@router.get("/missions/{mission_id}", response_model=MissionDetailRead)
async def get_mission(
    mission_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> MissionDetailRead:
    """Return full TeamMission details including child runs, steps, and staged proposals."""
    return await _load_mission_detail(session, mission_id)


@router.get("/missions/{mission_id}/stream")
async def stream_mission(
    mission_id: str,
    request: Request,
) -> StreamingResponse:
    """Stream real-time mission lifecycle events over Server-Sent Events (SSE)."""
    event_bus: MissionEventBus = request.app.state.event_bus
    session_factory = request.app.state.session_factory

    # Subscribe BEFORE reading initial snapshot so zero events are missed in between.
    queue = event_bus.subscribe(mission_id)
    try:
        async with session_factory() as session:
            snapshot = await _load_mission_detail(session, mission_id)
    except Exception:
        event_bus.unsubscribe(mission_id, queue)
        raise

    async def _event_generator() -> AsyncGenerator[str, None]:
        try:
            yield _format_sse("snapshot", snapshot.model_dump(mode="json"))
            if snapshot.status in TERMINAL_STATUSES:
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=SSE_HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield _format_sse("heartbeat", {"mission_id": mission_id})
                    continue

                event_name = str(msg.get("event") or "message")
                data = msg.get("data") or {}
                yield _format_sse(event_name, data)

                if event_name == "mission_status" and data.get("status") in TERMINAL_STATUSES:
                    break
        finally:
            event_bus.unsubscribe(mission_id, queue)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/missions/{mission_id}/cancel", response_model=MissionDetailRead)
async def cancel_mission(
    mission_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> MissionDetailRead:
    """Cancel in-flight agent runs for a TeamMission."""
    manager: MissionManager = request.app.state.mission_manager
    try:
        await manager.cancel_mission(mission_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return await _load_mission_detail(session, mission_id)


@router.post(
    "/missions/{mission_id}/proposals/batch-apply",
    response_model=BatchApplyResponse,
)
async def batch_apply_proposals(
    mission_id: str,
    payload: BatchApplyRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> BatchApplyResponse:
    """Atomically apply a non-conflicting batch of pending proposals from a mission."""
    requested_ids = list(dict.fromkeys(pid.strip() for pid in payload.proposal_ids if pid.strip()))
    if not requested_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No proposal IDs were provided.",
        )

    rows = (
        await session.execute(
            select(FileChangeProposal, AgentRun)
            .join(AgentRun, FileChangeProposal.run_id == AgentRun.id)
            .where(
                AgentRun.mission_id == mission_id,
                FileChangeProposal.id.in_(requested_ids),
            )
        )
    ).all()

    found_by_id = {prop.id: (prop, run) for prop, run in rows}
    missing = [pid for pid in requested_ids if pid not in found_by_id]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal(s) not found in mission '{mission_id}': {', '.join(missing)}",
        )

    pending_targets = [
        prop.relative_path
        for prop, _run in found_by_id.values()
        if prop.status == "pending"
    ]
    conflicts = sorted(path for path, count in Counter(pending_targets).items() if count >= 2)
    if conflicts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Conflicting proposals selected for the same file(s): "
                + ", ".join(conflicts)
                + ". Select only one proposal per file."
            ),
        )

    event_bus: MissionEventBus = request.app.state.event_bus
    applied_out: list[FileChangeProposalRead] = []
    errors: list[dict[str, str]] = []

    for pid in requested_ids:
        prop, run = found_by_id[pid]
        if prop.status == "applied":
            applied_out.append(_serialize_proposal(prop, agent_id=run.agent_id))
            continue
        if prop.status == "rejected":
            errors.append({"proposal_id": pid, "error": "Rejected proposals cannot be applied."})
            continue
        workspace = await session.get(Workspace, prop.workspace_id)
        if workspace is None:
            errors.append({"proposal_id": pid, "error": "Associated workspace no longer exists."})
            continue
        try:
            apply_proposal_to_disk(
                Path(workspace.root_path),
                prop.relative_path,
                prop.proposed_content,
            )
        except SandboxSecurityError as exc:
            errors.append({"proposal_id": pid, "error": str(exc)})
            continue
        except OSError:
            logger.exception("Failed applying proposal %s to disk.", pid)
            errors.append(
                {
                    "proposal_id": pid,
                    "error": "Failed to write file change to workspace disk.",
                }
            )
            continue

        prop.status = "applied"
        prop.applied_at = utc_now()
        await session.commit()
        await session.refresh(prop)
        serialized = _serialize_proposal(prop, agent_id=run.agent_id)
        applied_out.append(serialized)
        event_bus.publish(
            mission_id,
            "proposal_updated",
            {"proposal": serialized.model_dump(mode="json")},
        )

    return BatchApplyResponse(applied=applied_out, errors=errors)


@router.post("/proposals/{proposal_id}/apply", response_model=FileChangeProposalRead)
async def apply_proposal(
    proposal_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> FileChangeProposalRead:
    """Re-validate sandbox and atomically apply a staged FileChangeProposal to disk."""
    proposal = await session.get(FileChangeProposal, proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal '{proposal_id}' was not found.",
        )
    run = await session.get(AgentRun, proposal.run_id)
    agent_id = run.agent_id if run else None
    mission_id = run.mission_id if run else None

    if proposal.status == "applied":
        return _serialize_proposal(proposal, agent_id=agent_id)
    if proposal.status == "rejected":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Rejected proposals cannot be applied.",
        )

    workspace = await session.get(Workspace, proposal.workspace_id)
    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated workspace no longer exists.",
        )

    try:
        apply_proposal_to_disk(
            Path(workspace.root_path),
            proposal.relative_path,
            proposal.proposed_content,
        )
    except SandboxSecurityError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception("Failed applying proposal %s to disk.", proposal_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to write file change to workspace disk.",
        ) from exc

    proposal.status = "applied"
    proposal.applied_at = utc_now()
    await session.commit()
    await session.refresh(proposal)
    serialized = _serialize_proposal(proposal, agent_id=agent_id)
    if mission_id:
        event_bus: MissionEventBus = request.app.state.event_bus
        event_bus.publish(
            mission_id,
            "proposal_updated",
            {"proposal": serialized.model_dump(mode="json")},
        )
    return serialized


@router.post("/proposals/{proposal_id}/reject", response_model=FileChangeProposalRead)
async def reject_proposal(
    proposal_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> FileChangeProposalRead:
    """Mark a staged FileChangeProposal as rejected without touching disk."""
    proposal = await session.get(FileChangeProposal, proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal '{proposal_id}' was not found.",
        )
    run = await session.get(AgentRun, proposal.run_id)
    agent_id = run.agent_id if run else None
    mission_id = run.mission_id if run else None

    if proposal.status == "applied":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already-applied proposals cannot be rejected.",
        )
    proposal.status = "rejected"
    await session.commit()
    await session.refresh(proposal)
    serialized = _serialize_proposal(proposal, agent_id=agent_id)
    if mission_id:
        event_bus: MissionEventBus = request.app.state.event_bus
        event_bus.publish(
            mission_id,
            "proposal_updated",
            {"proposal": serialized.model_dump(mode="json")},
        )
    return serialized
