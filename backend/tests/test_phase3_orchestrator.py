"""Phase 3 tests: migrations, Auto-Orchestrator, follow-ups, SSE, batch diffs & verifier."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, AccountPool, AccountPoolMember, AuthType, ProviderType
from app.db.session import build_engine, init_db
from app.providers.base import (
    BaseProvider,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter


class _StageScriptProvider(BaseProvider):
    """Deterministic scripted provider keyed by role instructions in the prompt."""

    def __init__(
        self,
        account_id: str,
        handler: Any,
    ) -> None:
        self._account_id = account_id
        self._handler = handler

    @property
    def provider_name(self) -> str:
        return "mock"

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        content = await self._handler(request)
        return ProviderResponse(
            content=content,
            model="phase3-scripted",
            provider="mock",
            account_id=self._account_id,
            usage=TokenUsage(total_tokens=25),
        )

    async def health_check(self) -> bool:
        return True


class _StageScriptRegistry(ProviderRegistry):
    def __init__(self, handler: Any) -> None:
        super().__init__()
        self._handler = handler

    def create(
        self,
        account: Account,
        credentials: dict[str, Any] | None = None,
    ) -> BaseProvider:
        return _StageScriptProvider(account.id, self._handler)


async def _seed_pool_and_account(
    app_instance: FastAPI,
    db_session: AsyncSession,
    pool_name: str,
    label: str,
) -> AccountPool:
    pool = AccountPool(name=pool_name)
    acc = Account(
        label=label,
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([pool, acc])
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=1))
    await db_session.commit()
    return pool


async def _poll_mission(client: AsyncClient, mission_id: str, timeout: float = 6.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    last: dict = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/api/v1/missions/{mission_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in ("completed", "partial", "failed", "cancelled"):
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(f"Mission {mission_id} did not finish in time: {last}")


def _attach_scripted_router(app_instance: FastAPI, handler: Any) -> None:
    router = SmartPoolRouter(
        session_factory=app_instance.state.session_factory,
        encryptor=app_instance.state.encryptor,
        registry=_StageScriptRegistry(handler),
    )
    app_instance.state.mission_manager._pool_router = router
    app_instance.state.mission_manager._runner._pool_router = router


@pytest.mark.asyncio
async def test_phase2_to_phase3_idempotent_sqlite_migration(tmp_path: Path) -> None:
    """Upgrading a Phase 2 SQLite DB adds Phase 3 columns & tables without losing rows."""
    db_file = tmp_path / "phase2_legacy.db"
    engine = build_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE workspaces ("
                    "id VARCHAR(36) PRIMARY KEY, name VARCHAR(150) NOT NULL, "
                    "root_path VARCHAR(1024) UNIQUE NOT NULL, description TEXT, "
                    "default_mode VARCHAR(32) NOT NULL DEFAULT 'safe_review', "
                    "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL);"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE team_missions ("
                    "id VARCHAR(36) PRIMARY KEY, workspace_id VARCHAR(36) NOT NULL, "
                    "prompt TEXT NOT NULL, mode VARCHAR(32) NOT NULL, "
                    "status VARCHAR(32) NOT NULL, created_at DATETIME NOT NULL, "
                    "completed_at DATETIME);"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE agent_runs ("
                    "id VARCHAR(36) PRIMARY KEY, mission_id VARCHAR(36) NOT NULL, "
                    "agent_id VARCHAR(100) NOT NULL, pool_name VARCHAR(100) NOT NULL, "
                    "status VARCHAR(32) NOT NULL, final_output TEXT, error_message TEXT, "
                    "total_steps INTEGER NOT NULL DEFAULT 0, "
                    "total_latency_ms FLOAT NOT NULL DEFAULT 0.0, "
                    "accounts_used_json JSON NOT NULL DEFAULT '[]', "
                    "created_at DATETIME NOT NULL, completed_at DATETIME);"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO workspaces (id, name, root_path, created_at, updated_at) "
                    "VALUES ('w1', 'demo', '/tmp/demo', '2026-01-01', '2026-01-01');"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO team_missions (id, workspace_id, prompt, mode, status, "
                    "created_at) VALUES ('m1', 'w1', 'Legacy mission', 'read_only', "
                    "'completed', '2026-01-01');"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO agent_runs (id, mission_id, agent_id, pool_name, status, "
                    "created_at) VALUES ('r1', 'm1', 'code_reviewer', 'default', 'completed', "
                    "'2026-01-01');"
                )
            )

        await init_db(engine)
        # Re-running init_db must stay completely idempotent.
        await init_db(engine)

        async with engine.connect() as conn:
            mission_cols = {
                row[1]
                for row in (await conn.execute(text("PRAGMA table_info(team_missions);")))
            }
            for col in (
                "execution_strategy",
                "orchestration_phase",
                "delegation_plan_json",
                "executive_summary",
                "parent_mission_id",
                "iteration_number",
            ):
                assert col in mission_cols

            run_cols = {
                row[1]
                for row in (await conn.execute(text("PRAGMA table_info(agent_runs);")))
            }
            assert {"role_stage", "assigned_task"}.issubset(run_cols)

            tables = {
                row[0]
                for row in (
                    await conn.execute(text("SELECT name FROM sqlite_master WHERE type='table';"))
                )
            }
            assert "verification_runs" in tables

            legacy_prompt = (
                await conn.execute(text("SELECT prompt FROM team_missions WHERE id='m1';"))
            ).scalar()
            legacy_strategy = (
                await conn.execute(
                    text("SELECT execution_strategy FROM team_missions WHERE id='m1';")
                )
            ).scalar()
            legacy_role_stage = (
                await conn.execute(text("SELECT role_stage FROM agent_runs WHERE id='r1';"))
            ).scalar()
            assert legacy_prompt == "Legacy mission"
            assert legacy_strategy == "direct_parallel"
            assert legacy_role_stage == "specialist"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_full_auto_orchestrator_end_to_end(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Planner reads a file, delegates to 2 specialists in parallel, and synthesizes summary."""
    ws_dir = tmp_path / "orch_repo"
    ws_dir.mkdir()
    (ws_dir / "README.md").write_text("# AgentCorp Demo\nAuth lives in auth.py\n", encoding="utf-8")
    (ws_dir / "auth.py").write_text("TOKEN = 'dev'\n", encoding="utf-8")

    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "orch", "root_path": str(ws_dir)})
    ).json()["id"]
    await _seed_pool_and_account(app_instance, db_session, "orch-pool", "orch-acc")

    for slug in ("planner", "code_reviewer", "security_auditor"):
        await client.patch(
            f"/api/v1/agents/{slug}/binding",
            json={"target_pool_name": "orch-pool", "max_steps": 6},
        )

    plan_read_sent = False
    observed_assignments: dict[str, str] = {}

    async def _handler(request: ProviderRequest) -> str:
        nonlocal plan_read_sent
        sys_msg = request.messages[0].content
        user_msg = request.messages[1].content if len(request.messages) > 1 else ""

        if "Tech Lead (Planning Stage)" in sys_msg:
            if not plan_read_sent:
                plan_read_sent = True
                return '```tool_call\n{"tool": "read_file", "args": {"path": "README.md"}}\n```'
            return (
                "```delegation_plan\n"
                + json.dumps(
                    {
                        "overview": "Split audit into code quality and security review.",
                        "tasks": [
                            {
                                "agent_id": "code_reviewer",
                                "title": "Review README clarity",
                                "task_prompt": "Check documentation structure in README.md",
                                "focus_files": ["README.md"],
                            },
                            {
                                "agent_id": "security_auditor",
                                "title": "Audit hardcoded tokens",
                                "task_prompt": "Inspect auth.py for hardcoded credentials",
                                "focus_files": ["auth.py"],
                            },
                        ],
                    }
                )
                + "\n```"
            )

        if "No tools are needed or available in this synthesis step." in sys_msg:
            assert "Review README clarity" in user_msg or "code_reviewer" in user_msg
            assert "security_auditor" in user_msg
            return "# Executive Summary\nAll specialists completed. Rotate `TOKEN` in `auth.py`."

        if "Review README clarity" in user_msg:
            observed_assignments["code_reviewer"] = user_msg
            await asyncio.sleep(0.05)
            return "README looks concise and accurate."

        if "Audit hardcoded tokens" in user_msg:
            observed_assignments["security_auditor"] = user_msg
            await asyncio.sleep(0.05)
            return "High severity: hardcoded TOKEN in auth.py."

        return "Unexpected prompt"

    _attach_scripted_router(app_instance, _handler)

    resp = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Audit repository quality and security",
            "agent_ids": [],
            "mode": "read_only",
            "execution_strategy": "orchestrated",
        },
    )
    assert resp.status_code == 201
    mission = await _poll_mission(client, resp.json()["id"])

    assert mission["status"] == "completed"
    assert mission["execution_strategy"] == "orchestrated"
    assert mission["orchestration_phase"] == "done"
    assert mission["delegation_plan"]["used_fallback"] is False
    assert {t["agent_id"] for t in mission["delegation_plan"]["tasks"]} == {
        "code_reviewer",
        "security_auditor",
    }
    assert "Executive Summary" in mission["executive_summary"]
    assert "code_reviewer" in observed_assignments
    assert "security_auditor" in observed_assignments

    stages = {(r["agent_id"], r["role_stage"]) for r in mission["runs"]}
    assert stages == {
        ("planner", "lead_plan"),
        ("code_reviewer", "specialist"),
        ("security_auditor", "specialist"),
        ("planner", "lead_synthesis"),
    }


