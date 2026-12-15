"""Integration fixtures: a real PostgreSQL from WEATHER_DATABASE_URL.

Migrations are applied once per test session. Each test gets a connection inside an
outer transaction that is rolled back afterwards, so tests never see each other's data.
"""

import os
from collections.abc import AsyncIterator

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from weather_api.config import Settings
from weather_api.db.engine import build_engine
from weather_api.db.migrate import upgrade_to_head


@pytest.fixture(scope="session")
def db_settings() -> Settings:
    return Settings(environment="test", database_url=SecretStr(os.environ["WEATHER_DATABASE_URL"]))


@pytest.fixture(scope="session")
def migrated_db(db_settings: Settings) -> Settings:
    upgrade_to_head(db_settings)
    return db_settings


@pytest.fixture
async def engine(migrated_db: Settings) -> AsyncIterator[AsyncEngine]:
    # One engine per test: asyncpg connections are bound to the event loop that made them,
    # and each test runs in its own loop.
    eng = build_engine(migrated_db)
    yield eng
    await eng.dispose()


@pytest.fixture
async def connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as conn:
        outer = await conn.begin()
        yield conn
        await outer.rollback()


@pytest.fixture
async def db_session(connection: AsyncConnection) -> AsyncIterator[AsyncSession]:
    # Code under test may commit; with create_savepoint those commits release a SAVEPOINT
    # inside the outer transaction, which the connection fixture still rolls back.
    async with AsyncSession(
        bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
    ) as session:
        yield session
