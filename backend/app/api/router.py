"""Main API v1 router aggregating all route modules."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import health, registry

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(registry.router)
