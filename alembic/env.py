"""Async Alembic environment configured dynamically from CloudEmby Settings."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import event, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from cloudemby.config import get_settings
from cloudemby.db.models import Base
from cloudemby.db.session import ensure_sqlite_parent_dir

config = context.config

if config.config_file_name is not None and config.attributes.get("connection") is None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _get_database_url() -> str:
    override = config.get_main_option("sqlalchemy.url")
    # Prefer runtime Settings unless explicitly overridden via config attribute
    if config.attributes.get("database_url"):
        return str(config.attributes["database_url"])
    settings_url = get_settings().database_url
    return settings_url or override


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = _get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    is_sqlite = connection.dialect.name == "sqlite"
    caller_in_tx = connection.in_transaction()

    if is_sqlite:
        # Exit any implicit SQLAlchemy autobegin transaction and disable SQLite FK checks
        # before batch_alter_table rebuilds parent tables.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        if not caller_in_tx and connection.in_transaction():
            connection.commit()

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        compare_type=True,
    )

    try:
        with context.begin_transaction():
            context.run_migrations()
        if is_sqlite:
            violations = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if not caller_in_tx and connection.in_transaction():
                connection.rollback()
            if violations:
                raise RuntimeError(
                    f"SQLite foreign_key_check failed after migrations: {violations}"
                )
    finally:
        if is_sqlite:
            if not caller_in_tx and connection.in_transaction():
                connection.rollback()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            if not caller_in_tx and connection.in_transaction():
                connection.rollback()
            if (
                caller_in_tx
                and connection.exec_driver_sql("PRAGMA foreign_keys").scalar() != 1
            ):
                # Caller holds an outer transaction (e.g. engine.begin()); SQLite ignores
                # PRAGMA foreign_keys=ON mid-transaction, so restore it on pool checkin.
                raw_con = connection.connection
                target_dbapi_con = (
                    getattr(raw_con, "dbapi_connection", raw_con)
                    if raw_con is not None
                    else None
                )
                if target_dbapi_con is not None:
                    restored = False

                    @event.listens_for(connection.engine, "checkin")
                    def _restore_sqlite_fk(dbapi_con: object, _con_rec: object) -> None:
                        nonlocal restored, target_dbapi_con
                        if (
                            restored
                            or dbapi_con is None
                            or dbapi_con is not target_dbapi_con
                        ):
                            return
                        restored = True
                        target_dbapi_con = None
                        cursor = dbapi_con.cursor()  # type: ignore[attr-defined]
                        try:
                            cursor.execute("PRAGMA foreign_keys=ON")
                        finally:
                            cursor.close()


async def run_async_migrations() -> None:
    """Run migrations in 'online' mode using an AsyncEngine."""
    url = _get_database_url()
    ensure_sqlite_parent_dir(url)
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = url

    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        do_run_migrations(connection)
        return
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
