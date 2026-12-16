""" "Latest data" mode: no date range -> most recent reading per sensor and metric (#11, FR5)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncConnection

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

URL = "/api/v1/metrics/stats"
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _iso(offset: timedelta) -> str:
    return (T0 + offset).isoformat()


@pytest.fixture
async def data(api_client: AsyncClient) -> None:
    """s1: temperature at T0 (10), T0+2h (30), T0+1h (20) -> latest is 30 at T0+2h.
    s1 humidity only at T0 (55). s2: temperature at T0+5d (5). s3: no readings."""
    for sensor_id in ("s1", "s2", "s3"):
        r = await api_client.post("/api/v1/sensors", json={"id": sensor_id, "name": sensor_id})
        assert r.status_code == 201
    batches = {
        "s1": [
            (timedelta(0), {"temperature": 10.0, "humidity": 55.0}),
            (timedelta(hours=2), {"temperature": 30.0}),
            (timedelta(hours=1), {"temperature": 20.0}),  # sent last, but not the latest
        ],
        "s2": [(timedelta(days=5), {"temperature": 5.0})],
    }
    for sensor_id, items in batches.items():
        readings = [{"recorded_at": _iso(o), "metrics": m} for o, m in items]
        r = await api_client.post(
            f"/api/v1/sensors/{sensor_id}/readings:batch", json={"readings": readings}
        )
        assert r.status_code == 201


def _metric(body: dict[str, Any], sensor_id: str, metric: str) -> dict[str, Any]:
    result = next(r for r in body["results"] if r["sensor_id"] == sensor_id)
    stat: dict[str, Any] = result["metrics"][metric]
    return stat


@pytest.mark.usefixtures("data")
async def test_no_range_returns_the_latest_reading_per_sensor_and_metric(
    api_client: AsyncClient,
) -> None:
    response = await api_client.get(
        URL, params={"sensor_ids": "s1,s2,s3", "metrics": "temperature,humidity"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["query"] == {
        "mode": "latest",
        "sensor_ids": ["s1", "s2", "s3"],
        "metrics": ["temperature", "humidity"],
        "statistic": "avg",
        "from": None,
        "to": None,
    }
    assert _metric(body, "s1", "temperature") == {
        "statistic": "avg",
        "value": 30.0,
        "count": 1,
        "recorded_at": "2026-12-01T02:00:00Z",
    }
    assert _metric(body, "s1", "humidity")["value"] == 55.0
    assert _metric(body, "s2", "temperature")["recorded_at"] == "2026-12-06T00:00:00Z"
    # A metric never reported: null, count 0, no timestamp.
    assert _metric(body, "s2", "humidity") == {
        "statistic": "avg",
        "value": None,
        "count": 0,
        "recorded_at": None,
    }
    assert _metric(body, "s3", "temperature")["count"] == 0


@pytest.mark.usefixtures("data")
@pytest.mark.parametrize("statistic", ["min", "max", "sum", "avg"])
async def test_statistic_of_a_single_value_is_that_value(
    api_client: AsyncClient, statistic: str
) -> None:
    body = (
        await api_client.get(
            URL, params={"sensor_ids": "s1", "metrics": "temperature", "statistic": statistic}
        )
    ).json()

    assert _metric(body, "s1", "temperature")["value"] == 30.0
    assert _metric(body, "s1", "temperature")["statistic"] == statistic


@pytest.mark.usefixtures("data")
async def test_latest_mode_works_with_all_sensors(api_client: AsyncClient) -> None:
    body = (await api_client.get(URL, params={"metrics": "temperature"})).json()

    assert body["query"]["mode"] == "latest"
    assert body["query"]["sensor_ids"] == "all"
    assert [(r["sensor_id"], r["metrics"]["temperature"]["value"]) for r in body["results"]] == [
        ("s1", 30.0),
        ("s2", 5.0),
        ("s3", None),
    ]


@pytest.mark.usefixtures("data")
async def test_latest_mode_unknown_sensor_is_404(api_client: AsyncClient) -> None:
    response = await api_client.get(URL, params={"sensor_ids": "s1,ghost", "metrics": "humidity"})

    assert response.status_code == 404


@pytest.fixture
def statements(connection: AsyncConnection) -> Iterator[list[str]]:
    seen: list[str] = []

    def _record(_c: object, _cur: object, statement: str, *_a: object) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(connection.sync_engine, "before_cursor_execute", _record)
    yield seen
    event.remove(connection.sync_engine, "before_cursor_execute", _record)


@pytest.mark.usefixtures("data")
async def test_latest_is_one_lateral_limit_1_query(
    api_client: AsyncClient, statements: list[str]
) -> None:
    statements.clear()

    await api_client.get(URL, params={"sensor_ids": "s1,s2", "metrics": "temperature,humidity"})

    reading_queries = [s for s in statements if "FROM readings" in s]
    assert len(reading_queries) == 1
    assert "LATERAL" in reading_queries[0]
    assert "ORDER BY readings.recorded_at DESC" in reading_queries[0]
    assert "LIMIT" in reading_queries[0]
