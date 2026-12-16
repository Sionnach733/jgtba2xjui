"""Ingesting readings against a real database (FR2, FR3)."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.models import Reading

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

URL = "/api/v1/sensors/roof-01/readings"
T0 = "2026-12-01T12:00:00+00:00"


@pytest.fixture
async def roof(api_client: AsyncClient) -> None:
    response = await api_client.post("/api/v1/sensors", json={"id": "roof-01", "name": "Roof"})
    assert response.status_code == 201


async def _rows(db_session: AsyncSession) -> list[tuple[object, ...]]:
    result = await db_session.execute(
        select(Reading.metric, Reading.value, Reading.recorded_at).order_by(Reading.metric)
    )
    return [tuple(row) for row in result.all()]


@pytest.mark.usefixtures("roof")
async def test_reading_is_stored_and_returned(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    response = await api_client.post(
        URL, json={"recorded_at": T0, "metrics": {"temperature": 21.5, "humidity": 61}}
    )

    assert response.status_code == 201
    assert response.json() == {
        "sensor_id": "roof-01",
        "recorded_at": "2026-12-01T12:00:00Z",
        "metrics": {"temperature": 21.5, "humidity": 61.0},
    }
    t0 = datetime(2026, 12, 1, 12, tzinfo=UTC)
    assert await _rows(db_session) == [("humidity", 61.0, t0), ("temperature", 21.5, t0)]


@pytest.mark.usefixtures("roof")
async def test_recorded_at_defaults_to_server_time(api_client: AsyncClient) -> None:
    response = await api_client.post(URL, json={"metrics": {"pressure": 1013.2}})

    assert response.status_code == 201
    recorded_at = datetime.fromisoformat(response.json()["recorded_at"])
    assert abs(datetime.now(UTC) - recorded_at) < timedelta(minutes=1)


@pytest.mark.usefixtures("roof")
async def test_reposting_same_reading_upserts(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    await api_client.post(URL, json={"recorded_at": T0, "metrics": {"temperature": 20.0}})

    response = await api_client.post(
        URL, json={"recorded_at": T0, "metrics": {"temperature": 22.0}}
    )

    assert response.status_code == 201
    count = await db_session.scalar(select(func.count()).select_from(Reading))
    assert count == 1
    assert (await _rows(db_session))[0][1] == 22.0


@pytest.mark.usefixtures("roof")
async def test_same_instant_in_another_timezone_is_the_same_reading(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    await api_client.post(URL, json={"recorded_at": T0, "metrics": {"humidity": 40}})
    await api_client.post(
        URL, json={"recorded_at": "2026-12-01T13:00:00+01:00", "metrics": {"humidity": 45}}
    )

    assert await db_session.scalar(select(func.count()).select_from(Reading)) == 1


async def test_unknown_sensor_is_404(api_client: AsyncClient, db_session: AsyncSession) -> None:
    response = await api_client.post(
        "/api/v1/sensors/ghost/readings", json={"metrics": {"humidity": 50}}
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Sensor 'ghost' does not exist."
    assert await db_session.scalar(select(func.count()).select_from(Reading)) == 0
