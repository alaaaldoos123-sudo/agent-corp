"""Pydantic v2 DTOs for Account Usage & Load-Balancing Analytics."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

AnalyticsWindow = Literal["24h", "7d", "all"]


class AnalyticsSummary(BaseModel):
    """Top-level KPI summary across the selected time window."""

    total_requests: int = 0
    success_count: int = 0
    failure_count: int = 0
    failover_count: int = 0
    success_rate_pct: float = 0.0
    avg_latency_ms: float = 0.0
    total_prompt_chars: int = 0
    total_response_chars: int = 0
    active_accounts: int = 0
    cooldown_accounts: int = 0
    expired_accounts: int = 0


class AccountAnalyticsItem(BaseModel):
    """Per-account request volume, success rate, load share, and latency stats."""

    account_id: str | None = None
    account_label: str
    provider: str
    status: str = "unknown"
    total_requests: int = 0
    success_count: int = 0
    failure_count: int = 0
    load_share_pct: float = 0.0
    avg_latency_ms: float = 0.0
    last_used_at: datetime | None = None


class PoolAccountShare(BaseModel):
    """Share of a single pool's requests handled by one account."""

    account_label: str
    requests: int
    share_pct: float


class PoolAnalyticsItem(BaseModel):
    """Per-pool failover and internal load-balancing breakdown."""

    pool_name: str
    total_requests: int = 0
    success_count: int = 0
    failover_count: int = 0
    avg_latency_ms: float = 0.0
    accounts_breakdown: list[PoolAccountShare] = Field(default_factory=list)


class AgentAnalyticsItem(BaseModel):
    """Per-agent routing activity and latency stats."""

    agent_id: str
    total_requests: int = 0
    success_count: int = 0
    failure_count: int = 0
    avg_latency_ms: float = 0.0


class UsageEventRead(BaseModel):
    """Serialized recent routing telemetry event."""

    id: str
    account_id: str | None = None
    account_label: str
    provider: str
    pool_name: str | None = None
    agent_id: str | None = None
    source: str
    model_used: str | None = None
    outcome: str
    latency_ms: float
    prompt_chars: int
    response_chars: int
    error_excerpt: str | None = None
    created_at: datetime


class AnalyticsOverviewResponse(BaseModel):
    """Aggregated analytics payload returned by GET /api/v1/analytics/overview."""

    window: AnalyticsWindow
    summary: AnalyticsSummary
    by_account: list[AccountAnalyticsItem] = Field(default_factory=list)
    by_pool: list[PoolAnalyticsItem] = Field(default_factory=list)
    by_agent: list[AgentAnalyticsItem] = Field(default_factory=list)
    recent_events: list[UsageEventRead] = Field(default_factory=list)
