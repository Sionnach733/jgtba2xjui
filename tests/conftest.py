import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from weather_api.config import Settings
from weather_api.main import create_app

DATABASE_URL_ENV = "WEATHER_DATABASE_URL"

# Port 1 on loopback refuses connections immediately: unit tests get a syntactically valid
# URL that can never reach a real database.
UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://nobody@127.0.0.1:1/nothing"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get(DATABASE_URL_ENV):
        return
    skip = pytest.mark.skip(reason=f"integration test: set {DATABASE_URL_ENV} to run")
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
