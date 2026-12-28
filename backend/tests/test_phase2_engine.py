"""Comprehensive Phase 2 tests: sandbox tools, tool loop, diffs, parallel missions & bindings."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, AccountPool, AccountPoolMember, AuthType, ProviderType
from app.db.session import build_engine, init_db
from app.engine.tools import (
    SandboxSecurityError,
    resolve_safe_path,
    tool_list_files,
    tool_read_file,
    tool_search_code,
)
from app.providers.base import (
    BaseProvider,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter


class _ScriptedProvider(BaseProvider):
    """Deterministic multi-step scripted provider driving tool-call protocol tests."""

    def __init__(self, account_id: str, label: str, turns: list[str], delay: float = 0.0) -> None:
        self._account_id = account_id
        self._label = label
        self._turns = turns
        self._delay = delay

    @property
    def provider_name(self) -> str:
        return "mock"

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        if self._delay:
            await asyncio.sleep(self._delay)
        text = self._turns.pop(0) if self._turns else f"Final report from {self._label}"
        return ProviderResponse(
            content=text,
            model="scripted-v1",
            provider="mock",
            account_id=self._account_id,
            usage=TokenUsage(total_tokens=20),
        )

    async def health_check(self) -> bool:
        return True


class _ScriptedRegistry(ProviderRegistry):
    def __init__(self, scripts_by_label: dict[str, list[str]], delay: float = 0.0) -> None:
        super().__init__()
        self._scripts = {k: list(v) for k, v in scripts_by_label.items()}
        self._delay = delay

    def create(self, account: Account, credentials: dict[str, Any] | None = None) -> BaseProvider:
        turns = self._scripts.setdefault(account.label, [f"Done by {account.label}"])
        return _ScriptedProvider(account.id, account.label, turns, delay=self._delay)


async def _poll_mission(client: AsyncClient, mission_id: str, timeout: float = 5.0) -> dict:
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


def test_workspace_sandbox_security_and_read_tools(tmp_path: Path) -> None:
    """Reject traversal, outside absolute paths, symlinks, .env, .git; allow safe reads."""
    ws = tmp_path / "project"
    ws.mkdir()
    (ws / "README.md").write_text("line1\nHello AgentCorp\nline3\n", encoding="utf-8")
    (ws / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (ws / ".env.example").write_text("APP_NAME=AgentCorp\n", encoding="utf-8")
    (ws / ".git").mkdir()
    (ws / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("nope", encoding="utf-8")
    escape_link = ws / "escape.txt"
    escape_link.symlink_to(outside)

    for bad in ("../outside.txt", str(outside), "escape.txt", ".env", ".git/config", "a.key"):
        with pytest.raises(SandboxSecurityError):
            resolve_safe_path(ws, bad)

    # .env.example is safe to inspect.
    assert resolve_safe_path(ws, ".env.example").name == ".env.example"

    listing = tool_list_files(ws, ".", max_depth=2)
    assert "README.md" in listing
    assert ".env\n" not in listing
    assert ".git" not in listing

    content = tool_read_file(ws, "README.md", start_line=2, end_line=3)
    assert "   2: Hello AgentCorp" in content
    assert "lines 2-3 of 3" in content

    search = tool_search_code(ws, "AgentCorp")
    assert "README.md:2:" in search


@pytest.mark.asyncio
async def test_multi_step_tool_loop_proposal_diff_and_apply(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Agent calls list_files -> read_file -> propose_file_change -> final answer."""
    ws_dir = tmp_path / "demo_repo"
    ws_dir.mkdir()
    target_file = ws_dir / "app.py"
    target_file.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")

    ws_resp = await client.post(
        "/api/v1/workspaces",
        json={"name": "demo_repo", "root_path": str(ws_dir)},
    )
    assert ws_resp.status_code == 201
    ws_id = ws_resp.json()["id"]

    pool = AccountPool(name="scripted-pool")
    acc = Account(
        label="script-acc",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([pool, acc])
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=1))
    await db_session.commit()

    script = [
        '```tool_call\n{"tool": "list_files", "args": {"path": ".", "max_depth": 2}}\n```',
        '```tool_call\n{"tool": "read_file", "args": {"path": "app.py"}}\n```',
        (
            '```tool_call\n{"tool": "propose_file_change", "args": {'
            '"path": "app.py", '
            '"content": "def greet():\\n    return \'hello\'\\n", '
            '"summary": "Update greeting"}}\n```'
        ),
        "Proposed greeting update successfully.",
    ]
    router = SmartPoolRouter(
        session_factory=app_instance.state.session_factory,
        encryptor=app_instance.state.encryptor,
        registry=_ScriptedRegistry({"script-acc": script}),
    )
    app_instance.state.mission_manager._pool_router = router
    app_instance.state.mission_manager._runner._pool_router = router

    await client.patch(
        "/api/v1/agents/code_reviewer/binding",
        json={"target_pool_name": "scripted-pool", "max_steps": 6},
    )

    launch_resp = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Update greet() to return hello",
            "agent_ids": ["code_reviewer"],
            "mode": "safe_review",
        },
    )
    assert launch_resp.status_code == 201
    mission = await _poll_mission(client, launch_resp.json()["id"])
    assert mission["status"] == "completed"

    run = mission["runs"][0]
    assert run["final_output"] == "Proposed greeting update successfully."
    assert len(run["steps"]) >= 4
    assert any(s["tool_name"] == "propose_file_change" for s in run["steps"])

    assert len(mission["proposals"]) == 1
    prop = mission["proposals"][0]
    assert prop["status"] == "pending"
    assert prop["action"] == "modify"
    assert "-    return 'hi'" in prop["unified_diff"]
    assert "+    return 'hello'" in prop["unified_diff"]
    # File on disk MUST remain unchanged prior to approval.
    assert "return 'hi'" in target_file.read_text(encoding="utf-8")

    # Apply proposal writes atomically to disk.
    apply_resp = await client.post(f"/api/v1/proposals/{prop['id']}/apply")
    assert apply_resp.status_code == 200
    assert apply_resp.json()["status"] == "applied"
    assert "return 'hello'" in target_file.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_read_only_mode_blocks_propose_file_change(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """In read_only mode, propose_file_change is rejected and zero proposals are staged."""
    ws_dir = tmp_path / "ro_repo"
    ws_dir.mkdir()
    (ws_dir / "README.md").write_text("hi\n", encoding="utf-8")
    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "ro", "root_path": str(ws_dir)})
    ).json()["id"]

    pool = AccountPool(name="ro-pool")
    acc = Account(
        label="ro-acc",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([pool, acc])
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=1))
    await db_session.commit()

    router = SmartPoolRouter(
        session_factory=app_instance.state.session_factory,
        encryptor=app_instance.state.encryptor,
        registry=_ScriptedRegistry(
            {
                "ro-acc": [
                    (
                        '```tool_call\n{"tool": "propose_file_change", "args": '
                        '{"path": "README.md", "content": "hacked", "summary": "x"}}\n```'
                    ),
                    "Could not modify in read_only mode.",
                ]
            }
        ),
    )
    app_instance.state.mission_manager._pool_router = router
    app_instance.state.mission_manager._runner._pool_router = router

    await client.patch("/api/v1/agents/planner/binding", json={"target_pool_name": "ro-pool"})
    launch = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Audit only",
            "agent_ids": ["planner"],
            "mode": "read_only",
        },
    )
    mission = await _poll_mission(client, launch.json()["id"])
    assert mission["status"] == "completed"
    assert mission["proposals"] == []
    assert any("disabled in `read_only` mode" in s["content"] for s in mission["runs"][0]["steps"])
    assert (ws_dir / "README.md").read_text(encoding="utf-8") == "hi\n"


