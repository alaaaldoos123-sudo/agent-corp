"""Phase 4 tests: security hardening, intent-only nudge, Studio CRUD, and usage analytics."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import (
    Account,
    AccountPool,
    AccountPoolMember,
    AgentBinding,
    AuthType,
    ProviderType,
)
from app.main import create_app
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.asyncio
async def test_cors_and_optional_api_token_hardening(tmp_path: Path) -> None:
    """CORS stays explicit (no wildcard/credentials) and optional API token enforces auth."""
    settings = Settings(
        app_name="AgentCorp",
        app_env="testing",
        app_version="0.4.0",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'sec.db').as_posix()}",
        agents_dir=REPO_ROOT / "agents",
        skills_dir=REPO_ROOT / "skills",
        master_key_file=tmp_path / ".key",
        profiles_dir=tmp_path / "profiles",
        network_settings_file=tmp_path / "net.json",
        api_token="secret-local-token",
        log_level="WARNING",
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Allowed CORS preflight
            ok_preflight = await client.options(
                "/api/v1/accounts",
                headers={
                    "Origin": "http://127.0.0.1:5173",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert ok_preflight.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
            assert ok_preflight.headers.get("access-control-allow-credentials") is None
            assert ok_preflight.headers.get("access-control-allow-methods") != "*"

            # Disallowed CORS origin
            bad_preflight = await client.options(
                "/api/v1/accounts",
                headers={
                    "Origin": "https://evil.example",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert bad_preflight.headers.get("access-control-allow-origin") is None

            # Health stays publicly reachable
            assert (await client.get("/api/v1/health")).status_code == 200

            # Protected endpoints reject missing/wrong token and accept valid headers/query
            assert (await client.get("/api/v1/accounts")).status_code == 401
            assert (
                await client.get(
                    "/api/v1/accounts",
                    headers={"X-AgentCorp-Token": "wrong"},
                )
            ).status_code == 401
            assert (
                await client.get(
                    "/api/v1/accounts",
                    headers={"X-AgentCorp-Token": "secret-local-token"},
                )
            ).status_code == 200
            assert (
                await client.get(
                    "/api/v1/accounts",
                    headers={"Authorization": "Bearer secret-local-token"},
                )
            ).status_code == 200
            assert (
                await client.get("/api/v1/accounts?token=secret-local-token")
            ).status_code == 200


@pytest.mark.asyncio
async def test_discover_models_ssrf_guard_allows_localhost_blocks_metadata(
    app_instance: FastAPI,
    client: AsyncClient,
) -> None:
    """Block file:// and link-local metadata while keeping local dev gateways working."""
    for blocked in (
        "file:///etc/passwd",
        "ftp://127.0.0.1/models",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://0.0.0.0:8000/v1",
    ):
        resp = await client.post(
            "/api/v1/accounts/discover-models",
            json={
                "provider": "openai_compatible",
                "base_url": blocked,
                "probe_windows_host": False,
            },
        )
        assert resp.status_code == 400, f"Expected 400 for {blocked}, got {resp.status_code}"

    async def _mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "local-model-1"}]})

    app_instance.state.discovery_transport = httpx.MockTransport(_mock_handler)
    ok_resp = await client.post(
        "/api/v1/accounts/discover-models",
        json={
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:20128/v1",
            "probe_windows_host": False,
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["ok"] is True
    assert ok_resp.json()["models"] == ["local-model-1"]


@pytest.mark.asyncio
async def test_intent_only_deferred_stop_triggers_nudge_and_recovers(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Brief Arabic intent-only reply triggers one nudge and recovers via read_file."""
    ws_dir = tmp_path / "intent_repo"
    ws_dir.mkdir()
    (ws_dir / "routes.py").write_text("ROUTE_SENTINEL = 'OK'\n", encoding="utf-8")

    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "intent", "root_path": str(ws_dir)})
    ).json()["id"]

    pool = AccountPool(name="intent-pool")
    acc = Account(
        label="intent-acc",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([pool, acc])
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=1))
    await db_session.commit()

    recorded_requests: list[ProviderRequest] = []
    turns = [
        "سأقوم الآن بفحص ملفات المسارات في المشروع.",
        '```tool_call\n{"tool": "read_file", "args": {"path": "routes.py"}}\n```',
        "Found ROUTE_SENTINEL = 'OK' in routes.py.",
    ]

    class _IntentProvider(BaseProvider):
        def __init__(self, account_id: str) -> None:
            self._account_id = account_id

        @property
        def provider_name(self) -> str:
            return "mock"

        async def generate(self, request: ProviderRequest) -> ProviderResponse:
            recorded_requests.append(request)
            return ProviderResponse(
                content=turns.pop(0) if turns else "done",
                model="intent-mock",
                provider="mock",
                account_id=self._account_id,
                usage=TokenUsage(total_tokens=10),
            )

        async def health_check(self) -> bool:
            return True

    class _IntentRegistry(ProviderRegistry):
        def create(
            self,
            account: Account,
            credentials: dict[str, Any] | None = None,
        ) -> BaseProvider:
            return _IntentProvider(account.id)

    router = SmartPoolRouter(
        session_factory=app_instance.state.session_factory,
        encryptor=app_instance.state.encryptor,
        registry=_IntentRegistry(),
    )
    app_instance.state.mission_manager._pool_router = router
    app_instance.state.mission_manager._runner._pool_router = router

    await client.patch(
        "/api/v1/agents/code_reviewer/binding",
        json={"target_pool_name": "intent-pool", "max_steps": 6},
    )

    launch = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Check routes.py",
            "agent_ids": ["code_reviewer"],
            "mode": "read_only",
        },
    )
    assert launch.status_code == 201
    mission_id = launch.json()["id"]

    deadline = asyncio.get_running_loop().time() + 5.0
    final: dict[str, Any] = {}
    while asyncio.get_running_loop().time() < deadline:
        final = (await client.get(f"/api/v1/missions/{mission_id}")).json()
        if final["status"] in ("completed", "failed", "partial", "cancelled"):
            break
        await asyncio.sleep(0.05)

    assert final["status"] == "completed"
    run = final["runs"][0]
    assert run["final_output"] == "Found ROUTE_SENTINEL = 'OK' in routes.py."
    assert any(
        s["tool_name"] == "read_file" and "ROUTE_SENTINEL" in s["content"] for s in run["steps"]
    )
    assert any(
        "did not output a tool_call block" in m.content for m in recorded_requests[1].messages
    )


@pytest.mark.asyncio
async def test_company_studio_agents_and_skills_crud_isolated(tmp_path: Path) -> None:
    """CRUD on isolated temp agents/ and skills/ dirs reloads cleanly and protects planner."""
    agents_copy = tmp_path / "agents"
    skills_copy = tmp_path / "skills"
    shutil.copytree(REPO_ROOT / "agents", agents_copy)
    shutil.copytree(REPO_ROOT / "skills", skills_copy)

    settings = Settings(
        app_name="AgentCorp",
        app_env="testing",
        app_version="0.4.0",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'studio.db').as_posix()}",
        agents_dir=agents_copy,
        skills_dir=skills_copy,
        master_key_file=tmp_path / ".key",
        profiles_dir=tmp_path / "profiles",
        network_settings_file=tmp_path / "net.json",
        log_level="WARNING",
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Invalid slugs rejected
            bad_skill = await client.post(
                "/api/v1/skills",
                json={"slug": "../evil", "name": "Bad", "content": "nope"},
            )
            assert bad_skill.status_code == 400

            bad_agent = await client.post(
                "/api/v1/agents",
                json={
                    "slug": "BAD SLUG",
                    "name": "Bad",
                    "role_title": "Bad",
                    "system_prompt": "nope",
                },
            )
            assert bad_agent.status_code == 400

            # Skill create -> update
            s_create = await client.post(
                "/api/v1/skills",
                json={
                    "slug": "qa_checklist",
                    "name": "QA Checklist",
                    "description": "Regression checks",
                    "tags": ["qa", "tests"],
                    "content": "# QA\n- [ ] Verify edge cases",
                },
            )
            assert s_create.status_code == 201
            assert (skills_copy / "qa_checklist.md").is_file()

            # Duplicate rejected
            assert (
                await client.post(
                    "/api/v1/skills",
                    json={"slug": "qa_checklist", "name": "Dup", "content": "x"},
                )
            ).status_code == 409

            s_upd = await client.put(
                "/api/v1/skills/qa_checklist",
                json={
                    "name": "QA Checklist v2",
                    "description": "Updated",
                    "tags": ["qa"],
                    "content": "# QA v2\n- [ ] Verify security",
                },
            )
            assert s_upd.status_code == 200
            assert s_upd.json()["name"] == "QA Checklist v2"

            # Agent create -> update
            a_create = await client.post(
                "/api/v1/agents",
                json={
                    "slug": "qa_lead",
                    "name": "Nova",
                    "role_title": "QA Lead",
                    "department": "Quality",
                    "description": "Tests releases",
                    "system_prompt": "Verify every edge case.",
                    "skills": ["qa_checklist"],
                    "target_pool_name": "default",
                    "max_steps": 8,
                },
            )
            assert a_create.status_code == 201
            assert (agents_copy / "qa_lead.yaml").is_file()
            assert a_create.json()["is_builtin"] is False
            assert a_create.json()["max_steps"] == 8

            a_upd = await client.put(
                "/api/v1/agents/qa_lead",
                json={
                    "name": "Nova Prime",
                    "role_title": "Staff QA Lead",
                    "department": "Quality",
                    "description": "Updated desc",
                    "system_prompt": "Verify thoroughly.",
                    "skills": ["qa_checklist"],
                    "target_pool_name": "codex-pool",
                    "max_steps": 10,
                },
            )
            assert a_upd.status_code == 200
            assert a_upd.json()["name"] == "Nova Prime"
            assert a_upd.json()["target_pool_name"] == "codex-pool"
            assert a_upd.json()["max_steps"] == 10

            # Deleting skill strips dangling references from AgentBinding
            assert (await client.delete("/api/v1/skills/qa_checklist")).status_code == 204
            assert not (skills_copy / "qa_checklist.md").exists()
            async with app.state.session_factory() as session:
                binding = await session.get(AgentBinding, "qa_lead")
                assert binding is not None
                assert "qa_checklist" not in binding.enabled_skills_json

            # Core planner MUST be protected from deletion
            del_planner = await client.delete("/api/v1/agents/planner")
            assert del_planner.status_code == 400

            # Custom agent deletes cleanly
            assert (await client.delete("/api/v1/agents/qa_lead")).status_code == 204
            assert not (agents_copy / "qa_lead.yaml").exists()


@pytest.mark.asyncio
async def test_analytics_overview_tracks_load_distribution_and_failovers(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """SmartPoolRouter records per-attempt usage logs exposed via /api/v1/analytics/overview."""
    pool = AccountPool(name="an-pool")
    acc1 = Account(
        label="acc-rl",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict(
            {"mock_mode": "rate_limit"}
        ),
    )
    acc2 = Account(
        label="acc-ok",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([pool, acc1, acc2])
    await db_session.flush()
    db_session.add_all(
        [
            AccountPoolMember(account_id=acc1.id, pool_id=pool.id, priority=1),
            AccountPoolMember(account_id=acc2.id, pool_id=pool.id, priority=2),
        ]
    )
    await db_session.commit()

    # Force failover strategy so acc-rl runs first, triggers 429, and fails over to acc-ok.
    pool.strategy = pool.strategy.__class__.FAILOVER
    await db_session.commit()

    router: SmartPoolRouter = app_instance.state.pool_router
    req = ProviderRequest(messages=[ProviderMessage(role="user", content="hello analytics")])
    await router.complete("an-pool", req, agent_id="code_reviewer", source="mission")
    await router.complete("an-pool", req, agent_id="planner", source="orchestrator")

    overview_resp = await client.get("/api/v1/analytics/overview?window=24h")
    assert overview_resp.status_code == 200
    data = overview_resp.json()

    # Attempt 1: acc-rl (rate_limited), Attempt 2: acc-ok (success), Attempt 3: acc-ok (success)
    assert data["summary"]["total_requests"] == 3
    assert data["summary"]["success_count"] == 2
    assert data["summary"]["failover_count"] == 1
    assert data["summary"]["failure_count"] == 1
    assert len(data["by_account"]) == 2
    assert {item["account_label"] for item in data["by_account"]} == {"acc-rl", "acc-ok"}
    assert sum(item["load_share_pct"] for item in data["by_account"]) == pytest.approx(
        100.0, abs=0.2
    )
    assert any(p["pool_name"] == "an-pool" and p["failover_count"] == 1 for p in data["by_pool"])
    assert {a["agent_id"] for a in data["by_agent"]} == {"code_reviewer", "planner"}
    assert len(data["recent_events"]) == 3

    clear_resp = await client.delete("/api/v1/analytics/logs")
    assert clear_resp.status_code == 200
    assert clear_resp.json()["deleted"] == 3
    after = (await client.get("/api/v1/analytics/overview?window=all")).json()
    assert after["summary"]["total_requests"] == 0
