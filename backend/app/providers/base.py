"""Abstract provider and account-pool routing contracts (Phase 1 boundary)."""

from __future__ import annotations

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


class BaseProvider(ABC):
    """Abstract adapter interface implemented per AI provider in Phase 1."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return canonical provider identifier (e.g., `gemini`, `copilot`)."""

    @abstractmethod
    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        """Execute a normalized completion request against this provider."""

    @abstractmethod
    async def health_check(self) -> bool:
        """Verify provider reachability and credential validity."""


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
