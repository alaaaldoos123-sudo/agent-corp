"""Tests for safe subprocess execution, env isolation, timeout, and error classification."""

from __future__ import annotations

import sys

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, AccountPool, AccountPoolMember, AuthType, ProviderType
from app.providers.base import ProviderMessage, ProviderRequest
from app.providers.cli_bridge import CLIBridgeProvider
from app.providers.exceptions import (
    PoolExhaustedError,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTransientError,
)


def _req(prompt: str = "hello cli") -> ProviderRequest:
    return ProviderRequest(messages=[ProviderMessage(role="user", content=prompt)])


@pytest.mark.asyncio
async def test_cli_bridge_exec_with_stdin_and_env_isolation() -> None:
    """CLIBridgeProvider executes argv safely (no shell) and forwards custom env."""
    script = (
        "import os, sys; "
        "data = sys.stdin.read().strip(); "
        "print(f\"{os.environ.get('AGENTCORP_TEST_PROFILE')}:{data}\")"
    )
    provider = CLIBridgeProvider(
        provider="gemini",
        credentials={
            "cli_command": [sys.executable, "-c", script],
            "env": {"AGENTCORP_TEST_PROFILE": "work-acc-1"},
            "health_command": [sys.executable, "--version"],
        },
        timeout=5.0,
    )

    health = await provider.detailed_health_check()
    assert health.ok is True
    assert "Python" in health.detail

    resp = await provider.generate(_req("audit auth"))
    assert resp.content == "work-acc-1:audit auth"
    assert resp.provider == "gemini"


@pytest.mark.asyncio
async def test_cli_bridge_timeout_raises_transient_error() -> None:
    """Hanging CLI subprocesses are killed and reported as ProviderTransientError."""
    provider = CLIBridgeProvider(
        credentials={
            "cli_command": [sys.executable, "-c", "import time; time.sleep(5)"],
            "timeout_seconds": 0.2,
        }
    )
    with pytest.raises(ProviderTransientError):
        await provider.generate(_req())


@pytest.mark.asyncio
async def test_cli_bridge_classifies_rate_limit_and_auth_errors() -> None:
    """stderr patterns map cleanly to rate limit (429) and auth expired (401) errors."""
    rl_provider = CLIBridgeProvider(
        credentials={
            "cli_command": [
                sys.executable,
                "-c",
                "import sys; sys.stderr.write('Error 429: RESOURCE_EXHAUSTED'); sys.exit(1)",
            ]
        }
    )
    with pytest.raises(ProviderRateLimitError):
        await rl_provider.generate(_req())

    auth_provider = CLIBridgeProvider(
        credentials={
            "cli_command": [
                sys.executable,
                "-c",
                "import sys; sys.stderr.write('Token expired; login required'); sys.exit(1)",
            ]
        }
    )
    with pytest.raises(ProviderAuthError):
        await auth_provider.generate(_req())


@pytest.mark.asyncio
async def test_cli_bridge_aborts_immediately_on_hanging_auth_required_stderr() -> None:
    """CLIs like agy/copilot that print auth-required and hang must fail over immediately."""
    agy_hang = CLIBridgeProvider(
        provider="antigravity",
        credentials={
            "cli_command": [
                sys.executable,
                "-u",
                "-c",
                "import sys, time; "
                "sys.stderr.write('Authentication required. Please visit the URL to log in:\\n'); "
                "sys.stderr.flush(); "
                "time.sleep(30)",
            ],
            "prompt_mode": "arg",
            "timeout_seconds": 5.0,
        },
    )
    with pytest.raises(ProviderAuthError):
        await agy_hang.generate(_req())

    copilot_hang = CLIBridgeProvider(
        provider="copilot",
        credentials={
            "cli_command": [
                sys.executable,
                "-u",
                "-c",
                "import sys, time; "
                "sys.stderr.write('Error: No authentication information found.\\n'); "
                "sys.stderr.flush(); "
                "time.sleep(30)",
            ],
            "prompt_mode": "arg",
            "timeout_seconds": 5.0,
        },
    )
    with pytest.raises(ProviderAuthError):
        await copilot_hang.generate(_req())

    codex_exit = CLIBridgeProvider(
        provider="codex",
        credentials={
            "cli_command": [
                sys.executable,
                "-c",
                "import sys; "
                "sys.stderr.write(\"Error: Not logged in. Run `codex login`.\"); "
                "sys.exit(1)",
            ],
            "prompt_mode": "arg",
            "timeout_seconds": 5.0,
        },
    )
    with pytest.raises(ProviderAuthError):
        await codex_exit.generate(_req())


