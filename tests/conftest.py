from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from weather_api.config import Settings
from weather_api.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(environment="test")


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c
