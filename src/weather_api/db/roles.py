"""Database roles used by migrations (NFR4; see docker/postgres/init/).

Alembic calls these inside its transaction:

- ``assume_migrator_role``: whoever logged in (the migrator itself, or a superuser running
  ``make migrate`` from the host), objects are created as ``weather_migrator``, so the
  default privileges in 20-grants.sql always apply and the API role gets its row rights.
- ``lock_alembic_version``: the API role must not be able to rewrite the recorded schema
  version (default privileges would otherwise grant it row rights on that table too).

Both are no-ops on databases without these roles (e.g. the test database).
"""

import logging

from sqlalchemy import Connection, text

logger = logging.getLogger(__name__)

MIGRATOR_ROLE = "weather_migrator"
APP_ROLE = "weather_app"


def _role_exists(connection: Connection, role: str) -> bool:
    found = connection.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role})
    return found.scalar() is not None


def assume_migrator_role(connection: Connection) -> bool:
    """``SET LOCAL ROLE weather_migrator`` if it exists; returns whether it did."""
    if not _role_exists(connection, MIGRATOR_ROLE):
        return False
    connection.execute(text("SET LOCAL ROLE weather_migrator"))
    return True


def lock_alembic_version(connection: Connection) -> bool:
    """Revoke the API role's rights on alembic_version; returns whether it did."""
    if not _role_exists(connection, APP_ROLE):
        return False
    can_revoke = connection.execute(
        text(
            "SELECT t.tableowner = current_user OR r.rolsuper "
            "FROM pg_tables t, pg_roles r "
            "WHERE t.schemaname = 'public' AND t.tablename = 'alembic_version' "
            "AND r.rolname = current_user"
        )
    ).scalar()
    if not can_revoke:
        logger.warning("alembic_version is not owned by the migrating role; not revoking")
        return False
    connection.execute(text("REVOKE ALL ON alembic_version FROM weather_app"))
    return True