@pytest.mark.asyncio
async def test_malformed_plan_retries_and_gracefully_falls_back(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Malformed planner output retries once then falls back cleanly without deadlocking."""
    ws_dir = tmp_path / "fallback_repo"
    ws_dir.mkdir()
    (ws_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")

    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "fb", "root_path": str(ws_dir)})
    ).json()["id"]
    await _seed_pool_and_account(app_instance, db_session, "fb-pool", "fb-acc")
    for slug in ("planner", "code_reviewer", "security_auditor"):
        await client.patch(
            f"/api/v1/agents/{slug}/binding",
            json={"target_pool_name": "fb-pool", "max_steps": 4},
        )

    retry_seen = False

    async def _handler(request: ProviderRequest) -> str:
        nonlocal retry_seen
        sys_msg = request.messages[0].content
        if "Tech Lead (Planning Stage)" in sys_msg:
            return "Sorry, here is prose instead of structured JSON."
        if "Allowed specialist agent_id values" in sys_msg:
            retry_seen = True
            return "Still not valid JSON!"
        if "No tools are needed or available in this synthesis step." in sys_msg:
            return "Executive summary after fallback."
        return "Specialist completed via fallback."

    _attach_scripted_router(app_instance, _handler)

    resp = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Check main.py",
            "agent_ids": ["code_reviewer", "security_auditor"],
            "mode": "read_only",
            "execution_strategy": "orchestrated",
        },
    )
    assert resp.status_code == 201
    mission = await _poll_mission(client, resp.json()["id"])

    assert retry_seen is True
    assert mission["status"] == "completed"
    assert mission["delegation_plan"]["used_fallback"] is True
    assert {t["agent_id"] for t in mission["delegation_plan"]["tasks"]} == {
        "code_reviewer",
        "security_auditor",
    }
    assert mission["executive_summary"] == "Executive summary after fallback."


@pytest.mark.asyncio
async def test_follow_up_iteration_thread_and_context_injection(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Follow-up creates iteration #2 linked via parent_mission_id with prior context."""
    ws_dir = tmp_path / "thread_repo"
    ws_dir.mkdir()
    (ws_dir / "service.py").write_text("x = 1\n", encoding="utf-8")

    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "th", "root_path": str(ws_dir)})
    ).json()["id"]
    await _seed_pool_and_account(app_instance, db_session, "th-pool", "th-acc")
    await client.patch(
        "/api/v1/agents/code_reviewer/binding",
        json={"target_pool_name": "th-pool", "max_steps": 4},
    )

    seen_prompts: list[str] = []

    async def _handler(request: ProviderRequest) -> str:
        user_msg = request.messages[1].content if len(request.messages) > 1 else ""
        seen_prompts.append(user_msg)
        if len(seen_prompts) == 1:
            return "Iteration 1 finding: rename x to count."
        return "Iteration 2 applied feedback."

    _attach_scripted_router(app_instance, _handler)

    m1_resp = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Audit service.py naming",
            "agent_ids": ["code_reviewer"],
            "mode": "read_only",
            "execution_strategy": "direct_parallel",
        },
    )
    m1 = await _poll_mission(client, m1_resp.json()["id"])
    assert m1["status"] == "completed"
    assert m1["iteration_number"] == 1

    m2_resp = await client.post(
        f"/api/v1/missions/{m1['id']}/follow-up",
        json={"prompt": "Now elaborate on point #1"},
    )
    assert m2_resp.status_code == 201
    m2 = await _poll_mission(client, m2_resp.json()["id"])

    assert m2["status"] == "completed"
    assert m2["parent_mission_id"] == m1["id"]
    assert m2["iteration_number"] == 2
    assert len(m2["thread_missions"]) == 2
    assert [n["iteration_number"] for n in m2["thread_missions"]] == [1, 2]
    assert "Prior Iteration Context" in seen_prompts[1]
    assert "rename x to count" in seen_prompts[1]
    assert "Now elaborate on point #1" in seen_prompts[1]


