"""Account, AccountPool, and Gateway DTO schemas (never expose raw credentials)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import AccountStatus, AuthType, PoolStrategy, ProviderType
from app.providers.base import FailoverTraceEvent, ProviderMessage, TokenUsage


class PoolMemberInput(BaseModel):
    """Account membership assignment with routing priority (lower runs first)."""

    account_id: str = Field(..., min_length=1)
    priority: int = Field(default=100, ge=0)


class PoolMemberRead(BaseModel):
    """Safe account summary nested inside an AccountPoolRead response."""

    account_id: str
    label: str
    provider: ProviderType
    auth_type: AuthType
    status: AccountStatus
    priority: int
    in_flight: int = 0


class AccountPoolCreate(BaseModel):
    """Payload to create a logical account pool."""

    name: str = Field(..., min_length=1, max_length=100)
    strategy: PoolStrategy = PoolStrategy.LEAST_BUSY
    fallback_pool_name: str | None = Field(default=None, max_length=100)
    description: str | None = None
    members: list[PoolMemberInput] = Field(default_factory=list)


class AccountPoolUpdate(BaseModel):
    """Payload to update pool routing policy, fallback, or ordered memberships."""

    strategy: PoolStrategy | None = None
    fallback_pool_name: str | None = Field(default=None, max_length=100)
    description: str | None = None
    members: list[PoolMemberInput] | None = None


class AccountPoolRead(BaseModel):
    """Serialized representation of an AccountPool with ordered member health counts."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    strategy: PoolStrategy
    fallback_pool_name: str | None = None
    description: str | None = None
    members: list[PoolMemberRead] = Field(default_factory=list)
    active_count: int = 0
    cooldown_count: int = 0
    expired_count: int = 0
    disabled_count: int = 0
    created_at: datetime
    updated_at: datetime


class AccountCreate(BaseModel):
    """Payload to register a provider account with optional encrypted credentials."""

    label: str = Field(..., min_length=1, max_length=120)
    provider: ProviderType
    auth_type: AuthType
    pool_names: list[str] = Field(default_factory=lambda: ["default"])
    base_url: str | None = Field(default=None, max_length=500)
    default_model: str | None = Field(default=None, max_length=200)
    max_concurrency: int = Field(default=1, ge=1)
    credentials: dict[str, Any] | None = None


class AccountUpdate(BaseModel):
    """Payload to partially update an Account or rotate its encrypted credentials."""

    label: str | None = Field(default=None, min_length=1, max_length=120)
    base_url: str | None = Field(default=None, max_length=500)
    default_model: str | None = Field(default=None, max_length=200)
    max_concurrency: int | None = Field(default=None, ge=1)
    status: AccountStatus | None = None
    credentials: dict[str, Any] | None = None
    pool_names: list[str] | None = None


class AccountRead(BaseModel):
    """Safe representation of an Account (never exposes plaintext or ciphertext secrets)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    identity_id: str | None = None
    label: str
    provider: ProviderType
    auth_type: AuthType
    base_url: str | None = None
    default_model: str | None = None
    status: AccountStatus
    cooldown_until: datetime | None = None
    last_error: str | None = None
    max_concurrency: int
    in_flight: int = 0
    last_used_at: datetime | None = None
    has_credentials: bool = False
    credential_hint: str | None = None
    pool_names: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AccountTestResponse(BaseModel):
    """Diagnostic result returned by POST /api/v1/accounts/{account_id}/test."""

    ok: bool
    latency_ms: float
    detail: str


class DiscoverModelsRequest(BaseModel):
    """Probe a local gateway or cloud provider and return available model IDs."""

    provider: ProviderType = ProviderType.OPENAI_COMPATIBLE
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = None
    probe_windows_host: bool = True


class DiscoverModelsResponse(BaseModel):
    """Result returned by POST /api/v1/accounts/discover-models."""

    ok: bool
    resolved_base_url: str
    models: list[str] = Field(default_factory=list)
    latency_ms: float = 0.0
    used_windows_host_fallback: bool = False
    error: str | None = None


class GatewayCompleteRequest(BaseModel):
    """Request body for POST /api/v1/gateway/complete."""

    pool_name: str = Field(default="default", min_length=1, max_length=100)
    account_id: str | None = None
    messages: list[ProviderMessage] = Field(..., min_length=1)
    model_override: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1)


class GatewayCompleteResponse(BaseModel):
    """Completion response paired with routing and automatic failover telemetry."""

    content: str
    model: str
    provider: str
    usage: TokenUsage
    used_account_id: str
    used_account_label: str
    used_pool_name: str
    latency_ms: float
    attempts: int
    failover_trace: list[FailoverTraceEvent] = Field(default_factory=list)
