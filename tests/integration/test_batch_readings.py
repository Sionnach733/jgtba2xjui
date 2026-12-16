"""Batch ingestion against a real database (FR2b, FR3)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from weather_api.api.schemas import MAX_BATCH_SIZE
from weather_api.db.models import Reading

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

URL = "/api/v1/sensors/roof-01/readings:batch"
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _item(minutes: int, **metrics: float) -> dict[str, Any]:
    return {
        "recorded_at": (T0 + timedelta(minutes=minutes)).isoformat(),
        "metrics": metrics or {"temperature": 10.0, "humidity": 50.0},
    }


async def _count(db_session: AsyncSession) -> int:
    return await db_session.scalar(select(func.count()).select_from(Reading)) or 0


@pytest.fixture
async def roof(api_client: AsyncClient) -> None:
    response = await api_client.post("/api/v1/sensors", json={"id": "roof-01", "name": "Roof"})
    assert response.status_code == 201


@pytest.fixture
def insert_statements(connection: AsyncConnection) -> Iterator[list[str]]:
    """Records every INSERT sent on the test connection."""
    seen: list[str] = []

    def _record(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        if statement.lstrip().upper().startswith("INSERT INTO READINGS"):
            seen.append(statement)

    event.listen(connection.sync_engine, "before_cursor_execute", _record)
    yield seen
    event.remove(connection.sync_engine, "before_cursor_execute", _record)


@pytest.mark.usefixtures("roof")
async def test_full_batch_is_stored_in_one_statement(
    api_client: AsyncClient, db_session: AsyncSession, insert_statements: list[str]
) -> None:
    batch = {"readings": [_item(i) for i in range(MAX_BATCH_SIZE)]}

    response = await api_client.post(URL, json=batch)

    assert response.status_code == 201
    assert response.json() == {"stored": MAX_BATCH_SIZE * 2}
    assert await _count(db_session) == MAX_BATCH_SIZE * 2
    assert len(insert_statements) == 1


@pytest.mark.usefixtures("roof")
async def test_oversized_batch_stores_nothing(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    response = await api_client.post(
        URL, json={"readings": [_item(i) for i in range(MAX_BATCH_SIZE + 1)]}
    )

    assert response.status_code == 422
    assert await _count(db_session) == 0


@pytest.mark.usefixtures("roof")
async def test_one_bad_item_stores_nothing(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    readings = [_item(i) for i in range(10)]
    readings[7]["metrics"]["humidity"] = 150

    response = await api_client.post(URL, json={"readings": readings})

    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["body", "readings", 7, "metrics", "humidity"]
    assert await _count(db_session) == 0


@pytest.mark.usefixtures("roof")
async def test_duplicates_within_batch_last_one_wins(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    readings = [
        _item(0, temperature=1.0, humidity=50.0),
        _item(0, temperature=2.0),
        # Same instant written with a different offset is the same reading.
        {"recorded_at": "2026-12-01T01:00:00+01:00", "metrics": {"temperature": 3.0}},
    ]

    response = await api_client.post(URL, json={"readings": readings})

    assert response.status_code == 201
    assert response.json() == {"stored": 2}
    result = await db_session.execute(select(Reading.metric, Reading.value))
    rows = {metric: value for metric, value in result.all()}
    assert rows == {"temperature": 3.0, "humidity": 50.0}


@pytest.mark.usefixtures("roof")
async def test_batch_overwrites_existing_readings(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    await api_client.post(URL, json={"readings": [_item(0, temperature=1.0)]})

    response = await api_client.post(URL, json={"readings": [_item(0, temperature=9.0)]})

    assert response.status_code == 201
    assert await _count(db_session) == 1
    assert await db_session.scalar(select(Reading.value)) == 9.0


async def test_unknown_sensor_is_404_and_stores_nothing(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    response = await api_client.post(
        "/api/v1/sensors/ghost/readings:batch", json={"readings": [_item(0)]}
    )

    assert response.status_code == 404
    assert await _count(db_session) == 0
