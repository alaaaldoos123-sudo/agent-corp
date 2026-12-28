"""REST API routes for TeamMissions, parallel AgentRuns, RunSteps, and FileChangeProposals."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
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
from app.engine.mission_manager import MissionManager
from app.engine.tools import SandboxSecurityError, apply_proposal_to_disk
from app.schemas.mission import (
    AgentRunRead,
    FileChangeProposalRead,
    MissionCreate,
    MissionDetailRead,
    MissionSummaryRead,
    RunStepRead,
)

router = APIRouter(tags=["missions"])


def _serialize_proposal(prop: FileChangeProposal) -> FileChangeProposalRead:
    return FileChangeProposalRead(
        id=prop.id,
        run_id=prop.run_id,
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


def _serialize_mission_detail(mission: TeamMission) -> MissionDetailRead:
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
        props_out = [_serialize_proposal(p) for p in run.proposals]
        all_proposals.extend(props_out)
        runs_out.append(
            AgentRunRead(
                id=run.id,
                mission_id=run.mission_id,
                agent_id=run.agent_id,
                pool_name=run.pool_name,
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
        created_at=mission.created_at,
        completed_at=mission.completed_at,
        runs=runs_out,
        proposals=all_proposals,
    )


async def _load_mission_detail(session: AsyncSession, mission_id: str) -> TeamMission:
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
    return mission


@router.post("/missions", response_model=MissionDetailRead, status_code=status.HTTP_201_CREATED)
async def create_mission(
    payload: MissionCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> MissionDetailRead:
    """Launch 1 or more virtual employees concurrently on a Workspace prompt."""
    manager: MissionManager = request.app.state.mission_manager
    try:
        mission_id = await manager.launch_mission(
            workspace_id=payload.workspace_id,
            prompt=payload.prompt,
            agent_ids=payload.agent_ids,
            mode=payload.mode,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    mission = await _load_mission_detail(session, mission_id)
    return _serialize_mission_detail(mission)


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
    mission = await _load_mission_detail(session, mission_id)
    return _serialize_mission_detail(mission)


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
    mission = await _load_mission_detail(session, mission_id)
    return _serialize_mission_detail(mission)


@router.post("/proposals/{proposal_id}/apply", response_model=FileChangeProposalRead)
async def apply_proposal(
    proposal_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> FileChangeProposalRead:
    """Re-validate sandbox and atomically apply a staged FileChangeProposal to disk."""
    proposal = await session.get(FileChangeProposal, proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal '{proposal_id}' was not found.",
        )
    if proposal.status == "applied":
        return _serialize_proposal(proposal)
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
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed writing proposal to disk: {exc}",
        ) from exc

    proposal.status = "applied"
    proposal.applied_at = utc_now()
    await session.commit()
    await session.refresh(proposal)
    return _serialize_proposal(proposal)


@router.post("/proposals/{proposal_id}/reject", response_model=FileChangeProposalRead)
async def reject_proposal(
    proposal_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> FileChangeProposalRead:
    """Mark a staged FileChangeProposal as rejected without touching disk."""
    proposal = await session.get(FileChangeProposal, proposal_id)
    if proposal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal '{proposal_id}' was not found.",
        )
    if proposal.status == "applied":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already-applied proposals cannot be rejected.",
        )
    proposal.status = "rejected"
    await session.commit()
    await session.refresh(proposal)
    return _serialize_proposal(proposal)
