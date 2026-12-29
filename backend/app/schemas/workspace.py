"""Pydantic v2 DTOs for Workspaces and allow-listed VerificationRuns."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

WorkspaceMode = Literal["safe_review", "read_only"]


class WorkspaceCreate(BaseModel):
    """Payload to register a local project directory as an AgentCorp Workspace."""

    name: str = Field(..., min_length=1, max_length=150)
    root_path: str = Field(..., min_length=1, max_length=1024)
    description: str | None = None
    default_mode: WorkspaceMode = "safe_review"


class WorkspaceRead(BaseModel):
    """Serialized Workspace record with live filesystem existence flag."""

    id: str
    name: str
    root_path: str
    description: str | None = None
    default_mode: WorkspaceMode
    exists: bool
    created_at: datetime
    updated_at: datetime


class WorkspaceTreeResponse(BaseModel):
    """Quick top-level file listing preview for a Workspace."""

    workspace_id: str
    root_path: str
    tree: str


class WorkspaceCheckInfo(BaseModel):
    """Availability descriptor for one allow-listed verification check."""

    check_id: str
    label: str
    command_display: str
    available: bool
    reason: str | None = None


class VerificationRunCreate(BaseModel):
    """Optional metadata submitted when triggering a workspace verification check."""

    mission_id: str | None = None


class VerificationRunRead(BaseModel):
    """Serialized result of an executed allow-listed workspace check."""

    id: str
    workspace_id: str
    mission_id: str | None = None
    check_id: str
    command_display: str
    exit_code: int
    stdout_excerpt: str
    stderr_excerpt: str
    duration_ms: float
    created_at: datetime
