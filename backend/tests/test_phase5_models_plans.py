"""Phase 5 tests: strictly automatic plan/model sync, read-only plan tier, and routing."""

from __future__ import annotations

import asyncio
import base64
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
    extract_codex_plan_from_auth,
    parse_agy_models_output,
    parse_agy_usage_json,
    parse_codex_models_cache,
    parse_copilot_models_payload,
    parse_stored_models,
    validate_effort_level,
    validate_model_id,
)
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter


def _make_fake_jwt(claims: dict[str, Any]) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).decode().rstrip("=")
    return f"{header}.{payload}.sig_not_real"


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
async def test_patch_account_rejects_manual_plan_tier_override(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """`plan_tier` is strictly read-only and PATCH rejects manual overrides with 422."""
    acc = Account(
        label="codex-ro",
        provider=ProviderType.CODEX,
        auth_type=AuthType.CLI_BRIDGE,
        plan_tier=None,
        plan_source="unverified",
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict(
            {"cli_command": ["codex", "exec"], "prompt_mode": "arg"}
        ),
    )
    db_session.add(acc)
    await db_session.commit()

    spoof = await client.patch(
        f"/api/v1/accounts/{acc.id}",
        json={"plan_tier": "Google AI Ultra"},
    )
    assert spoof.status_code == 422

    fetched = await client.get(f"/api/v1/accounts/{acc.id}")
    assert fetched.status_code == 200
    assert fetched.json()["plan_tier"] is None

    # Legitimate non-plan updates still succeed cleanly.
    ok_patch = await client.patch(
        f"/api/v1/accounts/{acc.id}",
        json={"label": "codex-ro-renamed"},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["label"] == "codex-ro-renamed"

    # Legacy fake-catalog rows are filtered out transparently on read.
    legacy = Account(
        label="legacy-fake",
        provider=ProviderType.COPILOT,
        auth_type=AuthType.CLI_BRIDGE,
        plan_tier="Copilot Enterprise",
        plan_source="plan_catalog",
        available_models_json=json.dumps(
            [{"id": "claude-opus-4-1", "label": "Opus", "source": "plan_catalog"}]
        ),
    )
    db_session.add(legacy)
    await db_session.commit()

    legacy_resp = await client.get(f"/api/v1/accounts/{legacy.id}")
    assert legacy_resp.status_code == 200
    assert legacy_resp.json()["plan_tier"] is None
    assert legacy_resp.json()["plan_source"] == "unverified"
    assert legacy_resp.json()["available_models"] == []
    assert parse_stored_models(legacy.available_models_json) == []


@pytest.mark.asyncio
async def test_unsynced_cli_profiles_never_fabricate_catalog(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Empty/unauthenticated CLI profiles return empty models and plan_source='unverified'."""

    async def _fail_agy(
        argv: list[str],
        *,
        profile_dir: Path | None,
        network_config: Any,
        timeout: float = 15.0,
    ) -> tuple[int, str, str]:
        return 1, "", "Error: Please sign in to view available models."

    monkeypatch.setattr("app.providers.model_sync._run_cli_probe", _fail_agy)

    pool = AccountPool(name="cli-only-pool")
    db_session.add(pool)
    await db_session.flush()

    created_ids: list[str] = []
    for svc, prov, cmd in (
        ("agy", ProviderType.ANTIGRAVITY, ["agy", "-p"]),
        ("codex", ProviderType.CODEX, ["codex", "exec"]),
        ("copilot", ProviderType.COPILOT, ["copilot", "-p"]),
    ):
        prof = tmp_path / f"empty_{svc}"
        prof.mkdir()
        acc = Account(
            label=f"empty-{svc}",
            provider=prov,
            auth_type=AuthType.CLI_BRIDGE,
            encrypted_credentials=app_instance.state.encryptor.encrypt_dict(
                {"cli_command": cmd, "prompt_mode": "arg", "profile_dir": str(prof)}
            ),
        )
        db_session.add(acc)
        await db_session.flush()
        db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=10))
        created_ids.append(acc.id)
    await db_session.commit()

    for acc_id in created_ids:
        resp = await client.post(f"/api/v1/accounts/{acc_id}/sync-models")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        account = body["account"]
        assert account["plan_tier"] is None
        assert account["plan_source"] == "unverified"
        assert account["available_models"] == []
        assert account["usage_snapshot"] and account["usage_snapshot"].get("note")

    pool_resp = await client.get("/api/v1/pools/cli-only-pool/models")
    assert pool_resp.status_code == 200
    pm = pool_resp.json()
    assert pm["has_gateway_accounts"] is False
    assert pm["synced_accounts"] == 0
    assert pm["models"] == []


@pytest.mark.asyncio
async def test_auto_detection_codex_copilot_agy_and_pool_aggregation(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify real auto-detection for Codex, Copilot, agy, and gateway without secret leakage."""
    # 1. Codex: auth.json JWT non-secret plan claim + models_cache.json
    codex_profile = tmp_path / "profile_codex"
    codex_dir = codex_profile / "codex"
    codex_dir.mkdir(parents=True)
    secret_codex_tok = "RAW_CODEX_ACCESS_TOKEN_SHOULD_NOT_LEAK"
    fake_id_jwt = _make_fake_jwt(
        {
            "email": "secret_user@example.com",
            "https://api.openai.com/auth": {
                "chatgpt_plan_type": "free",
                "chatgpt_subscription_last_checked": "2026-12-28T23:17:51Z",
            },
        }
    )
    (codex_dir / "auth.json").write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "tokens": {
                    "id_token": fake_id_jwt,
                    "access_token": secret_codex_tok,
                },
            }
        ),
        encoding="utf-8",
    )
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
                            {"effort": "max"},
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    has_auth, detected_tier, _meta = extract_codex_plan_from_auth(codex_dir / "auth.json")
    assert has_auth is True
    assert detected_tier == "ChatGPT Free"
    parsed_codex = parse_codex_models_cache(codex_dir / "models_cache.json")
    assert [m.id for m in parsed_codex] == ["gpt-6-luna"]
    assert parsed_codex[0].effort_levels == ["low", "medium", "high", "xhigh", "max"]

    # 2. Copilot: JSONC config.json + JSONC copilot-user-cache.json + live MockTransport
    copilot_profile = tmp_path / "profile_copilot"
    (copilot_profile / "copilot").mkdir(parents=True)
    (copilot_profile / "cache").mkdir(parents=True)
    secret_gh_tok = "gho_FAKE_GITHUB_TOKEN_NEVER_LEAK_123456"
    (copilot_profile / "copilot" / "config.json").write_text(
        "// User config\n"
        + json.dumps(
            {
                "authTokens": {
                    "https://github.com:demo_user": {"token": secret_gh_tok},
                },
                "lastLoggedInUser": {"host": "https://github.com", "login": "demo_user"},
            }
        ),
        encoding="utf-8",
    )
    (copilot_profile / "cache" / "copilot-user-cache.json").write_text(
        "// Cached user entitlement\n"
        + json.dumps(
            {
                "copilotUserCache": {
                    "u1": {
                        "response": {
                            "access_type_sku": "free_limited_copilot",
                            "copilot_plan": "individual",
                            "endpoints": {"api": "https://api.individual.githubcopilot.com"},
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    copilot_models_fixture = {
        "data": [
            {
                "id": "claude-opus-5.6",
                "name": "Claude Opus 5.6",
                "model_picker_category": "powerful",
                "policy": {"state": "disabled"},
                "billing": {"restricted_to": ["pro_plus", "enterprise"]},
                "capabilities": {
                    "type": "chat",
                    "supports": {"reasoning_effort": ["low", "high", "max"]},
                },
            },
            {
                "id": "text-embedding-3-small",
                "name": "Embedding",
                "capabilities": {"type": "embeddings"},
            },
            {
                "id": "gpt-5.6-luna-free-auto",
                "name": "Free Auto Alias",
                "model_picker_category": "lightweight",
                "billing": {"restricted_to": ["free"]},
                "capabilities": {"type": "chat", "supports": {"reasoning_effort": ["low"]}},
            },
            {
                "id": "gpt-6-luna",
                "name": "GPT-6 Luna",
                "model_picker_category": "lightweight",
                "policy": {"state": "enabled"},
                "billing": {"restricted_to": ["free", "pro", "enterprise"]},
                "capabilities": {
                    "type": "chat",
                    "supports": {
                        "reasoning_effort": ["none", "low", "medium", "high", "xhigh", "max"]
                    },
                },
            },
            {
                "id": "gpt-4.1",
                "name": "GPT-4.1",
                "model_picker_category": "versatile",
                "is_chat_default": True,
                "policy": {"state": "enabled"},
                "capabilities": {"type": "chat", "supports": {}},
            },
        ]
    }
    parsed_cp = parse_copilot_models_payload(copilot_models_fixture, plan_key="free")
    assert [m.id for m in parsed_cp] == ["gpt-6-luna", "gpt-4.1"]
    assert parsed_cp[0].effort_levels == ["none", "low", "medium", "high", "xhigh", "max"]
    assert parsed_cp[1].effort_levels == []
    assert parsed_cp[1].is_default is True

    # 3. Antigravity: `agy models` + `agy usage --json` parsers & probe
    parsed_agy = parse_agy_models_output(
        "Available models:\n* gemini-2.5-pro    Gemini 2.5 Pro\n  gemini-2.5-flash  Flash\n"
    )
    assert [m.id for m in parsed_agy] == ["gemini-2.5-pro", "gemini-2.5-flash"]
    assert parsed_agy[0].effort_levels == []
    agy_tier, agy_usage = parse_agy_usage_json(
        json.dumps(
            {
                "plan_tier": "Google AI Pro",
                "email": "should_strip@example.com",
                "access_token": "should_strip_tok",
                "remaining_pct": 82,
            }
        )
    )
    assert agy_tier == "Google AI Pro"
    assert agy_usage == {"plan_tier": "Google AI Pro", "remaining_pct": 82}

    async def _mock_cli_probe(
        argv: list[str],
        *,
        profile_dir: Path | None,
        network_config: Any,
        timeout: float = 15.0,
    ) -> tuple[int, str, str]:
        if argv == ["agy", "models"]:
            return 0, "* gemini-2.5-pro    Gemini 2.5 Pro\n", ""
        if argv == ["agy", "usage", "--json"]:
            return 0, json.dumps({"plan_tier": "Google AI Pro", "remaining_pct": 90}), ""
        if argv == ["codex", "debug", "models"]:
            # Simulate codex probe leaving existing cache untouched (profile_cache path).
            return 0, "", ""
        return 1, "", "unexpected probe"

    monkeypatch.setattr("app.providers.model_sync._run_cli_probe", _mock_cli_probe)

    async def _mock_http(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.github.com" and req.url.path == "/copilot_internal/user":
            assert req.headers.get("Authorization") == f"token {secret_gh_tok}"
            return httpx.Response(
                200,
                json={
                    "access_type_sku": "free_limited_copilot",
                    "copilot_plan": "individual",
                    "chat_enabled": True,
                    "endpoints": {"api": "https://api.individual.githubcopilot.com"},
                    "quota_snapshots": {
                        "chat": {"remaining": 199, "entitlement": 200, "percent_remaining": 99.5}
                    },
                },
            )
        if req.url.host == "api.individual.githubcopilot.com" and req.url.path == "/models":
            assert req.headers.get("Authorization") == f"Bearer {secret_gh_tok}"
            return httpx.Response(200, json=copilot_models_fixture)
        if req.url.host == "127.0.0.1" and req.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={"data": [{"id": "gpt-6-luna"}, {"id": "gemini-2.5-flash"}]},
            )
        return httpx.Response(404)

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
    copilot_acc = Account(
        label="copilot-01",
        provider=ProviderType.COPILOT,
        auth_type=AuthType.CLI_BRIDGE,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict(
            {
                "cli_command": ["copilot", "-p"],
                "prompt_mode": "arg",
                "profile_dir": str(copilot_profile),
            }
        ),
    )
    agy_acc = Account(
        label="agy-01",
        provider=ProviderType.ANTIGRAVITY,
        auth_type=AuthType.CLI_BRIDGE,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict(
            {"cli_command": ["agy", "-p"], "prompt_mode": "arg"}
        ),
    )
    db_session.add_all([pool, gw_acc, codex_acc, copilot_acc, agy_acc])
    await db_session.flush()
    db_session.add_all(
        [
            AccountPoolMember(account_id=gw_acc.id, pool_id=pool.id, priority=1),
            AccountPoolMember(account_id=codex_acc.id, pool_id=pool.id, priority=2),
            AccountPoolMember(account_id=copilot_acc.id, pool_id=pool.id, priority=3),
            AccountPoolMember(account_id=agy_acc.id, pool_id=pool.id, priority=4),
        ]
    )
    await db_session.commit()

    had_transport = hasattr(app_instance.state, "discovery_transport")
    prev_transport = getattr(app_instance.state, "discovery_transport", None)
    app_instance.state.discovery_transport = httpx.MockTransport(_mock_http)
    try:
        sync_gw = await client.post(f"/api/v1/accounts/{gw_acc.id}/sync-models")
        assert sync_gw.status_code == 200
        assert sync_gw.json()["ok"] is True
        assert sync_gw.json()["account"]["plan_source"] == "live_api"

        sync_cx = await client.post(f"/api/v1/accounts/{codex_acc.id}/sync-models")
        assert sync_cx.status_code == 200
        cx_text = sync_cx.text
        assert secret_codex_tok not in cx_text
        assert "secret_user@example.com" not in cx_text
        cx_acc = sync_cx.json()["account"]
        assert cx_acc["plan_tier"] == "ChatGPT Free"
        assert cx_acc["plan_source"] == "profile_cache"
        assert [m["id"] for m in cx_acc["available_models"]] == ["gpt-6-luna"]

        sync_cp = await client.post(f"/api/v1/accounts/{copilot_acc.id}/sync-models")
        assert sync_cp.status_code == 200
        assert secret_gh_tok not in sync_cp.text
        cp_acc = sync_cp.json()["account"]
        assert cp_acc["plan_tier"] == "Copilot Free"
        assert cp_acc["plan_source"] == "live_api"
        assert [m["id"] for m in cp_acc["available_models"]] == ["gpt-6-luna", "gpt-4.1"]

        sync_agy = await client.post(f"/api/v1/accounts/{agy_acc.id}/sync-models")
        assert sync_agy.status_code == 200
        agy_data = sync_agy.json()["account"]
        assert agy_data["plan_tier"] == "Google AI Pro"
        assert agy_data["plan_source"] == "cli_probe"
        assert [m["id"] for m in agy_data["available_models"]] == ["gemini-2.5-pro"]

        pool_models = await client.get("/api/v1/pools/sync-pool/models")
        assert pool_models.status_code == 200
        pm = pool_models.json()
        assert pm["active_accounts"] == 4
        assert pm["synced_accounts"] == 4
        assert pm["has_gateway_accounts"] is True
        by_id = {m["id"]: m for m in pm["models"]}
        assert by_id["gpt-6-luna"]["available_accounts"] == 3
        assert by_id["gpt-4.1"]["available_accounts"] == 1
        assert by_id["gemini-2.5-pro"]["available_accounts"] == 1
    finally:
        if had_transport:
            app_instance.state.discovery_transport = prev_transport
        elif hasattr(app_instance.state, "discovery_transport"):
            delattr(app_instance.state, "discovery_transport")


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
        effort="max",
    )
    assert codex_argv == [
        "/home/alaa/.npm-global/bin/codex",
        "exec",
        "--skip-git-repo-check",
        "--ephemeral",
        "--model",
        "gpt-6-luna",
        "--effort",
        "max",
    ]

    copilot_argv = inject_cli_model_and_effort_flags(
        ["/home/alaa/.local/bin/copilot", "--silent", "--no-auto-update", "-p"],
        provider="copilot",
        model="claude-sonnet-4-5",
        effort="none",
    )
    assert copilot_argv == [
        "/home/alaa/.local/bin/copilot",
        "--silent",
        "--no-auto-update",
        "--model",
        "claude-sonnet-4-5",
        "--reasoning-effort",
        "none",
        "-p",
    ]

    for valid_effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
        assert validate_effort_level(valid_effort) == valid_effort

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
