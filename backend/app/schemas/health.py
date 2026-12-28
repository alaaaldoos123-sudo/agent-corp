"""Health check response schema."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Service readiness payload including database and registry counts."""

    status: Literal["ok", "degraded"]
    app_name: str
    version: str
    database: Literal["connected", "unavailable"]
    agents_count: int
    skills_count: int
    accounts_count: int = 0
    pools_count: int = 0
    timestamp: datetime
