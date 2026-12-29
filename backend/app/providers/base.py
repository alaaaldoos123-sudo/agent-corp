"""Abstract provider and account-pool routing contracts."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.db.models import PoolStrategy

__all__ = [
    "PoolStrategy",
    "ProviderMessage",
    "TokenUsage",
    "ProviderRequest",
    "ProviderResponse",
    "HealthCheckResult",
    "FailoverTraceEvent",
    "RoutedResponse",
    "BaseProvider",
    "BasePoolRouter",
]


class ProviderMessage(BaseModel):
    """Normalized chat message passed to any provider adapter."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    name: str | None = None


class TokenUsage(BaseModel):
    """Normalized token accounting reported by a provider invocation."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ProviderRequest(BaseModel):
    """Provider-agnostic inference request contract."""

    messages: list[ProviderMessage]
    model: str | None = None
    effort: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1)
    tools: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProviderResponse(BaseModel):
    """Provider-agnostic inference response contract."""

    content: str
    model: str
    provider: str
    account_id: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class HealthCheckResult(BaseModel):
    """Result returned by a live provider connectivity/auth health check."""

    ok: bool
    latency_ms: float
    detail: str


class FailoverTraceEvent(BaseModel):
    """Structured routing/failover event emitted during pool request execution."""

    pool_name: str
    account_id: str | None = None
    account_label: str | None = None
    provider: str | None = None
    event: str
    detail: str
    retry_after: float | None = None


class RoutedResponse(BaseModel):
    """Completion payload paired with smart pool routing and failover metadata."""

    response: ProviderResponse
    used_account_id: str
    used_account_label: str
    used_pool_name: str
    latency_ms: float
    attempts: int
    failover_trace: list[FailoverTraceEvent] = Field(default_factory=list)


class BaseProvider(ABC):
    """Abstract adapter interface implemented per AI provider."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return canonical provider identifier (e.g., `gemini`, `openai_compatible`)."""

    @abstractmethod
    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        """Execute a normalized completion request against this provider."""

    @abstractmethod
    async def health_check(self) -> bool:
        """Verify provider reachability and credential validity."""

    async def detailed_health_check(self) -> HealthCheckResult:
        """Run a timed health check returning structured diagnostic detail."""
        start = time.perf_counter()
        try:
            ok = await self.health_check()
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(
                ok=ok,
                latency_ms=elapsed_ms,
                detail="Provider reachable and healthy." if ok else "Health check returned false.",
            )
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            return HealthCheckResult(ok=False, latency_ms=elapsed_ms, detail=str(exc))


class BasePoolRouter(ABC):
    """Abstract pool scheduler decoupling agent personas from concrete accounts."""

    @abstractmethod
    async def acquire_account(
        self,
        pool_name: str,
        strategy: PoolStrategy | None = None,
    ) -> str:
        """Lease an eligible account ID from the requested pool (or fallback pool)."""

    @abstractmethod
    async def release_account(self, account_id: str) -> None:
        """Release a previously acquired concurrency slot for an account."""

    @abstractmethod
    async def mark_cooldown(self, account_id: str, seconds: int) -> None:
        """Temporarily place an account into cooldown after rate-limit or quota errors."""
