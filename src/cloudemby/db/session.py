"""Async SQLAlchemy engine and session management (SQLite WAL/FK + PostgreSQL ready)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def ensure_sqlite_parent_dir(database_url: str) -> None:
    """Ensure the parent directory exists for file-backed SQLite URLs."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return
    db_path = url.database
    if not db_path or db_path == ":memory:" or db_path.startswith("file:"):
        return
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)


def _register_sqlite_pragmas(engine: AsyncEngine) -> None:
    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=10000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()


def create_async_engine_from_url(database_url: str, *, echo: bool = False) -> AsyncEngine:
    """Create a properly configured AsyncEngine for SQLite or PostgreSQL."""
    url = make_url(database_url)
    backend = url.get_backend_name()
    ensure_sqlite_parent_dir(database_url)

    kwargs: dict[str, Any] = {"echo": echo}
    if backend == "sqlite":
        kwargs["connect_args"] = {"timeout": 10.0}
    else:
        kwargs["pool_pre_ping"] = True

    engine = create_async_engine(database_url, **kwargs)
    if backend == "sqlite":
        _register_sqlite_pragmas(engine)
    return engine


def init_db_engine(database_url: str, *, echo: bool = False) -> AsyncEngine:
    """Initialize module-level AsyncEngine and session factory."""
    global _engine, _session_factory
    _engine = create_async_engine_from_url(database_url, echo=echo)
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return _engine


def get_engine() -> AsyncEngine:
    """Return initialized AsyncEngine."""
    if _engine is None:
        raise RuntimeError("Database engine is not initialized. Call init_db_engine() first.")
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return initialized async_sessionmaker."""
    if _session_factory is None:
        raise RuntimeError("Session factory is not initialized. Call init_db_engine() first.")
    return _session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an AsyncSession."""
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def dispose_db_engine() -> None:
    """Dispose the module-level AsyncEngine and reset globals."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
