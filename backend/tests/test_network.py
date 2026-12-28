"""Tests for NetworkManager, WSL proxy stripping, Windows host suggestions, and API routes."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient

from app.core.network import (
    NetworkConfig,
    NetworkManager,
    apply_network_env,
    build_suggested_windows_proxy,
    detect_env_proxy,
    get_httpx_client_kwargs,
)
from app.providers.presets import build_isolated_env


def test_direct_mode_strips_localhost_proxy_and_custom_injects(tmp_path: Path) -> None:
    """Direct mode removes 127.0.0.1:10808; custom mode injects proxy; httpx flags match."""
    dirty_env = {
        "PATH": "/usr/bin:/bin",
        "http_proxy": "http://127.0.0.1:10808",
        "https_proxy": "http://127.0.0.1:10808",
        "HTTP_PROXY": "http://127.0.0.1:10808",
        "HTTPS_PROXY": "http://127.0.0.1:10808",
        "ALL_PROXY": "socks5://127.0.0.1:10808",
        "no_proxy": "localhost",
    }

    proxy_url, is_local = detect_env_proxy(dirty_env)
    assert proxy_url == "http://127.0.0.1:10808"
    assert is_local is True
    assert build_suggested_windows_proxy(proxy_url, "172.30.192.1") == "http://172.30.192.1:10808"

    # build_isolated_env defaults to direct mode and strips dead proxies.
    isolated = build_isolated_env(tmp_path / "prof", base_env=dirty_env)
    for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        assert key not in isolated

    assert get_httpx_client_kwargs(NetworkConfig(mode="direct")) == {"trust_env": False}

    custom_cfg = NetworkConfig(mode="custom", custom_proxy_url="http://172.30.192.1:10808")
    custom_env = apply_network_env(dict(dirty_env), custom_cfg)
    assert custom_env["HTTPS_PROXY"] == "http://172.30.192.1:10808"
    assert custom_env["http_proxy"] == "http://172.30.192.1:10808"
    assert get_httpx_client_kwargs(custom_cfg) == {
        "trust_env": False,
        "proxy": "http://172.30.192.1:10808",
    }

    assert get_httpx_client_kwargs(NetworkConfig(mode="system_env")) == {"trust_env": True}


def test_network_manager_persists_settings_to_json(tmp_path: Path) -> None:
    """Updated NetworkConfig persists across restarts and validates custom proxy URLs."""
    settings_file = tmp_path / "network_settings.json"
    mgr = NetworkManager(settings_file)
    assert mgr.get_config().mode == "direct"

    with pytest.raises(ValueError):
        mgr.update(mode="custom", custom_proxy_url=None)

    mgr.update(mode="custom", custom_proxy_url="http://172.30.192.1:10808")
    reloaded = NetworkManager(settings_file)
    assert reloaded.get_config().mode == "custom"
    assert reloaded.get_config().custom_proxy_url == "http://172.30.192.1:10808"


@pytest.mark.asyncio
async def test_network_api_endpoints(client: AsyncClient) -> None:
    """GET /status and PATCH /settings return diagnostics and persist immediately."""
    status_resp = await client.get("/api/v1/network/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["config"]["mode"] == "direct"

    bad_resp = await client.patch(
        "/api/v1/network/settings",
        json={"mode": "custom", "custom_proxy_url": ""},
    )
    assert bad_resp.status_code == 400

    patch_resp = await client.patch(
        "/api/v1/network/settings",
        json={"mode": "custom", "custom_proxy_url": "http://172.30.192.1:10808"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["config"]["mode"] == "custom"
    assert patch_resp.json()["config"]["custom_proxy_url"] == "http://172.30.192.1:10808"
