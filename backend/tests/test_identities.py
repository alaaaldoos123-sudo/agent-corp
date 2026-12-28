"""Comprehensive tests for AccountIdentity, SQLite upgrade, PTY login flows, and CLI Doctor."""

from __future__ import annotations

import asyncio
import stat
import sys
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import build_engine, init_db
from app.providers.base import ProviderMessage, ProviderRequest
from app.providers.cli_bridge import CLIBridgeProvider
from app.providers.presets import build_isolated_env, strip_ansi


def _req(prompt: str = "ping") -> ProviderRequest:
    return ProviderRequest(messages=[ProviderMessage(role="user", content=prompt)])


async def _poll_until(
    client: AsyncClient,
    session_id: str,
    predicate,
    timeout: float = 5.0,
) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    last: dict = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/api/v1/identities/login-sessions/{session_id}")
        assert resp.status_code == 200
        last = resp.json()
        if predicate(last):
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(f"Timed out waiting for login session {session_id}: last={last}")


@pytest.mark.asyncio
async def test_identity_crud_and_isolated_env_permissions(client: AsyncClient) -> None:
    """Identities create unique slugs, 0700 dirs, distinct isolated envs, and drop host keys."""
    resp_a = await client.post(
        "/api/v1/identities",
        json={"label": "Google 01", "email": "u1@gmail.com", "notes": "Primary"},
    )
    resp_b = await client.post(
        "/api/v1/identities",
        json={"label": "Google 01", "email": "u2@gmail.com"},
    )
    assert resp_a.status_code == 201
    assert resp_b.status_code == 201

    id_a = resp_a.json()
    id_b = resp_b.json()
    assert id_a["slug"] == "google-01"
    assert id_b["slug"] == "google-01-02"
    assert len(id_a["services"]) == 3
    assert {s["service"] for s in id_a["services"]} == {"gemini", "codex", "copilot"}

    dir_a = Path(id_a["profile_dir"])
    dir_b = Path(id_b["profile_dir"])
    assert dir_a.is_dir()
    assert dir_b.is_dir()
    assert stat.S_IMODE(dir_a.stat().st_mode) == 0o700
    for sub in ("home", "config", "data", "cache", "codex", "gh", "gemini"):
        assert stat.S_IMODE((dir_a / sub).stat().st_mode) == 0o700

    fake_host_env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "en_US.UTF-8",
        "OPENAI_API_KEY": "should-never-leak",
        "GEMINI_API_KEY": "should-never-leak",
    }
    env_a = build_isolated_env(dir_a, base_env=fake_host_env)
    env_b = build_isolated_env(dir_b, base_env=fake_host_env)

    for key in ("HOME", "XDG_CONFIG_HOME", "CODEX_HOME", "GH_CONFIG_DIR", "GEMINI_CLI_HOME"):
        assert env_a[key] != env_b[key]
        assert str(dir_a) in env_a[key]
        assert str(dir_b) in env_b[key]

    assert env_a["BROWSER"] == "echo"
    assert "OPENAI_API_KEY" not in env_a
    assert "GEMINI_API_KEY" not in env_a

    # List & Delete identity cleanly.
    list_resp = await client.get("/api/v1/identities")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 2
    assert (await client.delete(f"/api/v1/identities/{id_b['id']}")).status_code == 204
    assert len((await client.get("/api/v1/identities")).json()) == 1


