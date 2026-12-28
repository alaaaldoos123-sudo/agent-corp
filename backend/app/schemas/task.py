"""WorkspaceProject, TaskRun, and TaskEventLog DTO schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import ExecutionMode, TaskStatus


class WorkspaceProjectCreate(BaseModel):
    """Payload to register a local workspace repository."""

    name: str = Field(..., min_length=1, max_length=150)
    root_path: str = Field(..., min_length=1, max_length=1024)
    description: str | None = None


class WorkspaceProjectRead(BaseModel):
    """Serialized representation of a WorkspaceProject."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    root_path: str
    description: str | None = None
    created_at: datetime


class TaskRunCreate(BaseModel):
    """Payload to enqueue a new orchestrated TaskRun."""

    project_id: str
    parent_task_id: str | None = None
    assigned_agent_slug: str = Field(..., min_length=1, max_length=100)
    title: str = Field(..., min_length=1, max_length=250)
    prompt: str = Field(..., min_length=1)
    execution_mode: ExecutionMode = ExecutionMode.SEQUENTIAL


class TaskRunRead(BaseModel):
    """Serialized representation of a TaskRun."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    parent_task_id: str | None = None
    assigned_agent_slug: str
    used_account_id: str | None = None
    title: str
    prompt: str
    execution_mode: ExecutionMode
    status: TaskStatus
    branch_name: str | None = None
    worktree_path: str | None = None
    token_usage_json: dict[str, Any] | None = None
    output_summary: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class TaskEventLogRead(BaseModel):
    """Serialized representation of an ordered TaskEventLog entry."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    sequence: int
    level: str
    event_type: str
    payload_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