@pytest.mark.asyncio
async def test_cli_bridge_missing_binary_reports_auth_error() -> None:
    """Missing executables fail cleanly without invoking a shell."""
    provider = CLIBridgeProvider(
        credentials={"cli_command": ["definitely-nonexistent-agentcorp-cli-bin"]}
    )
    health = await provider.detailed_health_check()
    assert health.ok is False

    with pytest.raises(ProviderAuthError):
        await provider.generate(_req())


@pytest.mark.asyncio
async def test_cli_bridge_ignores_echoed_auth_strings_in_stderr() -> None:
    """Echoed prompt snippets containing auth-error phrases must NOT trigger false positives."""
    prompt_with_auth_snippets = (
        "Inspect these lines from search_code:\n"
        "Authentication required. Please visit the URL to log in\n"
        "Error: No authentication information found.\n"
        "Error: Not logged in. Run `codex login`.\n"
    )
    echo_script = (
        "import sys; "
        "data = sys.stdin.read(); "
        "sys.stderr.write(data); "
        "sys.stderr.flush(); "
        "print('Valid analysis complete')"
    )
    for prov_name in ("codex", "antigravity", "copilot"):
        provider = CLIBridgeProvider(
            provider=prov_name,
            credentials={
                "cli_command": [sys.executable, "-u", "-c", echo_script],
                "prompt_mode": "stdin",
                "timeout_seconds": 5.0,
            },
        )
        resp = await provider.generate(_req(prompt_with_auth_snippets))
        assert resp.content == "Valid analysis complete"

    # Even on non-zero exit, echoed-only stderr text must NOT be misclassified as ProviderAuthError.
    echo_fail_script = (
        "import sys; "
        "data = sys.stdin.read(); "
        "sys.stderr.write(data); "
        "sys.exit(1)"
    )
    failing_echo = CLIBridgeProvider(
        provider="codex",
        credentials={
            "cli_command": [sys.executable, "-c", echo_fail_script],
            "prompt_mode": "stdin",
            "timeout_seconds": 5.0,
        },
    )
    with pytest.raises(ProviderError) as exc_info:
        await failing_echo.generate(_req(prompt_with_auth_snippets))
    assert not isinstance(exc_info.value, ProviderAuthError)


@pytest.mark.asyncio
async def test_real_codex_auth_failure_persists_last_error_and_surfaces_in_pool_error(
    app_instance: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    """Real codex auth failure marks expired, saves last_error, and surfaces in pool error."""
    pool = AccountPool(name="diag-codex-pool")
    acc = Account(
        label="Google-01 (codex)",
        provider=ProviderType.CODEX,
        auth_type=AuthType.CLI_BRIDGE,
        encrypted_credentials=app_instance.state.encryptor.encrypt_dict(
            {
                "cli_command": [
                    sys.executable,
                    "-c",
                    "import sys; "
                    "sys.stderr.write('Error: Not logged in. Run `codex login`.\\n'); "
                    "sys.exit(1)",
                ],
                "prompt_mode": "arg",
                "timeout_seconds": 5.0,
            }
        ),
    )
    db_session.add_all([pool, acc])
    await db_session.flush()
    db_session.add(AccountPoolMember(account_id=acc.id, pool_id=pool.id, priority=1))
    await db_session.commit()

    with pytest.raises(PoolExhaustedError) as exc_info:
        await app_instance.state.pool_router.complete("diag-codex-pool", _req("Say OK"))

    err_text = str(exc_info.value)
    assert "Google-01 (codex)" in err_text
    assert "Error: Not logged in" in err_text

    acc_resp = await client.get(f"/api/v1/accounts/{acc.id}")
    assert acc_resp.status_code == 200
    body = acc_resp.json()
    assert body["status"] == "expired"
    assert body["last_error"] is not None
    assert "Error: Not logged in" in body["last_error"]

    reset_resp = await client.post(f"/api/v1/accounts/{acc.id}/reset-status")
    assert reset_resp.status_code == 200
    reset_body = reset_resp.json()
    assert reset_body["status"] == "active"
    assert reset_body["last_error"] is None
