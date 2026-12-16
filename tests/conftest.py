import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from weather_api.config import Settings
from weather_api.main import create_app
from weather_api.security.api_keys import API_KEY_HEADER, generate_api_key, hash_api_key

# Deliberately not WEATHER_DATABASE_URL: see tests/integration/conftest.py.
TEST_DATABASE_URL_ENV = "WEATHER_TEST_DATABASE_URL"

# Port 1 on loopback refuses connections immediately: unit tests get a syntactically valid
# URL that can never reach a real database.
UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://nobody@127.0.0.1:1/nothing"

# Hermetic settings. A developer's .env and exported WEATHER_* variables hold real keys and
# the dev database URL, and must never change what the suite sees (it drops tables). Done at
# import, before any fixture or test builds Settings; WEATHER_TEST_DATABASE_URL is the one
# variable the suite is meant to read.
Settings.model_config["env_file"] = None
for _name in [n for n in os.environ if n.startswith("WEATHER_") and n != TEST_DATABASE_URL_ENV]:
    del os.environ[_name]


# Generated per test run, so no key-like literals live in the repository.
READ_KEY = generate_api_key()
INGEST_KEY = generate_api_key()
FULL_KEY = generate_api_key()
TEST_API_KEYS = ",".join(
    [
        f"reader:{hash_api_key(READ_KEY)}:read",
        f"gateway:{hash_api_key(INGEST_KEY)}:ingest",
        f"admin:{hash_api_key(FULL_KEY)}:ingest+read",
    ]
)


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
    return Settings(
        environment="test",
        database_url=SecretStr(UNREACHABLE_DATABASE_URL),
        api_keys=SecretStr(TEST_API_KEYS),
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    """Authenticated with a key holding every scope; auth itself is tested separately."""
    with TestClient(create_app(settings), headers={API_KEY_HEADER: FULL_KEY}) as c:
        yield c


@pytest.fixture
def anon_client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c