@pytest.mark.asyncio
async def test_sse_stream_emits_snapshot_and_live_events(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """SSE endpoint streams snapshot + step_created + terminal mission_status cleanly."""
    ws_dir = tmp_path / "sse_repo"
    ws_dir.mkdir()
    (ws_dir / "README.md").write_text("hello sse\n", encoding="utf-8")

    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "sse", "root_path": str(ws_dir)})
    ).json()["id"]
    await _seed_pool_and_account(app_instance, db_session, "sse-pool", "sse-acc")
    await client.patch(
        "/api/v1/agents/code_reviewer/binding",
        json={"target_pool_name": "sse-pool", "max_steps": 4},
    )

    async def _handler(_request: ProviderRequest) -> str:
        await asyncio.sleep(0.08)
        return "SSE report ready."

    _attach_scripted_router(app_instance, _handler)

    launch = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Stream this review",
            "agent_ids": ["code_reviewer"],
            "mode": "read_only",
        },
    )
    mission_id = launch.json()["id"]

    received_events: list[str] = []
    async with client.stream("GET", f"/api/v1/missions/{mission_id}/stream") as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        async for line in stream.aiter_lines():
            if line.startswith("event: "):
                received_events.append(line.removeprefix("event: ").strip())

    assert "snapshot" in received_events
    assert "step_created" in received_events
    assert "mission_status" in received_events


