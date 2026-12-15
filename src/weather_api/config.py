"""Application settings, loaded from environment variables (prefix ``WEATHER_``)."""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WEATHER_", env_file=".env", extra="ignore")

    app_name: str = "Weather Sensor Metrics API"
    environment: Literal["local", "test", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Interactive docs are handy locally; switch off in production to shrink the attack surface.
    docs_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
