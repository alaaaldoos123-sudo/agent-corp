"""Async SQLite engine builder, WAL pragma setup, and FastAPI session dependency."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from fastapi import Request
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.db.models import Base


def _is_sqlite_url(database_url: str) -> bool:
    return make_url(database_url).drivername.startswith("sqlite")


def _is_in_memory_sqlite(database_url: str) -> bool:
    url = make_url(database_url)
    return _is_sqlite_url(database_url) and (url.database in (None, "", ":memory:"))


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    """Create parent directory for file-based SQLite databases before connecting."""
    if not _is_sqlite_url(database_url) or _is_in_memory_sqlite(database_url):
        return
    url = make_url(database_url)
    if url.database:
        db_path = Path(url.database)
        db_path.parent.mkdir(parents=True, exist_ok=True)


def build_engine(database_url: str) -> AsyncEngine:
    """Build an async SQLAlchemy engine configured for SQLite concurrency."""
    _ensure_sqlite_parent_dir(database_url)
    is_sqlite = _is_sqlite_url(database_url)
    is_memory = _is_in_memory_sqlite(database_url)

    engine_kwargs: dict[str, Any] = {"future": True}
    if is_memory:
        engine_kwargs["poolclass"] = StaticPool
        engine_kwargs["connect_args"] = {"check_same_thread": False}
    elif is_sqlite:
        engine_kwargs["connect_args"] = {"timeout": 30}

    engine = create_async_engine(database_url, **engine_kwargs)

    if is_sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _configure_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.close()

    return engine


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to the provided engine."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


async def _ensure_sqlite_columns(
    conn: Any,
    table_name: str,
    columns_ddl: list[tuple[str, str]],
    indexes_ddl: list[str] | None = None,
) -> None:
    """Idempotently add missing columns and indexes to an existing SQLite table."""
    result = await conn.execute(text(f"PRAGMA table_info({table_name});"))
    rows = result.fetchall()
    if not rows:
        return
    existing = {row[1] for row in rows}
    for col_name, ddl in columns_ddl:
        if col_name not in existing:
            await conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {ddl};"))
    for idx_sql in indexes_ddl or []:
        await conn.execute(text(idx_sql))


async def init_db(engine: AsyncEngine) -> None:
    """Create database tables and apply idempotent SQLite column upgrades."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "sqlite":
            await _ensure_sqlite_columns(
                conn,
                "accounts",
                [
                    (
                        "identity_id",
                        "identity_id VARCHAR(36) REFERENCES account_identities(id) "
                        "ON DELETE SET NULL",
                    ),
                    ("last_error", "last_error TEXT"),
                    ("plan_tier", "plan_tier VARCHAR(100)"),
                    ("plan_source", "plan_source VARCHAR(32)"),
                    ("available_models_json", "available_models_json TEXT"),
                    ("usage_snapshot_json", "usage_snapshot_json TEXT"),
                    ("models_synced_at", "models_synced_at DATETIME"),
                ],
                [
                    "CREATE INDEX IF NOT EXISTS ix_accounts_identity_id "
                    "ON accounts (identity_id);",
                ],
            )
            await _ensure_sqlite_columns(
                conn,
                "team_missions",
                [
                    (
                        "execution_strategy",
                        "execution_strategy VARCHAR(32) NOT NULL DEFAULT 'direct_parallel'",
                    ),
                    ("orchestration_phase", "orchestration_phase VARCHAR(32)"),
                    ("delegation_plan_json", "delegation_plan_json TEXT"),
                    ("executive_summary", "executive_summary TEXT"),
                    (
                        "parent_mission_id",
                        "parent_mission_id VARCHAR(36) REFERENCES team_missions(id) "
                        "ON DELETE SET NULL",
                    ),
                    (
                        "iteration_number",
                        "iteration_number INTEGER NOT NULL DEFAULT 1",
                    ),
                ],
                [
                    "CREATE INDEX IF NOT EXISTS ix_team_missions_parent_mission_id "
                    "ON team_missions (parent_mission_id);",
                ],
            )
            await _ensure_sqlite_columns(
                conn,
                "agent_runs",
                [
                    ("role_stage", "role_stage VARCHAR(32) NOT NULL DEFAULT 'specialist'"),
                    ("assigned_task", "assigned_task TEXT"),
                ],
            )
            await _ensure_sqlite_columns(
                conn,
                "agent_bindings",
                [
                    ("effort_override", "effort_override VARCHAR(20)"),
                ],
            )


async def get_db_session(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async SQLAlchemy session from app state."""
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with session_factory() as session:
        yield session
