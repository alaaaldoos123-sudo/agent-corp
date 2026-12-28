"""Abstract orchestration contracts for sequential and parallel execution (Phases 2 & 3)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from app.db.models import ExecutionMode, TaskStatus

__all__ = [
    "ExecutionMode",
    "SubTaskSpec",
    "OrchestrationPlan",
    "ExecutionResult",
    "BaseOrchestrator",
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