@pytest.mark.asyncio
async def test_batch_diff_conflicts_and_allow_listed_verifier(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Detect conflicting proposals (409), apply safe batch, and restrict checks to allow-list."""
    ws_dir = tmp_path / "verify_repo"
    ws_dir.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=ws_dir, check=True)
    (ws_dir / "app.py").write_text("value = 1\n", encoding="utf-8")

    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "ver", "root_path": str(ws_dir)})
    ).json()["id"]
    await _seed_pool_and_account(app_instance, db_session, "ver-pool", "ver-acc")
    for slug in ("code_reviewer", "security_auditor"):
        await client.patch(
            f"/api/v1/agents/{slug}/binding",
            json={"target_pool_name": "ver-pool", "max_steps": 4},
        )

    counts = {"rev": 0, "sec": 0}

    async def _handler(request: ProviderRequest) -> str:
        first_line = request.messages[0].content.splitlines()[0]
        if "Security Auditor" in first_line:
            counts["sec"] += 1
            if counts["sec"] == 1:
                return (
                    '```tool_call\n{"tool": "propose_file_change", "args": '
                    '{"path": "app.py", "content": "value = 99\\n", '
                    '"summary": "Sec edit"}}\n```'
                )
            return "Sec done."
        counts["rev"] += 1
        if counts["rev"] == 1:
            return (
                '```tool_call\n{"tool": "propose_file_change", "args": '
                '{"path": "app.py", "content": "value = 2\\n", '
                '"summary": "Rev edit"}}\n```'
            )
        if counts["rev"] == 2:
            return (
                '```tool_call\n{"tool": "propose_file_change", "args": '
                '{"path": "notes.md", "content": "# Notes\\nSafe\\n", '
                '"summary": "Add notes"}}\n```'
            )
        return "Rev done."

    _attach_scripted_router(app_instance, _handler)

    launch = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Update app and add notes",
            "agent_ids": ["code_reviewer", "security_auditor"],
            "mode": "safe_review",
        },
    )
    mission = await _poll_mission(client, launch.json()["id"])
    assert mission["status"] == "completed"
    assert mission["conflicting_paths"] == ["app.py"]

    app_props = [p for p in mission["proposals"] if p["relative_path"] == "app.py"]
    notes_prop = next(p for p in mission["proposals"] if p["relative_path"] == "notes.md")
    assert len(app_props) == 2

    # Attempting to batch-apply two conflicting proposals MUST return 409.
    conflict_resp = await client.post(
        f"/api/v1/missions/{mission['id']}/proposals/batch-apply",
        json={"proposal_ids": [p["id"] for p in app_props]},
    )
    assert conflict_resp.status_code == 409
    assert (ws_dir / "app.py").read_text(encoding="utf-8") == "value = 1\n"

    # Non-conflicting batch applies cleanly to disk.
    safe_resp = await client.post(
        f"/api/v1/missions/{mission['id']}/proposals/batch-apply",
        json={"proposal_ids": [app_props[0]["id"], notes_prop["id"]]},
    )
    assert safe_resp.status_code == 200
    assert len(safe_resp.json()["applied"]) == 2
    assert (ws_dir / "notes.md").exists()

    # Check discovery & execution of allow-listed git_status
    checks_resp = await client.get(f"/api/v1/workspaces/{ws_id}/checks")
    assert checks_resp.status_code == 200
    by_id = {c["check_id"]: c for c in checks_resp.json()}
    assert by_id["git_status"]["available"] is True

    git_resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/checks/git_status",
        json={"mission_id": mission["id"]},
    )
    assert git_resp.status_code == 200
    assert git_resp.json()["exit_code"] == 0
    assert "notes.md" in git_resp.json()["stdout_excerpt"]

    # Arbitrary/unknown check IDs MUST be rejected.
    bad_resp = await client.post(f"/api/v1/workspaces/{ws_id}/checks/rm_rf")
    assert bad_resp.status_code == 400
