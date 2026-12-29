"""REST API routes for managing registered local Workspaces and allow-listed checks."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import VerificationRun, Workspace
from app.db.session import get_db_session
from app.engine.tools import tool_list_files
from app.engine.verifier import list_available_checks, run_workspace_check
from app.schemas.workspace import (
    VerificationRunCreate,
    VerificationRunRead,
    WorkspaceCheckInfo,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceTreeResponse,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _serialize_workspace(ws: Workspace) -> WorkspaceRead:
    return WorkspaceRead(
        id=ws.id,
        name=ws.name,
        root_path=ws.root_path,
        description=ws.description,
        default_mode=ws.default_mode,  # type: ignore[arg-type]
        exists=Path(ws.root_path).is_dir(),
        created_at=ws.created_at,
        updated_at=ws.updated_at,
    )


@router.get("", response_model=list[WorkspaceRead])
async def list_workspaces(
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[WorkspaceRead]:
    """List saved project workspaces with live directory existence status."""
    result = await session.execute(select(Workspace).order_by(Workspace.created_at.desc()))
    return [_serialize_workspace(ws) for ws in result.scalars().all()]


@router.post("", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    payload: WorkspaceCreate,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WorkspaceRead:
    """Validate and register an existing local directory as an AgentCorp Workspace."""
    resolved = Path(payload.root_path.strip()).expanduser().resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Directory does not exist: {resolved}",
        )

    existing = await session.scalar(
        select(Workspace).where(Workspace.root_path == str(resolved))
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Workspace already registered for '{resolved}'.",
        )

    ws = Workspace(
        name=payload.name.strip(),
        root_path=str(resolved),
        description=payload.description.strip() if payload.description else None,
        default_mode=payload.default_mode,
    )
    session.add(ws)
    await session.commit()
    await session.refresh(ws)
    return _serialize_workspace(ws)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(
    workspace_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> Response:
    """Unregister a workspace from SQLite (never deletes files on disk)."""
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace '{workspace_id}' was not found.",
        )
    await session.delete(ws)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_id}/tree", response_model=WorkspaceTreeResponse)
async def get_workspace_tree(
    workspace_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> WorkspaceTreeResponse:
    """Return a safe top-level file listing preview inside the registered workspace."""
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace '{workspace_id}' was not found.",
        )
    root = Path(ws.root_path)
    if not root.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Workspace directory no longer exists: {ws.root_path}",
        )
    tree = tool_list_files(root, path=".", max_depth=2)
    return WorkspaceTreeResponse(
        workspace_id=ws.id,
        root_path=ws.root_path,
        tree=tree,
    )


@router.get("/{workspace_id}/checks", response_model=list[WorkspaceCheckInfo])
async def get_workspace_checks(
    workspace_id: str,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[WorkspaceCheckInfo]:
    """List allow-listed verification checks and their live availability for this workspace."""
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace '{workspace_id}' was not found.",
        )
    root = Path(ws.root_path)
    if not root.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Workspace directory no longer exists: {ws.root_path}",
        )
    return [WorkspaceCheckInfo(**item) for item in list_available_checks(root)]


@router.post(
    "/{workspace_id}/checks/{check_id}",
    response_model=VerificationRunRead,
)
async def execute_workspace_check(
    workspace_id: str,
    check_id: str,
    payload: VerificationRunCreate | None = None,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> VerificationRunRead:
    """Execute one allow-listed verification check safely and persist a VerificationRun record."""
    ws = await session.get(Workspace, workspace_id)
    if ws is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace '{workspace_id}' was not found.",
        )
    root = Path(ws.root_path)
    if not root.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Workspace directory no longer exists: {ws.root_path}",
        )

    try:
        result = await run_workspace_check(root, check_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    record = VerificationRun(
        workspace_id=ws.id,
        mission_id=payload.mission_id if payload else None,
        check_id=result["check_id"],
        command_display=result["command_display"],
        exit_code=result["exit_code"],
        stdout_excerpt=result["stdout_excerpt"],
        stderr_excerpt=result["stderr_excerpt"],
        duration_ms=result["duration_ms"],
    )
    session.add(record)
    await session.commit()
    await session.refresh(record)
    return VerificationRunRead(
        id=record.id,
        workspace_id=record.workspace_id,
        mission_id=record.mission_id,
        check_id=record.check_id,
        command_display=record.command_display,
        exit_code=record.exit_code,
        stdout_excerpt=record.stdout_excerpt,
        stderr_excerpt=record.stderr_excerpt,
        duration_ms=record.duration_ms,
        created_at=record.created_at,
    )
