"""Application settings, loaded from environment variables (prefix ``WEATHER_``)."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from weather_api.security.api_keys import parse_api_keys

ASYNC_DRIVER_PREFIX = "postgresql+asyncpg://"
DB_POOL_SIZE_MAX = 20
DB_MAX_OVERFLOW_MAX = 20


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WEATHER_",
        env_file=".env",
        extra="ignore",
        # Settings hold credentials: a startup error must never print the offending value
        # (e.g. a DATABASE_URL with the wrong driver still contains the password).
        hide_input_in_errors=True,
    )

    app_name: str = "Weather Sensor Metrics API"
    environment: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Interactive docs are handy locally; switch off in production to shrink the attack surface.
    docs_enabled: bool = True

    # Required, no default: credentials only ever come from the environment.
    # SecretStr keeps the password out of repr(), logs and tracebacks.
    database_url: SecretStr
    db_statement_timeout_ms: Annotated[int, Field(ge=1, le=60_000)] = 5_000
    db_connect_timeout_s: Annotated[float, Field(gt=0, le=30)] = 5.0
    # Per instance, at most pool + overflow connections; keep instances x that below the
    # weather_app CONNECTION LIMIT in docker/postgres/init/10-roles.sh (a test checks one).
    db_pool_size: Annotated[int, Field(ge=1, le=DB_POOL_SIZE_MAX)] = 5
    db_max_overflow: Annotated[int, Field(ge=0, le=DB_MAX_OVERFLOW_MAX)] = 5
    readiness_timeout_s: Annotated[float, Field(gt=0, le=10)] = 2.0
    # /readyz reuses its result this long, so a flood of probes can't drain the DB pool.
    readiness_cache_s: Annotated[float, Field(ge=0, le=10)] = 1.0
    # NFR1. The largest legitimate request (a full batch, pretty-printed) is well under this.
    max_request_body_bytes: Annotated[int, Field(ge=1024, le=10 * 1024 * 1024)] = 256 * 1024

    # Rate limits (NFR4, ADR-0005): token buckets per API key and scope; failed authentication
    # is limited per client IP. Per process: with N instances the effective limit is N times.
    rate_limit_enabled: bool = True
    rate_limit_read_per_minute: Annotated[int, Field(ge=1, le=100_000)] = 600
    rate_limit_ingest_per_minute: Annotated[int, Field(ge=1, le=100_000)] = 300
    rate_limit_unauthenticated_per_minute: Annotated[int, Field(ge=1, le=100_000)] = 60

    # Comma-separated key_id:sha256hex:scopes entries (see weather_api.security.api_keys).
    # Empty by default: with no keys configured every /api/v1 request is refused (fail closed).
    api_keys: SecretStr = SecretStr("")

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, value: SecretStr) -> SecretStr:
        # A sync driver would block the event loop; fail at startup instead.
        if not value.get_secret_value().startswith(ASYNC_DRIVER_PREFIX):
            msg = f"database_url must start with {ASYNC_DRIVER_PREFIX}"
            raise ValueError(msg)
        return value

    @field_validator("api_keys")
    @classmethod
    def _valid_api_keys(cls, value: SecretStr) -> SecretStr:
        parse_api_keys(value.get_secret_value())  # fail at startup on a malformed entry
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()  # required fields come from the environment
