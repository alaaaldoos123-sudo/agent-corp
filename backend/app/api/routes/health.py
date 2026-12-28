"""Health check endpoint verifying database readiness and loaded registry counts."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import get_db_session
from app.engine.agent_loader import AgentLoader
from app.schemas.health import HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def get_health(
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> HealthResponse:
    """Return service health status, DB connectivity, and loaded agents/skills counts."""
    settings: Settings = request.app.state.settings
    loader: AgentLoader = request.app.state.agent_loader

    db_status = "connected"
    overall_status = "ok"
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Database readiness check failed.")
        db_status = "unavailable"
        overall_status = "degraded"

    return HealthResponse(
        status=overall_status,  # type: ignore[arg-type]
        app_name=settings.app_name,
        version=settings.app_version,
        database=db_status,  # type: ignore[arg-type]
        agents_count=len(loader.agents),
        skills_count=len(loader.skills),
        timestamp=datetime.now(UTC),
    )
