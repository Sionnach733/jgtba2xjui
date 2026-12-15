"""Run Alembic migrations programmatically.

Used by the docker-compose ``migrate`` service (``python -m weather_api.db.migrate``) and the
integration tests. The script location is a package resource, so this works from the
installed wheel in the container without alembic.ini.
"""

from alembic import command
from alembic.config import Config

from weather_api.config import Settings, get_settings

SCRIPT_LOCATION = "weather_api:migrations"


def alembic_config(settings: Settings) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", SCRIPT_LOCATION)
    # Passed as an attribute rather than a main option: ini interpolation would mangle '%'
    # in passwords, and the URL never touches a file.
    cfg.attributes["database_url"] = settings.database_url.get_secret_value()
    return cfg


def upgrade_to_head(settings: Settings) -> None:
    command.upgrade(alembic_config(settings), "head")


def downgrade_to_base(settings: Settings) -> None:
    command.downgrade(alembic_config(settings), "base")


if __name__ == "__main__":  # pragma: no cover - exercised by docker compose
    upgrade_to_head(get_settings())
