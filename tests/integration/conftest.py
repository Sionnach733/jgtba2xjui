"""Integration fixtures: a disposable PostgreSQL from WEATHER_TEST_DATABASE_URL.

A separate variable from the app's WEATHER_DATABASE_URL, so the suite (which drops tables
in the migration round-trip test) can never run against a dev or production database by
accident. `make test` starts one with docker-compose.test.yml.

Migrations are applied once per test session. Each test gets a connection inside an
outer transaction that is rolled back afterwards, so tests never see each other's data.
"""

import os
from collections.abc import AsyncIterator

import pytest
from httpx2 import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from tests.conftest import FULL_KEY, TEST_API_KEYS, TEST_DATABASE_URL_ENV
from weather_api.config import Settings
from weather_api.db.engine import build_engine, get_session
from weather_api.db.migrate import upgrade_to_head
from weather_api.main import create_app
from weather_api.security.api_keys import API_KEY_HEADER

REQUIRED_DB_NAME_SUFFIX = "_test"


@pytest.fixture(scope="session")
def db_settings() -> Settings:
    url = os.environ[TEST_DATABASE_URL_ENV]
    database = make_url(url).database or ""
    if not database.endswith(REQUIRED_DB_NAME_SUFFIX):
        pytest.exit(
            f"Refusing to run integration tests against database {database!r}: the suite drops "
            f"tables, so the database name must end with {REQUIRED_DB_NAME_SUFFIX!r}.",
            returncode=2,
        )
    return Settings(
        environment="test", database_url=SecretStr(url), api_keys=SecretStr(TEST_API_KEYS)
    )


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


@pytest.fixture
async def api_client(migrated_db: Settings, db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    """The real app, in this test's event loop, using the rolled-back test session.

    TestClient would run the app on another thread's event loop, where the test's asyncpg
    connection can't be used. ASGITransport doesn't run the lifespan; the overridden
    session dependency makes that unnecessary.
    """
    app = create_app(migrated_db)

    async def _test_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_session] = _test_session
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={API_KEY_HEADER: FULL_KEY},
    ) as client:
        yield client
