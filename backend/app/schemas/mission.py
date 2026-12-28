"""Pydantic v2 DTOs for TeamMissions, AgentRuns, RunSteps, and FileChangeProposals."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MissionMode = Literal["read_only", "safe_review"]


class MissionCreate(BaseModel):
    """Payload to launch a single- or multi-agent parallel TeamMission."""

    workspace_id: str = Field(..., min_length=1)
    prompt: str = Field(..., min_length=1)
    agent_ids: list[str] = Field(..., min_length=1)
    mode: MissionMode = "safe_review"


class RunStepRead(BaseModel):
    """Serialized audit trace step inside an AgentRun."""

    id: str
    run_id: str
    step_number: int
    kind: str
    tool_name: str | None = None
    tool_args_json: str | None = None
    content: str
    account_label: str | None = None
    model_used: str | None = None
    latency_ms: float
    created_at: datetime


class FileChangeProposalRead(BaseModel):
    """Serialized staged file diff awaiting human review."""

    id: str
    run_id: str
    workspace_id: str
    relative_path: str
    action: str
    summary: str
    proposed_content: str
    unified_diff: str
    status: str
    applied_at: datetime | None = None
    created_at: datetime


class AgentRunRead(BaseModel):
    """Serialized execution record for one employee inside a TeamMission."""

    id: str
    mission_id: str
    agent_id: str
    pool_name: str
    status: str
    final_output: str | None = None
    error_message: str | None = None
    total_steps: int
    total_latency_ms: float
    accounts_used: list[str] = Field(default_factory=list)
    created_at: datetime
    completed_at: datetime | None = None
    steps: list[RunStepRead] = Field(default_factory=list)
    proposals: list[FileChangeProposalRead] = Field(default_factory=list)


class MissionSummaryRead(BaseModel):
    """Compact mission summary for recent missions list."""

    id: str
    workspace_id: str
    prompt: str
    mode: str
    status: str
    run_count: int
    completed_runs: int
    pending_proposals: int
    created_at: datetime
    completed_at: datetime | None = None


class MissionDetailRead(BaseModel):
    """Full mission snapshot including child runs, ordered steps, and staged proposals."""

    id: str
    workspace_id: str
    prompt: str
    mode: str
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    runs: list[AgentRunRead] = Field(default_factory=list)
    proposals: list[FileChangeProposalRead] = Field(default_factory=list)