@pytest.mark.asyncio
async def test_idempotent_sqlite_upgrade_adds_identity_id(tmp_path: Path) -> None:
    """An existing Phase 1 `accounts` table without `identity_id` upgrades cleanly."""
    db_file = tmp_path / "legacy_phase1.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    engine = build_engine(db_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    CREATE TABLE accounts (
                        id VARCHAR(36) PRIMARY KEY,
                        label VARCHAR(120) NOT NULL,
                        provider VARCHAR(30) NOT NULL,
                        auth_type VARCHAR(30) NOT NULL,
                        encrypted_credentials TEXT,
                        base_url VARCHAR(500),
                        status VARCHAR(30) NOT NULL,
                        cooldown_until DATETIME,
                        max_concurrency INTEGER NOT NULL DEFAULT 1,
                        last_used_at DATETIME,
                        created_at DATETIME NOT NULL,
                        updated_at DATETIME NOT NULL
                    );
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO accounts (
                        id, label, provider, auth_type, status,
                        max_concurrency, created_at, updated_at
                    )
                    VALUES (
                        'legacy-1', 'Old Key', 'openai_compatible', 'api_key',
                        'active', 1, '2026-01-01', '2026-01-01'
                    );
                    """
                )
            )

        # Running init_db twice must be completely idempotent and preserve rows.
        await init_db(engine)
        await init_db(engine)

        async with engine.connect() as conn:
            cols = {row[1] for row in (await conn.execute(text("PRAGMA table_info(accounts);")))}
            assert "identity_id" in cols
            row = (
                await conn.execute(
                    text("SELECT id, label, identity_id FROM accounts WHERE id = 'legacy-1';")
                )
            ).fetchone()
            assert row is not None
            assert row[0] == "legacy-1"
            assert row[1] == "Old Key"
            assert row[2] is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_interactive_login_flow_extracts_url_code_and_provisions_account(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Fake PTY CLI prints URL + device code, receives /input, exits 0, and links Account."""
    id_resp = await client.post(
        "/api/v1/identities",
        json={"label": "Google Flow", "email": "flow@gmail.com"},
    )
    identity_id = id_resp.json()["id"]

    fake_cli = (
        "import sys; "
        "print('\\x1b[32mOpen: https://accounts.example.com/oauth?step=1\\x1b[0m', flush=True); "
        "print('Enter code: ABCD-1234', flush=True); "
        "code = sys.stdin.readline().strip(); "
        "print(f'Received={code}', flush=True); "
        "sys.exit(0 if code == 'VERIFY-999' else 2)"
    )
    start_resp = await client.post(
        f"/api/v1/identities/{identity_id}/connect/gemini",
        json={
            "login_command": [sys.executable, "-u", "-c", fake_cli],
            "completion_command": [sys.executable, "-c", "print('ok')"],
            "prompt_mode": "stdin",
        },
    )
    assert start_resp.status_code == 200
    session_id = start_resp.json()["session_id"]

    ready = await _poll_until(
        client,
        session_id,
        lambda s: s["auth_url"] is not None and s["device_code"] is not None,
    )
    assert ready["auth_url"] == "https://accounts.example.com/oauth?step=1"
    assert ready["device_code"] == "ABCD-1234"
    assert ready["status"] == "awaiting_user"

    inp_resp = await client.post(
        f"/api/v1/identities/login-sessions/{session_id}/input",
        json={"text": "VERIFY-999", "append_newline": True},
    )
    assert inp_resp.status_code == 200

    done = await _poll_until(
        client,
        session_id,
        lambda s: s["status"] in ("authenticated", "failed", "cancelled"),
    )
    assert done["status"] == "authenticated"
    assert done["created_account_id"] is not None

    # Verify auto-created account is linked to identity & attached to gemini-pool + default.
    accounts = (await client.get("/api/v1/accounts")).json()
    linked = [a for a in accounts if a["id"] == done["created_account_id"]]
    assert len(linked) == 1
    assert linked[0]["identity_id"] == identity_id
    assert linked[0]["provider"] == "gemini"
    assert linked[0]["auth_type"] == "cli_bridge"
    assert set(linked[0]["pool_names"]) == {"gemini-pool", "default"}
    assert linked[0]["has_credentials"] is True

    # Identity endpoint shows Gemini slot connected.
    identities = (await client.get("/api/v1/identities")).json()
    gemini_slot = next(s for s in identities[0]["services"] if s["service"] == "gemini")
    assert gemini_slot["connected"] is True
    assert gemini_slot["account_id"] == done["created_account_id"]
    _ = db_session


