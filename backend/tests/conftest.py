"""Isolated per-test async SQLite fixtures for backend tests."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest_asyncio.fixture
async def test_settings(tmp_path: Path) -> Settings:
    """Return isolated settings using a per-test WAL SQLite DB and vault key."""
    return Settings(
        app_name="AgentCorp",
        app_env="testing",
        app_version="0.2.5",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        agents_dir=REPO_ROOT / "agents",
        skills_dir=REPO_ROOT / "skills",
        master_key_file=tmp_path / ".agentcorp.key",
        profiles_dir=tmp_path / "profiles",
        network_settings_file=tmp_path / "network_settings.json",
        default_cooldown_seconds=30,
        log_level="WARNING",
    )


@pytest_asyncio.fixture
async def app_instance(test_settings: Settings) -> AsyncGenerator[FastAPI, None]:
    """Yield a FastAPI app with initialized lifespan state and clean shutdown."""
    app = create_app(settings=test_settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture
async def client(app_instance: FastAPI) -> AsyncGenerator[AsyncClient, None]:
    """Yield an async HTTPX client wired directly to the ASGI test app."""
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest_asyncio.fixture
async def db_session(app_instance: FastAPI) -> AsyncGenerator[AsyncSession, None]:
    """Yield a fresh AsyncSession connected to the isolated test database."""
    session_factory = app_instance.state.session_factory
    async with session_factory() as session:
        yield session
