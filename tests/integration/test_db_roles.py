"""Least-privilege database roles (NFR4): what the API's runtime role can and cannot do.

Applies the real docker/postgres/init/20-grants.sql inside the test's rolled-back
transaction (roles and grants are transactional in PostgreSQL), then acts as weather_app.
"""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

GRANTS_SQL = Path(__file__).parents[2] / "docker" / "postgres" / "init" / "20-grants.sql"
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _statements(sql: str) -> list[str]:
    without_comments = re.sub(r"--[^\n]*", "", sql)
    return [s.strip() for s in without_comments.split(";") if s.strip()]


@pytest.fixture
async def as_app(connection: AsyncConnection) -> AsyncConnection:
    """The test connection, switched to the weather_app role with the shipped grants."""
    # NOLOGIN: these exist only inside the rolled-back test transaction.
    await connection.execute(text("CREATE ROLE weather_migrator NOLOGIN"))
    await connection.execute(text("CREATE ROLE weather_app NOLOGIN"))
    for statement in _statements(GRANTS_SQL.read_text()):
        await connection.execute(text(statement))
    await connection.execute(
        text("INSERT INTO sensors (id, name) VALUES ('s1', 'Roof')")  # as the owner
    )
    await connection.execute(text("SET LOCAL ROLE weather_app"))
    return connection


async def _denied(conn: AsyncConnection, sql: str) -> None:
    # Each attempt in its own savepoint, so a refusal doesn't abort the test transaction.
    with pytest.raises(ProgrammingError, match=r"permission denied|must be owner"):
        async with conn.begin_nested():
            await conn.execute(text(sql))


async def test_app_role_can_read_insert_and_upsert(as_app: AsyncConnection) -> None:
    assert (await as_app.execute(text("SELECT count(*) FROM sensors"))).scalar_one() == 1
    upsert = text(
        "INSERT INTO readings (sensor_id, metric, value, recorded_at) "
        "VALUES ('s1', 'temperature', :v, :t) "
        "ON CONFLICT (sensor_id, metric, recorded_at) DO UPDATE SET value = excluded.value "
        "RETURNING value"
    )
    assert (await as_app.execute(upsert, {"v": 1.0, "t": T0})).scalar_one() == 1.0
    assert (await as_app.execute(upsert, {"v": 2.0, "t": T0})).scalar_one() == 2.0
    await as_app.execute(text("INSERT INTO sensors (id, name) VALUES ('s2', 'Shed')"))
    await as_app.execute(text("UPDATE sensors SET name = 'Shed 2' WHERE id = 's2'"))


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE readings",
        "CREATE TABLE intruder (id int)",
        "ALTER TABLE sensors ADD COLUMN owner text",
        "DELETE FROM sensors WHERE id = 's1'",
        "TRUNCATE readings",
        "CREATE INDEX ix_evil ON readings (value)",
    ],
)
async def test_app_role_has_no_ddl_or_delete(as_app: AsyncConnection, sql: str) -> None:
    await _denied(as_app, sql)


async def test_app_role_cannot_create_in_the_public_schema(as_app: AsyncConnection) -> None:
    await _denied(as_app, "CREATE FUNCTION evil() RETURNS int LANGUAGE sql AS 'SELECT 1'")


async def test_future_tables_from_the_migrator_are_granted_automatically(
    connection: AsyncConnection,
) -> None:
    await connection.execute(text("CREATE ROLE weather_migrator NOLOGIN"))
    await connection.execute(text("CREATE ROLE weather_app NOLOGIN"))
    await connection.execute(text("GRANT CREATE, USAGE ON SCHEMA public TO weather_migrator"))
    for statement in _statements(GRANTS_SQL.read_text()):
        await connection.execute(text(statement))

    # A later migration creates a table, as the migrator...
    await connection.execute(text("SET LOCAL ROLE weather_migrator"))
    await connection.execute(text("CREATE TABLE future_table (id int)"))
    # ...and the app can use it without any extra GRANT.
    await connection.execute(text("SET LOCAL ROLE weather_app"))
    await connection.execute(text("INSERT INTO future_table VALUES (1)"))
    await _denied(connection, "DROP TABLE future_table")
