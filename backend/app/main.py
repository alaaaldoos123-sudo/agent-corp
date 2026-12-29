"""FastAPI application factory with CORS, lifespan DB bootstrap, vault, router, and login mgr."""

from __future__ import annotations

import hmac
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.router import api_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.network import NetworkManager
from app.core.security import FernetCredentialEncryptor
from app.db.models import AccountPool, AgentBinding, PoolStrategy
from app.db.session import build_engine, build_session_factory, init_db
from app.engine.agent_loader import AgentLoader, sync_agents_to_db
from app.engine.events import MissionEventBus
from app.engine.mission_manager import MissionManager
from app.providers.auth_flows import LoginSessionManager
from app.providers.presets import DEFAULT_POOLS
from app.providers.registry import ProviderRegistry
from app.providers.router import SmartPoolRouter

logger = logging.getLogger(__name__)


async def _ensure_default_pools(session: AsyncSession) -> None:
    """Idempotently seed core pools (`default`, `gemini-pool`, `codex-pool`, `copilot-pool`)."""
    existing = set((await session.execute(select(AccountPool.name))).scalars().all())
    created: list[str] = []
    for pool_name, description in DEFAULT_POOLS:
        if pool_name not in existing:
            session.add(
                AccountPool(
                    name=pool_name,
                    strategy=PoolStrategy.LEAST_BUSY,
                    description=description,
                )
            )
            created.append(pool_name)
    if created:
        await session.commit()
        logger.info("Seeded default account pool(s): %s", ", ".join(created))


async def _ensure_default_bindings(session: AsyncSession, agent_loader: AgentLoader) -> None:
    """Idempotently seed AgentBinding rows without overwriting user-saved bindings."""
    existing_ids = set((await session.execute(select(AgentBinding.agent_id))).scalars().all())
    created = 0
    for agent in agent_loader.agents:
        if agent.slug not in existing_ids:
            session.add(
                AgentBinding(
                    agent_id=agent.slug,
                    target_pool_name="default",
                    model_override=agent.model_override,
                    enabled_skills_json=list(agent.skills),
                    max_steps=6,
                )
            )
            created += 1
    if created:
        await session.commit()
        logger.info("Seeded %d default agent binding(s).", created)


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
        network_manager = NetworkManager(runtime_settings.network_settings_file)
        encryptor = FernetCredentialEncryptor(
            secret_key=master_key,
            key_file=runtime_settings.master_key_file,
        )
        provider_registry = ProviderRegistry(
            timeout=runtime_settings.provider_timeout_seconds,
            network_manager=network_manager,
        )
        pool_router = SmartPoolRouter(
            session_factory=session_factory,
            encryptor=encryptor,
            registry=provider_registry,
            default_cooldown_seconds=runtime_settings.default_cooldown_seconds,
            default_timeout_seconds=runtime_settings.provider_timeout_seconds,
        )
        login_manager = LoginSessionManager(
            session_factory=session_factory,
            encryptor=encryptor,
            pool_router=pool_router,
            network_manager=network_manager,
        )

        loader = AgentLoader(
            agents_dir=runtime_settings.agents_dir,
            skills_dir=runtime_settings.skills_dir,
        )
        agents, _skills = loader.reload()
        event_bus = MissionEventBus()
        mission_manager = MissionManager(
            session_factory=session_factory,
            pool_router=pool_router,
            agent_loader=loader,
            event_bus=event_bus,
        )

        async with session_factory() as session:
            await _ensure_default_pools(session)
            await _ensure_default_bindings(session, loader)
            sync_counts = await sync_agents_to_db(session, agents)
            logger.info("Agent YAML sync complete: %s", sync_counts)

        app.state.settings = runtime_settings
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.agent_loader = loader
        app.state.network_manager = network_manager
        app.state.encryptor = encryptor
        app.state.provider_registry = provider_registry
        app.state.pool_router = pool_router
        app.state.login_manager = login_manager
        app.state.event_bus = event_bus
        app.state.mission_manager = mission_manager

        try:
            yield
        finally:
            await mission_manager.close_all()
            event_bus.close_all()
            await login_manager.close_all()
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

    expected_token = (runtime_settings.api_token or "").strip()

    @app.middleware("http")
    async def optional_api_token_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if (
            not expected_token
            or request.method == "OPTIONS"
            or not request.url.path.startswith("/api/v1/")
            or request.url.path == "/api/v1/health"
        ):
            return await call_next(request)

        provided = request.headers.get("X-AgentCorp-Token")
        if not provided:
            auth_header = request.headers.get("Authorization", "")
            if auth_header.lower().startswith("bearer "):
                provided = auth_header[7:].strip()
        if not provided:
            provided = request.query_params.get("token")

        if not provided or not hmac.compare_digest(provided, expected_token):
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid or missing API token."},
            )
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=runtime_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-AgentCorp-Token", "Accept"],
    )

    app.include_router(api_router)
    return app


app = create_app()
