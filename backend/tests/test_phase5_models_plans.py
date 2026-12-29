"""Phase 5 tests: migrations, plan/model sync, CLI flag injection, and model-aware routing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, AccountPool, AccountPoolMember, AuthType, ProviderType
from app.db.session import build_engine, init_db
from app.providers.base import (
    BaseProvider,
    ProviderMessage,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.cli_bridge import inject_cli_model_and_effort_flags
from app.providers.model_sync import (
    get_plan_catalog,
    parse_agy_models_output,
    parse_codex_models_cache,
    validate_effort_level,
    validate_model_id,
)
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter


@pytest.mark.asyncio
async def test_phase4_to_phase5_idempotent_sqlite_migration(tmp_path: Path) -> None:
    """Upgrading a Phase 4 DB adds plan/model/effort columns without losing existing rows."""
    db_file = tmp_path / "phase4_legacy.db"
    engine = build_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE accounts ("
                    "id VARCHAR(36) PRIMARY KEY, label VARCHAR(120) NOT NULL, "
                    "provider VARCHAR(50) NOT NULL, auth_type VARCHAR(50) NOT NULL, "
                    "encrypted_credentials TEXT, base_url VARCHAR(500), "
                    "status VARCHAR(32) NOT NULL, cooldown_until DATETIME, "
                    "max_concurrency INTEGER NOT NULL DEFAULT 1, last_used_at DATETIME, "
                    "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL);"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE agent_bindings ("
                    "agent_id VARCHAR(100) PRIMARY KEY, target_pool_name VARCHAR(100) NOT NULL, "
                    "model_override VARCHAR(200), enabled_skills_json JSON NOT NULL DEFAULT '[]', "
                    "max_steps INTEGER NOT NULL DEFAULT 6, updated_at DATETIME NOT NULL);"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO accounts (id, label, provider, auth_type, status, created_at, "
                    "updated_at) VALUES ('a1', 'Legacy', 'codex', 'cli_bridge', 'active', "
                    "'2026-01-01', '2026-01-01');"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO agent_bindings (agent_id, target_pool_name, model_override, "
                    "updated_at) VALUES ('planner', 'codex-pool', 'gpt-5-codex', '2026-01-01');"
                )
            )

        await init_db(engine)
        await init_db(engine)

        async with engine.connect() as conn:
            acc_cols = {
                row[1] for row in (await conn.execute(text("PRAGMA table_info(accounts);")))
            }
            assert {
                "plan_tier",
                "plan_source",
                "available_models_json",
                "usage_snapshot_json",
                "models_synced_at",
            }.issubset(acc_cols)

            bind_cols = {
                row[1] for row in (await conn.execute(text("PRAGMA table_info(agent_bindings);")))
            }
            assert "effort_override" in bind_cols

            label = (
                await conn.execute(text("SELECT label FROM accounts WHERE id='a1';"))
            ).scalar()
            model_ov = (
                await conn.execute(
                    text("SELECT model_override FROM agent_bindings WHERE agent_id='planner';")
                )
            ).scalar()
            assert label == "Legacy"
            assert model_ov == "gpt-5-codex"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_live_gateway_sync_codex_cache_plan_filter_and_pool_aggregation(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Sync live gateway models, parse Codex cache & agy output, filter tiers, aggregate pool."""
    # 1. Plan-tier strict filtering
    _, agy_free = get_plan_catalog("antigravity", "Free")
    _, agy_ultra = get_plan_catalog("antigravity", "Google AI Ultra")
    assert {m.id for m in agy_free} == {"gemini-2.5-flash"}
    assert "gemini-3-pro" in {m.id for m in agy_ultra}
    assert "gemini-3-pro" not in {m.id for m in agy_free}

    # 2. Parse Codex models_cache.json (skips visibility=hide, keeps reasoning levels)
    codex_profile = tmp_path / "profile_codex"
    codex_dir = codex_profile / "codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "models_cache.json").write_text(
        json.dumps(
            {
                "models": [
                    {
                        "slug": "hidden-internal",
                        "display_name": "Hidden",
                        "visibility": "hide",
                        "priority": 1,
                    },
                    {
                        "slug": "gpt-6-luna",
                        "display_name": "GPT-6 Luna",
                        "visibility": "list",
                        "priority": 2,
                        "default_reasoning_level": "medium",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                            {"effort": "xhigh"},
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    parsed_codex = parse_codex_models_cache(codex_dir / "models_cache.json")
    assert [m.id for m in parsed_codex] == ["gpt-6-luna"]
    assert parsed_codex[0].effort_levels == ["low", "medium", "high", "xhigh"]

    # 3. Parse agy models text output
    parsed_agy = parse_agy_models_output(
        "Available models:\n* gemini-2.5-pro    Gemini 2.5 Pro\n  gemini-2.5-flash  Flash\n"
    )
    assert [m.id for m in parsed_agy] == ["gemini-2.5-pro", "gemini-2.5-flash"]

    # 4. Sync OpenAI-compatible gateway + Codex cache account and aggregate via pool endpoint
    pool = AccountPool(name="sync-pool")
    gw_acc = Account(
        label="gw-local",
        provider=ProviderType.OPENAI_COMPATIBLE,
        auth_type=AuthType.LOCAL_GATEWAY,
        base_url="http://127.0.0.1:20128/v1",
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"api_key": "sk-test"}),
    )
    codex_acc = Account(
        label="codex-01",
        provider=ProviderType.CODEX,
        auth_type=AuthType.CLI_BRIDGE,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict(
            {
                "cli_command": ["codex", "exec"],
                "prompt_mode": "arg",
                "profile_dir": str(codex_profile),
            }
        ),
    )
    db_session.add_all([pool, gw_acc, codex_acc])
    await db_session.flush()
    db_session.add_all(
        [
            AccountPoolMember(account_id=gw_acc.id, pool_id=pool.id, priority=1),
            AccountPoolMember(account_id=codex_acc.id, pool_id=pool.id, priority=2),
        ]
    )
    await db_session.commit()

    async def _mock_gw(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": [{"id": "gpt-6-luna"}, {"id": "gemini-2.5-flash"}]},
        )

    app_instance.state.discovery_transport = httpx.MockTransport(_mock_gw)

    sync_gw = await client.post(f"/api/v1/accounts/{gw_acc.id}/sync-models")
    assert sync_gw.status_code == 200
    assert sync_gw.json()["ok"] is True
    assert sync_gw.json()["account"]["plan_source"] == "live_api"
    assert len(sync_gw.json()["account"]["available_models"]) == 2

    sync_cx = await client.post(f"/api/v1/accounts/{codex_acc.id}/sync-models")
    assert sync_cx.status_code == 200
    assert sync_cx.json()["ok"] is True
    assert sync_cx.json()["account"]["plan_source"] == "profile_cache"

    pool_models = await client.get("/api/v1/pools/sync-pool/models")
    assert pool_models.status_code == 200
    pm = pool_models.json()
    assert pm["active_accounts"] == 2
    assert pm["synced_accounts"] == 2
    by_id = {m["id"]: m for m in pm["models"]}
    assert by_id["gpt-6-luna"]["available_accounts"] == 2
    assert by_id["gemini-2.5-flash"]["available_accounts"] == 1


def test_cli_bridge_flag_injection_and_input_validation() -> None:
    """Verified flags are placed accurately per CLI; malicious strings are rejected."""
    agy_argv = inject_cli_model_and_effort_flags(
        ["/home/alaa/.local/bin/agy", "--output-format", "text", "-p"],
        provider="antigravity",
        model="gemini-2.5-pro",
        effort="high",
    )
    assert agy_argv == [
        "/home/alaa/.local/bin/agy",
        "--output-format",
        "text",
        "--model",
        "gemini-2.5-pro",
        "--effort",
        "high",
        "-p",
    ]

    codex_argv = inject_cli_model_and_effort_flags(
        ["/home/alaa/.npm-global/bin/codex", "exec", "--skip-git-repo-check", "--ephemeral"],
        provider="codex",
        model="gpt-6-luna",
        effort="xhigh",
    )
    assert codex_argv == [
        "/home/alaa/.npm-global/bin/codex",
        "exec",
        "--skip-git-repo-check",
        "--ephemeral",
        "--model",
        "gpt-6-luna",
        "--effort",
        "xhigh",
    ]

    copilot_argv = inject_cli_model_and_effort_flags(
        ["/home/alaa/.local/bin/copilot", "--silent", "--no-auto-update", "-p"],
        provider="copilot",
        model="claude-sonnet-4-5",
        effort="medium",
    )
    assert copilot_argv == [
        "/home/alaa/.local/bin/copilot",
        "--silent",
        "--no-auto-update",
        "--model",
        "claude-sonnet-4-5",
        "--reasoning-effort",
        "medium",
        "-p",
    ]

    for evil in ("--exec=evil", "gpt-5; rm -rf /", "-m", "bad\nmodel"):
        with pytest.raises(ValueError):
            validate_model_id(evil)

    for bad_effort in ("turbo", "max;evil", "--effort"):
        with pytest.raises(ValueError):
            validate_effort_level(bad_effort)


@pytest.mark.asyncio
async def test_model_aware_routing_prefers_matching_account(
    app_instance: FastAPI,
    db_session: AsyncSession,
) -> None:
    """When requesting `model-pro`, SmartPoolRouter routes directly to the account unlocking it."""
    pool = AccountPool(name="model-pref-pool")
    acc_basic = Account(
        label="basic-acc",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
        available_models_json=json.dumps([{"id": "model-basic", "label": "Basic"}]),
    )
    acc_pro = Account(
        label="pro-acc",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
        available_models_json=json.dumps([{"id": "model-pro", "label": "Pro"}]),
    )
    db_session.add_all([pool, acc_basic, acc_pro])
    await db_session.flush()
    db_session.add_all(
        [
            AccountPoolMember(account_id=acc_basic.id, pool_id=pool.id, priority=1),
            AccountPoolMember(account_id=acc_pro.id, pool_id=pool.id, priority=10),
        ]
    )
    await db_session.commit()

    routed = await app_instance.state.pool_router.complete(
        "model-pref-pool",
        ProviderRequest(
            messages=[ProviderMessage(role="user", content="hello")],
            model="model-pro",
        ),
    )
    assert routed.used_account_label == "pro-acc"


@pytest.mark.asyncio
async def test_binding_model_and_effort_propagate_through_runner(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Saved model_override & effort_override propagate all the way into ProviderRequest."""
    ws_dir = tmp_path / "effort_repo"
    ws_dir.mkdir()
    (ws_dir / "README.md").write_text("hi\n", encoding="utf-8")
    ws_id = (
        await client.post("/api/v1/workspaces", json={"name": "eff", "root_path": str(ws_dir)})
    ).json()["id"]

    pool = AccountPool(name="effort-pool")
    acc = Account(
        label="effort-acc",
        provider=ProviderType.MOCK,
        auth_type=AuthType.LOCAL_GATEWAY,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict({"mock_mode": "ok"}),
    )
    db_session.add_all([pool, acc])
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=1))
    await db_session.commit()

    captured: list[ProviderRequest] = []

    class _CaptureProvider(BaseProvider):
        def __init__(self, account_id: str) -> None:
            self._account_id = account_id

        @property
        def provider_name(self) -> str:
            return "mock"

        async def generate(self, request: ProviderRequest) -> ProviderResponse:
            captured.append(request)
            return ProviderResponse(
                content="Done with effort.",
                model=request.model or "mock",
                provider="mock",
                account_id=self._account_id,
                usage=TokenUsage(total_tokens=10),
            )

        async def health_check(self) -> bool:
            return True

    class _CaptureRegistry(ProviderRegistry):
        def create(
            self,
            account: Account,
            credentials: dict[str, Any] | None = None,
        ) -> BaseProvider:
            return _CaptureProvider(account.id)

    router = SmartPoolRouter(
        session_factory=app_instance.state.session_factory,
        encryptor=app_instance.state.encryptor,
        registry=_CaptureRegistry(),
    )
    app_instance.state.mission_manager._pool_router = router
    app_instance.state.mission_manager._runner._pool_router = router

    patch = await client.patch(
        "/api/v1/agents/code_reviewer/binding",
        json={
            "target_pool_name": "effort-pool",
            "model_override": "gpt-6-luna",
            "effort_override": "xhigh",
            "max_steps": 4,
        },
    )
    assert patch.status_code == 200
    assert patch.json()["model_override"] == "gpt-6-luna"
    assert patch.json()["effort_override"] == "xhigh"

    # Reject malicious model_override / effort_override at API boundary
    bad = await client.patch(
        "/api/v1/agents/code_reviewer/binding",
        json={"model_override": "--exec=evil"},
    )
    assert bad.status_code == 422

    launch = await client.post(
        "/api/v1/missions",
        json={
            "workspace_id": ws_id,
            "prompt": "Quick check",
            "agent_ids": ["code_reviewer"],
            "mode": "read_only",
        },
    )
    assert launch.status_code == 201
    mid = launch.json()["id"]

    deadline = asyncio.get_running_loop().time() + 5.0
    while asyncio.get_running_loop().time() < deadline:
        m = (await client.get(f"/api/v1/missions/{mid}")).json()
        if m["status"] == "completed":
            break
        await asyncio.sleep(0.05)

    assert len(captured) == 1
    assert captured[0].model == "gpt-6-luna"
    assert captured[0].effort == "xhigh"
