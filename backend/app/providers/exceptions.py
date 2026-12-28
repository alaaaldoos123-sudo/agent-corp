"""Typed exception hierarchy for provider adapters and smart pool routing."""

from __future__ import annotations

from typing import Any


class ProviderError(Exception):
    """Base error raised by any provider adapter or routing failure."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable


class ProviderRateLimitError(ProviderError):
    """Raised when a provider responds with HTTP 429 / quota exhaustion."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        retry_after: float | None = None,
        status_code: int | None = 429,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            status_code=status_code,
            retryable=True,
        )
        self.retry_after = retry_after


class ProviderAuthError(ProviderError):
    """Raised when credentials are invalid, missing, expired, or unauthorized."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        status_code: int | None = 401,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            status_code=status_code,
            retryable=False,
        )


class ProviderTransientError(ProviderError):
    """Raised on transient upstream 5xx errors, timeouts, or network failures."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        status_code: int | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            status_code=status_code,
            retryable=True,
        )


class PoolNotFoundError(ProviderError):
    """Raised when the requested AccountPool does not exist."""

    def __init__(self, pool_name: str) -> None:
        super().__init__(
            f"Account pool '{pool_name}' was not found.",
            provider="router",
            status_code=404,
            retryable=False,
        )
        self.pool_name = pool_name


class PoolExhaustedError(ProviderError):
    """Raised when no eligible account in the pool chain can serve a request."""

    def __init__(
        self,
        message: str,
        *,
        pool_name: str,
        failover_trace: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(
            message,
            provider="router",
            status_code=503,
            retryable=True,
        )
        self.pool_name = pool_name
        self.failover_trace = failover_trace or []
