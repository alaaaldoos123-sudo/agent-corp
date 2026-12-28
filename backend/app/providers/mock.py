"""Deterministic MockProvider for zero-cost demos, concurrency tests, and failover sims."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.providers.base import (
    BaseProvider,
    HealthCheckResult,
    ProviderRequest,
    ProviderResponse,
    TokenUsage,
)
from app.providers.exceptions import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTransientError,
)


class MockProvider(BaseProvider):
    """Deterministic fake provider controlled via `credentials['mock_mode']`.

    Supported modes:
    - `ok`: immediate deterministic response echoing prompt preview.
    - `slow`: sleeps `delay_seconds` (default `0.15`) to test concurrency queuing & parallelism.
    - `rate_limit`: raises `ProviderRateLimitError(retry_after=...)`.
    - `auth_error`: raises `ProviderAuthError`.
    - `transient_error`: raises `ProviderTransientError`.
    """

    def __init__(
        self,
        *,
        account_id: str | None = None,
        label: str = "mock",
        credentials: dict[str, Any] | None = None,
    ) -> None:
        self._account_id = account_id
        self._label = label
        self._credentials = credentials or {}
        self._mode = str(self._credentials.get("mock_mode") or "ok").lower()
        self._delay_seconds = float(self._credentials.get("delay_seconds", 0.15))
        self._retry_after = float(self._credentials.get("retry_after", 30.0))

    @property
    def provider_name(self) -> str:
        return "mock"

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        if self._mode == "slow":
            await asyncio.sleep(self._delay_seconds)
        elif self._mode == "rate_limit":
            raise ProviderRateLimitError(
                f"Simulated 429 rate limit on mock account '{self._label}'.",
                provider=self.provider_name,
                retry_after=self._retry_after,
            )
        elif self._mode == "auth_error":
            raise ProviderAuthError(
                f"Simulated 401 auth failure on mock account '{self._label}'.",
                provider=self.provider_name,
            )
        elif self._mode == "transient_error":
            raise ProviderTransientError(
                f"Simulated 503 transient failure on mock account '{self._label}'.",
                provider=self.provider_name,
                status_code=503,
            )

        last_user = next(
            (msg.content for msg in reversed(request.messages) if msg.role == "user"),
            request.messages[-1].content if request.messages else "",
        )
        preview = last_user.strip()[:120]
        content = f"[mock:{self._label}] Processed ({self._mode}): {preview}"
        prompt_tokens = max(1, len(preview) // 4)
        completion_tokens = max(1, len(content) // 4)

        return ProviderResponse(
            content=content,
            model=request.model or "mock-v1",
            provider=self.provider_name,
            account_id=self._account_id,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            raw_metadata={"mock_mode": self._mode, "account_label": self._label},
        )

    async def detailed_health_check(self) -> HealthCheckResult:
        start = time.perf_counter()
        await asyncio.sleep(0)
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        if self._mode == "auth_error":
            return HealthCheckResult(
                ok=False,
                latency_ms=elapsed,
                detail=f"Simulated auth error on '{self._label}'.",
            )
        if self._mode == "rate_limit":
            return HealthCheckResult(
                ok=True,
                latency_ms=elapsed,
                detail="Reachable (configured to simulate 429 on generate).",
            )
        return HealthCheckResult(
            ok=True,
            latency_ms=elapsed,
            detail=f"Mock adapter ready (mode={self._mode}).",
        )

    async def health_check(self) -> bool:
        result = await self.detailed_health_check()
        return result.ok
