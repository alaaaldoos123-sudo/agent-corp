"""Pydantic v2 DTOs for AccountIdentity, CLI Doctor, and interactive login sessions."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.db.models import AccountStatus
from app.providers.auth_flows import LoginSessionStatus
from app.providers.presets import ServiceName


class CLIStatusRead(BaseModel):
    """Availability and default command metadata reported by the CLI Doctor."""

    service: ServiceName
    display_name: str
    installed: bool
    detected_binary: str | None = None
    binary_path: str | None = None
    default_login_cmd: list[str]
    default_run_cmd: list[str]
    default_prompt_mode: Literal["arg", "stdin"]
    default_pool: str
    install_hint: str


class IdentityServiceSlot(BaseModel):
    """Connection status of one AI service slot belonging to an AccountIdentity."""

    service: ServiceName
    display_name: str
    connected: bool
    account_id: str | None = None
    account_status: AccountStatus | None = None
    pool_names: list[str] = Field(default_factory=list)
    default_pool: str


class AccountIdentityCreate(BaseModel):
    """Payload to create a new isolated human/email identity."""

    label: str = Field(..., min_length=1, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    notes: str | None = None


class AccountIdentityRead(BaseModel):
    """Serialized representation of an AccountIdentity and its 3 service slots."""

    id: str
    slug: str
    label: str
    email: str | None = None
    profile_dir: str
    notes: str | None = None
    services: list[IdentityServiceSlot] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ConnectServiceRequest(BaseModel):
    """Optional command overrides when launching an interactive login PTY."""

    login_command: list[str] | None = None
    completion_command: list[str] | None = None
    prompt_mode: Literal["arg", "stdin"] | None = None


class LoginSessionInputRequest(BaseModel):
    """Text or authorization code sent to a live interactive login PTY."""

    text: str = ""
    append_newline: bool = True


class LoginSessionRead(BaseModel):
    """Polled snapshot of an interactive browser/device-code login session."""

    session_id: str
    identity_id: str
    identity_label: str
    service: ServiceName
    status: LoginSessionStatus
    auth_url: str | None = None
    device_code: str | None = None
    output_lines: list[str] = Field(default_factory=list)
    login_command: list[str] = Field(default_factory=list)
    completion_command: list[str] = Field(default_factory=list)
    prompt_mode: Literal["arg", "stdin"]
    created_account_id: str | None = None
    error_message: str | None = None
    friendly_error: str | None = None
    exit_code: int | None = None
    started_at: datetime
    finished_at: datetime | None = None
