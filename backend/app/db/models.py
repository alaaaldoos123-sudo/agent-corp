"""SQLAlchemy 2.0 async ORM schema for AgentCorp."""

from __future__ import annotations

import enum
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    """Return timezone-aware current UTC timestamp."""
    return datetime.now(UTC)


def generate_uuid() -> str:
    """Generate a canonical UUID4 string primary key."""
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    """Declarative base class for all AgentCorp ORM models."""


class ProviderType(enum.StrEnum):
    """Supported AI provider adapters."""

    GEMINI = "gemini"
    ANTIGRAVITY = "antigravity"
    COPILOT = "copilot"
    CODEX = "codex"
    OPENAI_COMPATIBLE = "openai_compatible"
    ANTHROPIC = "anthropic"
    MOCK = "mock"


class AuthType(enum.StrEnum):
    """Authentication mechanism for a provider account.

    Primary/core mechanisms: `oauth`, `api_key`, `cli_bridge`, `local_gateway`.
    `session` is kept only as an optional, non-core compatibility value and is
    intentionally de-emphasized for open-source safety and maintainability.
    """

    OAUTH = "oauth"
    API_KEY = "api_key"
    CLI_BRIDGE = "cli_bridge"
    LOCAL_GATEWAY = "local_gateway"
    SESSION = "session"  # Optional / non-core; prefer official auth or CLI bridges.


class AccountStatus(enum.StrEnum):
    """Runtime health status of a provider account."""

    ACTIVE = "active"
    COOLDOWN = "cooldown"
    EXPIRED = "expired"
    DISABLED = "disabled"


class PoolStrategy(enum.StrEnum):
    """Account selection strategy applied when routing work inside a pool."""

    ROUND_ROBIN = "round_robin"
    LEAST_BUSY = "least_busy"
    FAILOVER = "failover"
    PRIORITY = "priority"


class AgentSource(enum.StrEnum):
    """Origin of an AgentProfile record."""

    YAML = "yaml"
    CUSTOM = "custom"


class ExecutionMode(enum.StrEnum):
    """Execution mode for orchestrating tasks and subtasks."""

    SEQUENTIAL = "sequential"
    PARALLEL = "parallel"


class TaskStatus(enum.StrEnum):
    """Lifecycle states of a TaskRun."""

    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"


class AccountPool(Base):
    """Logical pool grouping provider accounts with routing policy metadata."""

    __tablename__ = "account_pools"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    strategy: Mapped[PoolStrategy] = mapped_column(
        Enum(PoolStrategy, native_enum=False),
        default=PoolStrategy.LEAST_BUSY,
        nullable=False,
    )
    fallback_pool_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    memberships: Mapped[list[AccountPoolMember]] = relationship(
        back_populates="pool",
        cascade="all, delete-orphan",
    )
    accounts: Mapped[list[Account]] = relationship(
        secondary="account_pool_members",
        back_populates="pools",
        viewonly=True,
    )


class AccountPoolMember(Base):
    """Many-to-many join table linking Accounts to AccountPools with priority."""

    __tablename__ = "account_pool_members"

    account_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    pool_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("account_pools.id", ondelete="CASCADE"),
        primary_key=True,
    )
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    account: Mapped[Account] = relationship(back_populates="pool_memberships")
    pool: Mapped[AccountPool] = relationship(back_populates="memberships")


