import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from weather_api.config import Settings
from weather_api.main import create_app

# Deliberately not WEATHER_DATABASE_URL: see tests/integration/conftest.py.
TEST_DATABASE_URL_ENV = "WEATHER_TEST_DATABASE_URL"

# Port 1 on loopback refuses connections immediately: unit tests get a syntactically valid
# URL that can never reach a real database.
UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://nobody@127.0.0.1:1/nothing"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get(TEST_DATABASE_URL_ENV):
        return
    skip = pytest.mark.skip(
        reason=f"integration test: run `make test`, or set {TEST_DATABASE_URL_ENV}"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="test", database_url=SecretStr(UNREACHABLE_DATABASE_URL))


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c
