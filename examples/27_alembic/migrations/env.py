"""Alembic environment for Netezza (sync by default, async with NZPY_ALEMBIC_ASYNC=1)."""

from __future__ import annotations

import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

import nzpy_extended.sqlalchemy_dialect.alembic_impl  # noqa: F401 - registers the impl
from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models import Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    url = os.environ.get("NZPY_ALEMBIC_URL") or config.get_main_option("sqlalchemy.url")
    if not url or "user:password@" in url:
        raise RuntimeError(
            "Set NZPY_ALEMBIC_URL (or sqlalchemy.url in alembic.ini) to a "
            "netezza+nzpy_extended:// or netezza+nzpy_extended_async:// URL"
        )
    return url


def _include_object(obj, name, type_, reflected, compare_to):
    # Netezza has no SQL indexes and does not expose CHECK constraints in
    # reflection; never let autogenerate invent diffs for them.
    if type_ in {"index", "check_constraint"}:
        return False
    return True


def run_migrations_online_sync() -> None:
    connectable = create_engine(_url(), pool_pre_ping=True)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=_include_object,
            transactional_ddl=False,
        )
        with context.begin_transaction():
            context.run_migrations()


async def run_migrations_online_async() -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    connectable = create_async_engine(_url(), pool_pre_ping=True)

    def do_run_migrations(sync_connection: Connection) -> None:
        context.configure(
            connection=sync_connection,
            target_metadata=target_metadata,
            include_object=_include_object,
            transactional_ddl=False,
        )
        with context.begin_transaction():
            context.run_migrations()

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transactional_ddl=False,
    )
    with context.begin_transaction():
        context.run_migrations()
elif context.config.get_main_option("async") == "true" or os.environ.get("NZPY_ALEMBIC_ASYNC") == "1":
    asyncio.run(run_migrations_online_async())
else:
    run_migrations_online_sync()
