"""FastAPI application factory with CORS, lifespan DB bootstrap, vault, and pool router."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import FernetCredentialEncryptor
from app.db.models import AccountPool, PoolStrategy
from app.db.session import build_engine, build_session_factory, init_db
from app.engine.agent_loader import AgentLoader, sync_agents_to_db
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter

logger = logging.getLogger(__name__)


async def _ensure_default_pool(session: AsyncSession) -> None:
    """Seed the `default` pool on first startup so the app works immediately."""
    count = int(await session.scalar(select(func.count(AccountPool.id))) or 0)
    if count == 0:
        session.add(
            AccountPool(
                name="default",
                strategy=PoolStrategy.LEAST_BUSY,
                description="Default pool seeded automatically on startup.",
            )
        )
        await session.commit()
        logger.info("Seeded default account pool (strategy=least_busy).")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the AgentCorp FastAPI application."""
    runtime_settings = settings or get_settings()
    configure_logging(runtime_settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        engine = build_engine(runtime_settings.database_url)
        session_factory = build_session_factory(engine)
        await init_db(engine)

        master_key = runtime_settings.agentcorp_master_key or runtime_settings.encryption_key
        encryptor = FernetCredentialEncryptor(
            secret_key=master_key,
            key_file=runtime_settings.master_key_file,
        )
        provider_registry = ProviderRegistry(
            timeout=runtime_settings.provider_timeout_seconds,
        )
        pool_router = SmartPoolRouter(
            session_factory=session_factory,
            encryptor=encryptor,
            registry=provider_registry,
            default_cooldown_seconds=runtime_settings.default_cooldown_seconds,
            default_timeout_seconds=runtime_settings.provider_timeout_seconds,
        )

        loader = AgentLoader(
            agents_dir=runtime_settings.agents_dir,
            skills_dir=runtime_settings.skills_dir,
        )
        agents, _skills = loader.reload()

        async with session_factory() as session:
            await _ensure_default_pool(session)
            sync_counts = await sync_agents_to_db(session, agents)
            logger.info("Agent YAML sync complete: %s", sync_counts)

        app.state.settings = runtime_settings
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.agent_loader = loader
        app.state.encryptor = encryptor
        app.state.provider_registry = provider_registry
        app.state.pool_router = pool_router

        try:
            yield
        finally:
            await engine.dispose()
            logger.info("Database engine disposed.")

    app = FastAPI(
        title=f"{runtime_settings.app_name} API",
        version=runtime_settings.app_version,
        description=(
            "Local-first Virtual AI Software Company & Multi-Account Parallel Agent Orchestrator."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=runtime_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router)
    return app


app = create_app()