@pytest.mark.asyncio
async def test_parallel_three_agent_mission_across_two_accounts(
    client: AsyncClient,
    tmp_path: Path,
) -> None:
    """Three employees execute concurrently in one TeamMission across two slow mock accounts."""
    ws_dir = tmp_path / "parallel_repo"
    ws_dir.mkdir()
    (ws_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "par", "root_path": str(ws_dir)})
    ).json()["id"]

    await client.post(
        "/api/v1/accounts",
        json={
            "label": "par-1",
            "provider": "mock",
            "auth_type": "local_gateway",
            "pool_names": ["default"],
            "credentials": {"mock_mode": "slow", "delay_seconds": 0.08},
        },
    )
    await client.post(
        "/api/v1/accounts",
        json={
            "label": "par-2",
            "provider": "mock",
            "auth_type": "local_gateway",
            "pool_names": ["default"],
            "credentials": {"mock_mode": "slow", "delay_seconds": 0.08},
        },
    )

    launch = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Review architecture",
            "agent_ids": ["planner", "code_reviewer", "security_auditor"],
            "mode": "read_only",
        },
    )
    assert launch.status_code == 201
    mission = await _poll_mission(client, launch.json()["id"])
    assert mission["status"] == "completed"
    assert {r["agent_id"] for r in mission["runs"]} == {
        "planner",
        "code_reviewer",
        "security_auditor",
    }
    assert all(r["status"] == "completed" for r in mission["runs"])


@pytest.mark.asyncio
async def test_agent_binding_persistence_and_phase_15_db_upgrade(
    client: AsyncClient,
    tmp_path: Path,
) -> None:
    """Bindings persist via PATCH /agents/{id}/binding and legacy DBs upgrade cleanly."""
    patch_resp = await client.patch(
        "/api/v1/agents/code_reviewer/binding",
        json={
            "target_pool_name": "codex-pool",
            "model_override": "o4-mini",
            "max_steps": 9,
        },
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["target_pool_name"] == "codex-pool"
    assert patch_resp.json()["model_override"] == "o4-mini"
    assert patch_resp.json()["max_steps"] == 9

    agents = (await client.get("/api/v1/agents")).json()["agents"]
    reviewer = next(a for a in agents if a["slug"] == "code_reviewer")
    assert reviewer["target_pool_name"] == "codex-pool"
    assert reviewer["model_override"] == "o4-mini"
    assert reviewer["max_steps"] == 9

    # Verify idempotent upgrade creates all Phase 2 tables without dropping existing data.
    db_file = tmp_path / "phase15_existing.db"
    engine = build_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("CREATE TABLE account_pools (id VARCHAR(36) PRIMARY KEY, name VARCHAR(100));")
            )
            await conn.execute(
                text("INSERT INTO account_pools (id, name) VALUES ('p1', 'codex-pool');")
            )
        await init_db(engine)
        async with engine.connect() as conn:
            tables = {
                row[0]
                for row in (
                    await conn.execute(
                        text("SELECT name FROM sqlite_master WHERE type='table';")
                    )
                )
            }
            for needed in (
                "workspaces",
                "agent_bindings",
                "team_missions",
                "agent_runs",
                "run_steps",
                "file_change_proposals",
            ):
                assert needed in tables
            existing = (
                await conn.execute(text("SELECT name FROM account_pools WHERE id='p1';"))
            ).scalar()
            assert existing == "codex-pool"
    finally:
        await engine.dispose()
