"""Tests for safe subprocess execution, env isolation, timeout, and error classification."""

from __future__ import annotations

import sys

import pytest

from app.providers.base import ProviderMessage, ProviderRequest
from app.providers.cli_bridge import CLIBridgeProvider
from app.providers.exceptions import (
    ProviderAuthError,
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
async def test_cli_bridge_missing_binary_reports_auth_error() -> None:
    """Missing executables fail cleanly without invoking a shell."""
    provider = CLIBridgeProvider(
        credentials={"cli_command": ["definitely-nonexistent-agentcorp-cli-bin"]}
    )
    health = await provider.detailed_health_check()
    assert health.ok is False

    with pytest.raises(ProviderAuthError):
        await provider.generate(_req())
