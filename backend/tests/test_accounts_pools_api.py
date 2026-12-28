"""End-to-end API tests for Accounts, Pools, default seeding, and Gateway completion."""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_default_pool_seeded_on_startup(client: AsyncClient) -> None:
    """Startup lifespan should seed default, antigravity-pool, codex-pool, and copilot-pool."""
    pools_resp = await client.get("/api/v1/pools")
    assert pools_resp.status_code == 200
    pools = pools_resp.json()
    assert {pool["name"] for pool in pools} == {
        "default",
        "antigravity-pool",
        "codex-pool",
        "copilot-pool",
    }
    assert all(pool["strategy"] == "least_busy" for pool in pools)


@pytest.mark.asyncio
async def test_accounts_and_pools_crud_and_gateway(client: AsyncClient) -> None:
    """Verify full CRUD lifecycle, M2M memberships, test, reset, and gateway route."""
    # Prevent self-fallback on create.
    bad_pool = await client.post(
        "/api/v1/pools",
        json={"name": "loop", "fallback_pool_name": "loop"},
    )
    assert bad_pool.status_code == 400

    # Create architects pool with fallback to default.
    arch_resp = await client.post(
        "/api/v1/pools",
        json={
            "name": "architects",
            "strategy": "failover",
            "fallback_pool_name": "default",
            "description": "Planning and DB architecture pool.",
        },
    )
    assert arch_resp.status_code == 201
    arch_pool = arch_resp.json()
    arch_id = arch_pool["id"]

    # Duplicate pool name returns 409.
    dup_resp = await client.post("/api/v1/pools", json={"name": "architects"})
    assert dup_resp.status_code == 409

    # Create two mock accounts belonging to both pools.
    acc1_resp = await client.post(
        "/api/v1/accounts",
        json={
            "label": "mock-primary",
            "provider": "mock",
            "auth_type": "local_gateway",
            "pool_names": ["default", "architects"],
            "max_concurrency": 2,
            "credentials": {"mock_mode": "ok"},
        },
    )
    assert acc1_resp.status_code == 201
    acc1 = acc1_resp.json()
    assert set(acc1["pool_names"]) == {"default", "architects"}

    acc2_resp = await client.post(
        "/api/v1/accounts",
        json={
            "label": "mock-backup",
            "provider": "mock",
            "auth_type": "local_gateway",
            "pool_names": ["architects"],
            "credentials": {"mock_mode": "ok"},
        },
    )
    assert acc2_resp.status_code == 201
    acc2 = acc2_resp.json()

    # Reorder pool members via PATCH.
    patch_pool = await client.patch(
        f"/api/v1/pools/{arch_id}",
        json={
            "members": [
                {"account_id": acc2["id"], "priority": 10},
                {"account_id": acc1["id"], "priority": 20},
            ]
        },
    )
    assert patch_pool.status_code == 200
    assert [m["label"] for m in patch_pool.json()["members"]] == ["mock-backup", "mock-primary"]
    assert patch_pool.json()["active_count"] == 2

    # Run gateway completion — failover strategy picks lowest priority (mock-backup).
    gw_resp = await client.post(
        "/api/v1/gateway/complete",
        json={
            "pool_name": "architects",
            "messages": [{"role": "user", "content": "Ping orchestrator"}],
        },
    )
    assert gw_resp.status_code == 200
    gw = gw_resp.json()
    assert gw["used_account_label"] == "mock-backup"
    assert gw["used_pool_name"] == "architects"
    assert "Ping orchestrator" in gw["content"]

    # Health endpoint reflects live counts (4 seeded default pools + architects).
    health = (await client.get("/api/v1/health")).json()
    assert health["accounts_count"] == 2
    assert health["pools_count"] == 5

    # Test account health check endpoint.
    test_resp = await client.post(f"/api/v1/accounts/{acc1['id']}/test")
    assert test_resp.status_code == 200
    assert test_resp.json()["ok"] is True

    # Manually expire and reset status.
    await client.patch(f"/api/v1/accounts/{acc1['id']}", json={"status": "expired"})
    reset_resp = await client.post(f"/api/v1/accounts/{acc1['id']}/reset-status")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["status"] == "active"

    # Update account label and remove from architects pool.
    upd_acc = await client.patch(
        f"/api/v1/accounts/{acc1['id']}",
        json={"label": "mock-primary-renamed", "pool_names": ["default"]},
    )
    assert upd_acc.status_code == 200
    assert upd_acc.json()["label"] == "mock-primary-renamed"
    assert upd_acc.json()["pool_names"] == ["default"]

    # Delete accounts and custom pool.
    assert (await client.delete(f"/api/v1/accounts/{acc1['id']}")).status_code == 204
    assert (await client.delete(f"/api/v1/accounts/{acc2['id']}")).status_code == 204
    assert (await client.delete(f"/api/v1/pools/{arch_id}")).status_code == 204
    assert (await client.get(f"/api/v1/accounts/{acc1['id']}")).status_code == 404
