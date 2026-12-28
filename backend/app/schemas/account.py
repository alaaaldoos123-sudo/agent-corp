"""Account and AccountPool DTO schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import AccountStatus, AuthType, PoolStrategy, ProviderType


class AccountPoolCreate(BaseModel):
    """Payload to create a logical account pool."""

    name: str = Field(..., min_length=1, max_length=100)
    strategy: PoolStrategy = PoolStrategy.LEAST_BUSY
    fallback_pool_name: str | None = Field(default=None, max_length=100)
    description: str | None = None


class AccountPoolRead(BaseModel):
    """Serialized representation of an AccountPool."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    strategy: PoolStrategy
    fallback_pool_name: str | None = None
    description: str | None = None
    created_at: datetime
    updated_at: datetime


class AccountCreate(BaseModel):
    """Payload to register a provider account (credentials encrypted in Phase 1)."""

    label: str = Field(..., min_length=1, max_length=120)
    provider: ProviderType
    auth_type: AuthType
    pool_names: list[str] = Field(default_factory=lambda: ["default"])
    base_url: str | None = Field(default=None, max_length=500)
    max_concurrency: int = Field(default=1, ge=1)


class AccountRead(BaseModel):
    """Safe representation of an Account (never exposes raw credentials)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    label: str
    provider: ProviderType
    auth_type: AuthType
    base_url: str | None = None
    status: AccountStatus
    cooldown_until: datetime | None = None
    max_concurrency: int
    last_used_at: datetime | None = None
    pool_names: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
