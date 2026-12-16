"""Statistics over a date range against a real database (FR4, FR5, FR6)."""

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
DAY = timedelta(days=1)


def _at(offset: timedelta) -> str:
    return (T0 + offset).isoformat()


@pytest.fixture
async def data(api_client: AsyncClient) -> None:
    """s1: temperature 10/20/30 and humidity 50/70 within the day; s2: temperature 5.

    Rows exactly at `from` (T0) are included; a row exactly at `to` (T0 + 1 day) must be
    excluded, so it carries an outlier that would be obvious in every statistic.
    """
    for sensor_id in ("s1", "s2", "s3"):
        response = await api_client.post(
            "/api/v1/sensors", json={"id": sensor_id, "name": sensor_id}
        )
        assert response.status_code == 201
    readings = {
        "s1": [
            (timedelta(0), {"temperature": 10.0, "humidity": 50.0}),
            (timedelta(hours=1), {"temperature": 20.0}),
            (timedelta(hours=23, minutes=59), {"temperature": 30.0, "humidity": 70.0}),
            (DAY, {"temperature": 59.0, "humidity": 100.0}),  # at `to`: excluded
            (-timedelta(seconds=1), {"temperature": -80.0}),  # before `from`: excluded
        ],
        "s2": [(timedelta(hours=2), {"temperature": 5.0})],
    }
    for sensor_id, items in readings.items():
        batch = [{"recorded_at": _at(o), "metrics": m} for o, m in items]
        response = await api_client.post(
            f"/api/v1/sensors/{sensor_id}/readings:batch", json={"readings": batch}
        )
        assert response.status_code == 201


def _params(**overrides: Any) -> dict[str, Any]:
    params = {
        "sensor_ids": "s1,s2",
        "metrics": "temperature,humidity",
        "statistic": "avg",
        "from": _at(timedelta(0)),
        "to": _at(DAY),
    }
    return {**params, **overrides}


def _value(body: dict[str, Any], sensor_id: str, metric: str) -> dict[str, Any]:
    result = next(r for r in body["results"] if r["sensor_id"] == sensor_id)
    stat: dict[str, Any] = result["metrics"][metric]
    return stat


@pytest.mark.usefixtures("data")
@pytest.mark.parametrize(
    ("statistic", "temperature", "humidity"),
    [("avg", 20.0, 60.0), ("min", 10.0, 50.0), ("max", 30.0, 70.0), ("sum", 60.0, 120.0)],
)
async def test_statistics_over_half_open_range(
    api_client: AsyncClient, statistic: str, temperature: float, humidity: float
) -> None:
    response = await api_client.get(URL, params=_params(statistic=statistic))

    assert response.status_code == 200
    body = response.json()
    assert _value(body, "s1", "temperature") == {
        "statistic": statistic,
        "value": temperature,
        "count": 3,
    }
    assert _value(body, "s1", "humidity") == {"statistic": statistic, "value": humidity, "count": 2}


@pytest.mark.usefixtures("data")
async def test_missing_data_is_null_with_zero_count(api_client: AsyncClient) -> None:
    body = (await api_client.get(URL, params=_params(sensor_ids="s2,s3"))).json()

    assert _value(body, "s2", "temperature") == {"statistic": "avg", "value": 5.0, "count": 1}
    assert _value(body, "s2", "humidity") == {"statistic": "avg", "value": None, "count": 0}
    assert _value(body, "s3", "temperature")["count"] == 0


@pytest.mark.usefixtures("data")
async def test_response_shape_and_query_echo(api_client: AsyncClient) -> None:
    body = (await api_client.get(URL, params=_params(sensor_ids="s2,s1,s2"))).json()

    assert body["query"] == {
        "mode": "range",
        "sensor_ids": ["s2", "s1"],
        "metrics": ["temperature", "humidity"],
        "statistic": "avg",
        "from": "2026-12-01T00:00:00Z",
        "to": "2026-12-02T00:00:00Z",
    }
    # Results follow the requested sensor order; metrics follow the requested metric order.
    assert [r["sensor_id"] for r in body["results"]] == ["s2", "s1"]
    assert list(body["results"][1]["metrics"]) == ["temperature", "humidity"]


@pytest.mark.usefixtures("data")
async def test_unknown_sensor_ids_are_404_listing_them(api_client: AsyncClient) -> None:
    response = await api_client.get(URL, params=_params(sensor_ids="s1,ghost,zz-top"))

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown sensor ids: ghost, zz-top."


@pytest.fixture
def statements(connection: AsyncConnection) -> Iterator[list[str]]:
    seen: list[str] = []

    def _record(_c: object, _cur: object, statement: str, *_a: object) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(connection.sync_engine, "before_cursor_execute", _record)
    yield seen
    event.remove(connection.sync_engine, "before_cursor_execute", _record)


@pytest.mark.usefixtures("data")
async def test_aggregation_is_one_group_by_query(
    api_client: AsyncClient, statements: list[str]
) -> None:
    statements.clear()

    await api_client.get(URL, params=_params())

    aggregations = [s for s in statements if "FROM readings" in s]
    assert len(aggregations) == 1
    assert "GROUP BY readings.sensor_id, readings.metric" in aggregations[0]