@pytest.mark.asyncio
async def test_login_session_confirm_after_repl_and_cancel(client: AsyncClient) -> None:
    """Confirm terminates a hanging REPL login and provisions the account; cancel stops cleanly."""
    id_resp = await client.post("/api/v1/identities", json={"label": "REPL User"})
    identity_id = id_resp.json()["id"]

    repl_cli = (
        "import time; "
        "print('Login URL https://chatgpt.example.com/device', flush=True); "
        "print('Code: WXYZ-5678', flush=True); "
        "time.sleep(30)"
    )
    start_resp = await client.post(
        f"/api/v1/identities/{identity_id}/connect/codex",
        json={"login_command": [sys.executable, "-u", "-c", repl_cli]},
    )
    assert start_resp.status_code == 200
    session_id = start_resp.json()["session_id"]

    await _poll_until(client, session_id, lambda s: s["device_code"] == "WXYZ-5678")

    confirm_resp = await client.post(f"/api/v1/identities/login-sessions/{session_id}/confirm")
    assert confirm_resp.status_code == 200
    confirmed = confirm_resp.json()
    assert confirmed["status"] == "authenticated"
    assert confirmed["created_account_id"] is not None

    # Test cancel flow.
    cancel_start = await client.post(
        f"/api/v1/identities/{identity_id}/connect/copilot",
        json={"login_command": [sys.executable, "-u", "-c", "import time; time.sleep(30)"]},
    )
    assert cancel_start.status_code == 200
    cancel_id = cancel_start.json()["session_id"]
    cancel_resp = await client.post(f"/api/v1/identities/login-sessions/{cancel_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cli_bridge_ansi_strip_and_parallel_isolated_execution(tmp_path: Path) -> None:
    """CLIBridgeProvider strips ANSI codes and runs 2 identities concurrently in isolation."""
    assert strip_ansi("\x1b[31mHello\x1b[0m \x1b]0;title\x07World\r\n") == "Hello World\n"

    dir_1 = tmp_path / "profile-1"
    dir_2 = tmp_path / "profile-2"
    script = (
        "import os, sys, time; "
        "prompt = sys.stdin.read().strip(); "
        "time.sleep(0.05); "
        "print(f\"\\x1b[32m{os.environ['CODEX_HOME']}|{os.environ['HOME']}|{prompt}\\x1b[0m\")"
    )
    p1 = CLIBridgeProvider(
        provider="codex",
        credentials={
            "cli_command": [sys.executable, "-c", script],
            "prompt_mode": "stdin",
            "profile_dir": str(dir_1),
        },
    )
    p2 = CLIBridgeProvider(
        provider="codex",
        credentials={
            "cli_command": [sys.executable, "-c", script],
            "prompt_mode": "stdin",
            "profile_dir": str(dir_2),
        },
    )

    r1, r2 = await asyncio.gather(p1.generate(_req("task-1")), p2.generate(_req("task-2")))
    assert "\x1b[" not in r1.content
    assert str(dir_1 / "codex") in r1.content
    assert str(dir_2 / "codex") in r2.content
    assert r1.content.endswith("|task-1")
    assert r2.content.endswith("|task-2")


@pytest.mark.asyncio
async def test_cli_doctor_endpoint(client: AsyncClient) -> None:
    """CLI Doctor returns status metadata for gemini, codex, and copilot."""
    resp = await client.get("/api/v1/identities/cli-status")
    assert resp.status_code == 200
    items = resp.json()
    assert [item["service"] for item in items] == ["gemini", "codex", "copilot"]
    for item in items:
        assert isinstance(item["installed"], bool)
        assert item["install_hint"]
        assert len(item["default_login_cmd"]) >= 1
        assert len(item["default_run_cmd"]) >= 1
