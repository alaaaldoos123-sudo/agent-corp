"""Main API v1 router aggregating all route modules."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    accounts,
    analytics,
    gateway,
    health,
    identities,
    missions,
    network,
    pools,
    registry,
    workspaces,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(registry.router)
api_router.include_router(accounts.router)
api_router.include_router(pools.router)
api_router.include_router(gateway.router)
api_router.include_router(identities.router)
api_router.include_router(network.router)
api_router.include_router(workspaces.router)
api_router.include_router(missions.router)
api_router.include_router(analytics.router)
