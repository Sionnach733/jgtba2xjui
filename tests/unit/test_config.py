import os
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from tests.conftest import TEST_DATABASE_URL_ENV
from weather_api.config import Settings, get_settings

VALID_URL = "postgresql+asyncpg://user:pw@db.example:5432/weather"


def test_database_url_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEATHER_DATABASE_URL", raising=False)

    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None)


def test_database_url_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEATHER_DATABASE_URL", VALID_URL)

    assert Settings(_env_file=None).database_url.get_secret_value() == VALID_URL


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://user:pw@db/weather",  # sync driver would block the event loop
        "sqlite+aiosqlite:///weather.db",
        "mysql+aiomysql://user:pw@db/weather",
        "not a url",
    ],
)
def test_database_url_must_use_asyncpg(url: str) -> None:
    with pytest.raises(ValidationError, match="postgresql\\+asyncpg"):
        Settings(database_url=SecretStr(url))


def test_database_url_is_not_exposed_in_repr() -> None:
    settings = Settings(database_url=SecretStr(VALID_URL))

    assert "pw" not in repr(settings)
    assert "pw" not in str(settings.model_dump())


@pytest.mark.parametrize("timeout_ms", [0, -1, 60_001])
def test_statement_timeout_bounds(timeout_ms: int) -> None:
    with pytest.raises(ValidationError):
        Settings(database_url=SecretStr(VALID_URL), db_statement_timeout_ms=timeout_ms)


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEATHER_DATABASE_URL", VALID_URL)
    get_settings.cache_clear()
    try:
        assert get_settings() is get_settings()
    finally:
        get_settings.cache_clear()


# --- the suite is hermetic: nothing from a developer's machine leaks into Settings ----------


def test_a_local_env_file_is_ignored_by_the_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A developer's .env holds real keys and the dev database URL (the suite drops tables).
    (tmp_path / ".env").write_text("WEATHER_LOG_LEVEL=DEBUG\nWEATHER_DOCS_ENABLED=false\n")
    monkeypatch.chdir(tmp_path)

    settings = Settings(database_url=SecretStr(VALID_URL))

    assert settings.log_level == "INFO"
    assert settings.docs_enabled is True


def test_exported_weather_variables_are_cleared_for_the_tests() -> None:
    leaked = [n for n in os.environ if n.startswith("WEATHER_") and n != TEST_DATABASE_URL_ENV]

    assert leaked == []