class AccountIdentity(Base):
    """Human/email identity grouping isolated CLI credentials across multiple AI services."""

    __tablename__ = "account_identities"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    profile_dir: Mapped[str] = mapped_column(String(1024), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    accounts: Mapped[list[Account]] = relationship(
        back_populates="identity",
        passive_deletes=True,
    )


class Account(Base):
    """Provider account credential and concurrency metadata (decoupled from agents)."""

    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    identity_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("account_identities.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[ProviderType] = mapped_column(
        Enum(ProviderType, native_enum=False, create_constraint=False),
        nullable=False,
        index=True,
    )
    auth_type: Mapped[AuthType] = mapped_column(
        Enum(AuthType, native_enum=False),
        nullable=False,
    )
    encrypted_credentials: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[AccountStatus] = mapped_column(
        Enum(AccountStatus, native_enum=False),
        default=AccountStatus.ACTIVE,
        nullable=False,
        index=True,
    )
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Phase 5: subscription-aware plan & model discovery metadata
    plan_tier: Mapped[str | None] = mapped_column(String(100), nullable=True)
    plan_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    available_models_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    models_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    max_concurrency: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    identity: Mapped[AccountIdentity | None] = relationship(back_populates="accounts")
    pool_memberships: Mapped[list[AccountPoolMember]] = relationship(
        back_populates="account",
        cascade="all, delete-orphan",
    )
    pools: Mapped[list[AccountPool]] = relationship(
        secondary="account_pool_members",
        back_populates="accounts",
        viewonly=True,
    )
    task_runs: Mapped[list[TaskRun]] = relationship(back_populates="used_account")


class AgentProfile(Base):
    """Virtual employee persona persisted in SQLite and seeded from `/agents/*.yaml`.

    Startup sync updates rows where `source == 'yaml'` and `is_customized is False`,
    ensuring user edits made via UI/API are never overwritten.
    """

    __tablename__ = "agent_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    role_title: Mapped[str] = mapped_column(String(150), nullable=False)
    department: Mapped[str] = mapped_column(String(120), nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    preferred_pool: Mapped[str] = mapped_column(
        String(100), default="default", index=True, nullable=False
    )
    model_override: Mapped[str | None] = mapped_column(String(150), nullable=True)
    skills_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    allowed_tools_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    source: Mapped[AgentSource] = mapped_column(
        Enum(AgentSource, native_enum=False),
        default=AgentSource.YAML,
        nullable=False,
    )
    is_customized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class WorkspaceProject(Base):
    """Local software repository managed by AgentCorp."""

    __tablename__ = "workspace_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    root_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    task_runs: Mapped[list[TaskRun]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
    )


class TaskRun(Base):
    """Unit of orchestrated work supporting hierarchical subtasks and Git worktree isolation."""

    __tablename__ = "task_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspace_projects.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    parent_task_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("task_runs.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    assigned_agent_slug: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    used_account_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    execution_mode: Mapped[ExecutionMode] = mapped_column(
        Enum(ExecutionMode, native_enum=False),
        default=ExecutionMode.SEQUENTIAL,
        nullable=False,
    )
    status: Mapped[TaskStatus] = mapped_column(
        Enum(TaskStatus, native_enum=False),
        default=TaskStatus.PENDING,
        index=True,
        nullable=False,
    )
    # Phase 3 parallel execution & observability fields
    branch_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    worktree_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    token_usage_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    output_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[WorkspaceProject] = relationship(back_populates="task_runs")
    used_account: Mapped[Account | None] = relationship(back_populates="task_runs")
    parent_task: Mapped[TaskRun | None] = relationship(
        remote_side="TaskRun.id",
        back_populates="subtasks",
    )
    subtasks: Mapped[list[TaskRun]] = relationship(back_populates="parent_task")
    event_logs: Mapped[list[TaskEventLog]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="TaskEventLog.sequence",
    )


class TaskEventLog(Base):
    """Append-only structured audit and streaming event log for a TaskRun."""

    __tablename__ = "task_event_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    task_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("task_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    level: Mapped[str] = mapped_column(String(20), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    task: Mapped[TaskRun] = relationship(back_populates="event_logs")


# ---------------------------------------------------------------------------
# Phase 2: Workspaces, Agent Bindings, Team Missions, Runs, Steps & Proposals
# ---------------------------------------------------------------------------


class Workspace(Base):
    """Registered local project folder that virtual employees can inspect safely."""

    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    root_path: Mapped[str] = mapped_column(String(1024), unique=True, index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_mode: Mapped[str] = mapped_column(String(32), default="safe_review", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class AgentBinding(Base):
    """Runtime pool, model, skill, and step-limit binding per declarative agent blueprint."""

    __tablename__ = "agent_bindings"

    agent_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    target_pool_name: Mapped[str] = mapped_column(String(100), default="default", nullable=False)
    model_override: Mapped[str | None] = mapped_column(String(200), nullable=True)
    effort_override: Mapped[str | None] = mapped_column(String(20), nullable=True)
    enabled_skills_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    max_steps: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class TeamMission(Base):
    """Groups one or more parallel AgentRuns launched together on a single prompt."""

    __tablename__ = "team_missions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(32), default="safe_review", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True, nullable=False)
    # Phase 3: Auto-Orchestrator & follow-up iteration thread fields
    execution_strategy: Mapped[str] = mapped_column(
        String(32), default="direct_parallel", nullable=False
    )
    orchestration_phase: Mapped[str | None] = mapped_column(String(32), nullable=True)
    delegation_plan_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    executive_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_mission_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("team_missions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    iteration_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    runs: Mapped[list[AgentRun]] = relationship(
        back_populates="mission",
        cascade="all, delete-orphan",
    )


class AgentRun(Base):
    """Single virtual employee's execution inside a TeamMission."""

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    mission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("team_missions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    agent_id: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    pool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    role_stage: Mapped[str] = mapped_column(String(32), default="specialist", nullable=False)
    assigned_task: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True, nullable=False)
    final_output: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    accounts_used_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    mission: Mapped[TeamMission] = relationship(back_populates="runs")
    steps: Mapped[list[RunStep]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="RunStep.step_number",
    )
    proposals: Mapped[list[FileChangeProposal]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="FileChangeProposal.created_at",
    )


class RunStep(Base):
    """Audit trace entry for every LLM call, tool invocation, or final answer in an AgentRun."""

    __tablename__ = "run_steps"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    tool_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tool_args_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    account_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model_used: Mapped[str | None] = mapped_column(String(200), nullable=True)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    run: Mapped[AgentRun] = relationship(back_populates="steps")


class FileChangeProposal(Base):
    """Staged file creation/modification awaiting explicit user approval before disk write."""

    __tablename__ = "file_change_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    relative_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    proposed_content: Mapped[str] = mapped_column(Text, nullable=False)
    unified_diff: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True, nullable=False)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    run: Mapped[AgentRun] = relationship(back_populates="proposals")


class VerificationRun(Base):
    """Audit record for an allow-listed post-apply workspace verification check."""

    __tablename__ = "verification_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    mission_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("team_missions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    check_id: Mapped[str] = mapped_column(String(64), nullable=False)
    command_display: Mapped[str] = mapped_column(String(255), nullable=False)
    exit_code: Mapped[int] = mapped_column(Integer, nullable=False)
    stdout_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    stderr_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AccountUsageLog(Base):
    """Lightweight routing telemetry row recorded on every SmartPoolRouter attempt."""

    __tablename__ = "account_usage_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    account_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    account_label: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    pool_name: Mapped[str | None] = mapped_column(String(100), index=True, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(100), index=True, nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="gateway", nullable=False)
    model_used: Mapped[str | None] = mapped_column(String(200), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    prompt_chars: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    response_chars: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_excerpt: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True, nullable=False
    )
