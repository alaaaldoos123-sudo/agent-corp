"""Pydantic v2 DTOs for Workspaces."""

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
