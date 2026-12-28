"""FastAPI application factory with CORS, lifespan DB bootstrap, and YAML registry sync."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import build_engine, build_session_factory, init_db
from app.engine.agent_loader import AgentLoader, sync_agents_to_db

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the AgentCorp FastAPI application."""
    runtime_settings = settings or get_settings()
    configure_logging(runtime_settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        engine = build_engine(runtime_settings.database_url)
        session_factory = build_session_factory(engine)
        await init_db(engine)

        loader = AgentLoader(
            agents_dir=runtime_settings.agents_dir,
            skills_dir=runtime_settings.skills_dir,
        )
        agents, _skills = loader.reload()

        async with session_factory() as session:
            sync_counts = await sync_agents_to_db(session, agents)
            logger.info("Agent YAML sync complete: %s", sync_counts)

        app.state.settings = runtime_settings
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.agent_loader = loader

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
