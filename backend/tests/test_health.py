"""Health endpoint, ORM schema invariants, and YAML sync protection tests."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Account,
    AccountPool,
    AccountPoolMember,
    AccountStatus,
    AgentProfile,
    AgentSource,
    AuthType,
    ExecutionMode,
    PoolStrategy,
    ProviderType,
    TaskEventLog,
    TaskRun,
    TaskStatus,
    WorkspaceProject,
)
from app.engine.agent_loader import sync_agents_to_db
from app.schemas.agent import AgentDefinition


@pytest.mark.asyncio
async def test_health_endpoint_ok(client: AsyncClient) -> None:
    """Health endpoint should report DB connectivity and all 5 agents / 3 skills."""
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"] == "connected"
    assert payload["app_name"] == "AgentCorp"
    assert payload["agents_count"] == 5
    assert payload["skills_count"] == 3
    assert payload["accounts_count"] == 0
    assert payload["pools_count"] == 4
    assert "timestamp" in payload


@pytest.mark.asyncio
async def test_many_to_many_account_pools(db_session: AsyncSession) -> None:
    """A single provider account should participate in multiple pools via join table."""
    account = Account(
        label="gemini-primary",
        provider=ProviderType.GEMINI,
        auth_type=AuthType.CLI_BRIDGE,
        status=AccountStatus.ACTIVE,
        max_concurrency=2,
    )
    default_pool = await db_session.scalar(
        select(AccountPool).where(AccountPool.name == "default")
    )
    assert default_pool is not None
    architects_pool = AccountPool(
        name="architects",
        strategy=PoolStrategy.PRIORITY,
        fallback_pool_name="default",
        description="High-reasoning pool for planning and DB architecture.",
    )

    db_session.add_all([account, architects_pool])
    await db_session.flush()

    db_session.add_all(
        [
            AccountPoolMember(account_id=account.id, pool_id=default_pool.id, priority=100),
            AccountPoolMember(account_id=account.id, pool_id=architects_pool.id, priority=10),
        ]
    )
    await db_session.commit()

    loaded_account = await db_session.scalar(
        select(Account).options(selectinload(Account.pools)).where(Account.id == account.id)
    )
    assert loaded_account is not None
    assert {pool.name for pool in loaded_account.pools} == {"default", "architects"}

    loaded_pool = await db_session.scalar(
        select(AccountPool)
        .options(selectinload(AccountPool.accounts))
        .where(AccountPool.name == "architects")
    )
    assert loaded_pool is not None
    assert loaded_pool.fallback_pool_name == "default"
    assert [acc.label for acc in loaded_pool.accounts] == ["gemini-primary"]


@pytest.mark.asyncio
async def test_agent_yaml_sync_respects_customized_flag(db_session: AsyncSession) -> None:
    """Startup sync updates untouched YAML rows but preserves user-customized ones."""
    planner = await db_session.scalar(select(AgentProfile).where(AgentProfile.slug == "planner"))
    reviewer = await db_session.scalar(
        select(AgentProfile).where(AgentProfile.slug == "code_reviewer")
    )
    assert planner is not None
    assert reviewer is not None
    assert planner.source == AgentSource.YAML
    assert planner.is_customized is False

    # Mark reviewer as user-customized with a custom prompt.
    reviewer.system_prompt = "Custom user prompt"
    reviewer.is_customized = True
    await db_session.commit()

    updated_agents = [
        AgentDefinition(
            slug="planner",
            name="Atlas v2",
            role_title=planner.role_title,
            department=planner.department,
            preferred_pool="architects",
            skills=list(planner.skills_json),
            allowed_tools=list(planner.allowed_tools_json),
            system_prompt="Updated YAML prompt",
            source_file="planner.yaml",
        ),
        AgentDefinition(
            slug="code_reviewer",
            name="Sentinel v2",
            role_title=reviewer.role_title,
            department=reviewer.department,
            preferred_pool="reviewers",
            skills=list(reviewer.skills_json),
            allowed_tools=list(reviewer.allowed_tools_json),
            system_prompt="YAML prompt that must not overwrite user edits",
            source_file="code_reviewer.yaml",
        ),
    ]

    counts = await sync_agents_to_db(db_session, updated_agents)
    assert counts == {"created": 0, "updated": 1, "skipped": 1}

    await db_session.refresh(planner)
    await db_session.refresh(reviewer)
    assert planner.name == "Atlas v2"
    assert planner.system_prompt == "Updated YAML prompt"
    assert reviewer.name == "Sentinel"
    assert reviewer.system_prompt == "Custom user prompt"


@pytest.mark.asyncio
async def test_task_run_with_worktree_and_event_logs(db_session: AsyncSession) -> None:
    """TaskRun should persist hierarchical subtasks, worktree metadata, and ordered events."""
    project = WorkspaceProject(
        name="agent-corp",
        root_path="/home/alaa/projects/agent-corp",
        description="Core orchestrator workspace",
    )
    db_session.add(project)
    await db_session.flush()

    parent = TaskRun(
        project_id=project.id,
        assigned_agent_slug="planner",
        title="Plan Phase 1 provider pool",
        prompt="Create implementation waves for Phase 1.",
        execution_mode=ExecutionMode.PARALLEL,
        status=TaskStatus.RUNNING,
    )
    db_session.add(parent)
    await db_session.flush()

    subtask = TaskRun(
        project_id=project.id,
        parent_task_id=parent.id,
        assigned_agent_slug="db_architect",
        title="Add pool health query indices",
        prompt="Optimize account pool scheduling queries.",
        execution_mode=ExecutionMode.PARALLEL,
        status=TaskStatus.QUEUED,
        branch_name="task/db-architect-pool-indices",
        worktree_path=".worktrees/db-architect-pool-indices",
        token_usage_json={"prompt_tokens": 420, "completion_tokens": 180, "total_tokens": 600},
    )
    db_session.add(subtask)
    await db_session.flush()

    db_session.add_all(
        [
            TaskEventLog(
                task_id=subtask.id,
                sequence=2,
                level="INFO",
                event_type="worktree.created",
                payload_json={"path": ".worktrees/db-architect-pool-indices"},
            ),
            TaskEventLog(
                task_id=subtask.id,
                sequence=1,
                level="INFO",
                event_type="task.queued",
                payload_json={"agent": "db_architect"},
            ),
        ]
    )
    await db_session.commit()

    loaded = await db_session.scalar(
        select(TaskRun)
        .options(selectinload(TaskRun.event_logs), selectinload(TaskRun.parent_task))
        .where(TaskRun.id == subtask.id)
    )
    assert loaded is not None
    assert loaded.parent_task is not None
    assert loaded.parent_task.id == parent.id
    assert loaded.branch_name == "task/db-architect-pool-indices"
    assert loaded.worktree_path == ".worktrees/db-architect-pool-indices"
    assert loaded.token_usage_json is not None
    assert loaded.token_usage_json["total_tokens"] == 600
    assert [entry.sequence for entry in loaded.event_logs] == [1, 2]
