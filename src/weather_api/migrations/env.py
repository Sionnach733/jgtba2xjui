"""Alembic environment (async, online mode only)."""

import asyncio

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from weather_api.config import get_settings
from weather_api.db.models import Base
from weather_api.db.roles import assume_migrator_role, lock_alembic_version

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    # Set by weather_api.db.migrate; falls back to env settings for the `alembic` CLI.
    url = config.attributes.get("database_url")
    if isinstance(url, str):
        return url
    return get_settings().database_url.get_secret_value()


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        assume_migrator_role(connection)  # objects are always owned by weather_migrator
        context.run_migrations()
        lock_alembic_version(connection)  # the API role can't rewrite the schema version


async def _run_async() -> None:
    engine = create_async_engine(_database_url(), poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    msg = "Offline (SQL script) migrations are not supported."
    raise SystemExit(msg)

asyncio.run(_run_async())
