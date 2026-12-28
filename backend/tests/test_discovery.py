"""Tests for model discovery, WSL Windows-host fallback, default_model, and direct account."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_discover_models_openai_compatible_and_windows_host_fallback(
    app_instance: FastAPI,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When localhost fails inside WSL, discover-models retries the Windows host gateway IP."""
    monkeypatch.setattr(
        "app.api.routes.accounts.detect_windows_host_ip",
        lambda: "172.30.192.1",
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "127.0.0.1":
            raise httpx.ConnectError("Connection refused", request=req)
        if req.url.host == "172.30.192.1" and req.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={"data": [{"id": "llama-3.3-70b"}, {"id": "gpt-4o-mini"}]},
            )
        return httpx.Response(404)

    app_instance.state.discovery_transport = httpx.MockTransport(handler)
    try:
        resp = await client.post(
            "/api/v1/accounts/discover-models",
            json={
                "provider": "openai_compatible",
                "base_url": "http://127.0.0.1:20128/v1",
                "probe_windows_host": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["used_windows_host_fallback"] is True
        assert body["resolved_base_url"] == "http://172.30.192.1:20128/v1"
        assert body["models"] == ["gpt-4o-mini", "llama-3.3-70b"]
    finally:
        delattr(app_instance.state, "discovery_transport")


@pytest.mark.asyncio
async def test_discover_models_gemini_header_and_parsing(
    app_instance: FastAPI,
    client: AsyncClient,
) -> None:
    """Gemini model discovery sends x-goog-api-key header and strips `models/` prefix."""

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("x-goog-api-key") == "AIzaTest"
        return httpx.Response(
            200,
            json={"models": [{"name": "models/gemini-2.0-flash"}, {"name": "models/gemini-pro"}]},
        )

    app_instance.state.discovery_transport = httpx.MockTransport(handler)
    try:
        resp = await client.post(
            "/api/v1/accounts/discover-models",
            json={
                "provider": "gemini",
                "api_key": "AIzaTest",
                "probe_windows_host": False,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["models"] == ["gemini-2.0-flash", "gemini-pro"]
    finally:
        delattr(app_instance.state, "discovery_transport")


@pytest.mark.asyncio
async def test_default_model_persists_and_direct_account_completion(
    client: AsyncClient,
) -> None:
    """default_model persists safely inside vault & direct account_id gateway routing works."""
    create_resp = await client.post(
        "/api/v1/accounts",
        json={
            "label": "direct-mock",
            "provider": "mock",
            "auth_type": "local_gateway",
            "default_model": "custom-model-v2",
            "pool_names": ["default"],
            "credentials": {"mock_mode": "ok"},
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["default_model"] == "custom-model-v2"

    # Patch only default_model without wiping mock_mode credentials.
    patch_resp = await client.patch(
        f"/api/v1/accounts/{created['id']}",
        json={"default_model": "custom-model-v3"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["default_model"] == "custom-model-v3"

    gw_resp = await client.post(
        "/api/v1/gateway/complete",
        json={
            "pool_name": "default",
            "account_id": created["id"],
            "messages": [{"role": "user", "content": "Direct ping"}],
        },
    )
    assert gw_resp.status_code == 200
    gw = gw_resp.json()
    assert gw["used_account_id"] == created["id"]
    assert gw["used_pool_name"] == "direct-account"
    assert "Direct ping" in gw["content"]
