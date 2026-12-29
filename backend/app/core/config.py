"""Application configuration powered by pydantic-settings."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


def _resolve_registry_path(raw: Path, default_subdir: str) -> Path:
    """Resolve relative registry paths against CWD if present, else repo root."""
    if raw.is_absolute():
        return raw
    cwd_candidate = (Path.cwd() / raw).resolve()
    if cwd_candidate.exists():
        return cwd_candidate
    repo_candidate = (REPO_ROOT / raw).resolve()
    if repo_candidate.exists():
        return repo_candidate
    return (REPO_ROOT / default_subdir).resolve()


class Settings(BaseSettings):
    """Typed runtime settings loaded from environment variables or root `.env`."""

    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AgentCorp"
    app_env: str = "development"
    app_version: str = "0.3.0"
    host: str = "127.0.0.1"
    port: int = 8000

    database_url: str = (
        f"sqlite+aiosqlite:///{(REPO_ROOT / 'data' / 'agentcorp.db').as_posix()}"
    )
    agents_dir: Path = REPO_ROOT / "agents"
    skills_dir: Path = REPO_ROOT / "skills"

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        validation_alias=AliasChoices("AGENTCORP_CORS_ORIGINS", "CORS_ORIGINS", "cors_origins"),
    )
    api_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("AGENTCORP_API_TOKEN", "API_TOKEN", "api_token"),
    )
    log_level: str = "INFO"

    # Local encrypted credential vault configuration (Phase 1)
    agentcorp_master_key: str | None = None
    encryption_key: str | None = None  # Legacy fallback if AGENTCORP_MASTER_KEY is unset
    master_key_file: Path = REPO_ROOT / "data" / ".agentcorp.key"
    profiles_dir: Path = REPO_ROOT / "data" / "profiles"
    network_settings_file: Path = REPO_ROOT / "data" / "network_settings.json"

    # Smart Pool Router runtime defaults
    default_cooldown_seconds: int = 60
    provider_timeout_seconds: float = 60.0

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in stripped.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return ["http://localhost:5173", "http://127.0.0.1:5173"]

    @field_validator("agents_dir", mode="after")
    @classmethod
    def resolve_agents_dir(cls, value: Path) -> Path:
        return _resolve_registry_path(value, "agents")

    @field_validator("skills_dir", mode="after")
    @classmethod
    def resolve_skills_dir(cls, value: Path) -> Path:
        return _resolve_registry_path(value, "skills")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton settings instance."""
    return Settings()
