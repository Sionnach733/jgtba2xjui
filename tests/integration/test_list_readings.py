"""Listing readings against a real database (#42, FR9)."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncConnection

from weather_api.services import sensors as sensors_service

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALL = "/api/v1/readings"
T0 = datetime(2026, 12, 1, tzinfo=UTC)
H = timedelta(hours=1)


def _at(offset: timedelta) -> str:
    return (T0 + offset).isoformat().replace("+00:00", "Z")


# s1 and s2 report at the same instants (ties on recorded_at); s3 has a reading outside the
# range at each end, which must never appear.
DATA: dict[str, list[tuple[timedelta, dict[str, float]]]] = {
    "s1": [
        (0 * H, {"temperature": 10.0, "humidity": 50.0}),
        (1 * H, {"temperature": 11.0}),
        (2 * H, {"temperature": 12.0, "humidity": 52.0, "pressure": 1010.0}),
    ],
    "s2": [
        (0 * H, {"temperature": 20.0}),
        (1 * H, {"humidity": 61.0}),
        (2 * H, {"temperature": 22.0}),
    ],
    "s3": [
        (-H, {"temperature": -1.0}),  # before `from`
        (3 * H, {"temperature": 33.0}),  # exactly at `to`: excluded (half-open)
    ],
}


@pytest.fixture
async def data(api_client: AsyncClient) -> None:
    for sensor_id, items in DATA.items():
        response = await api_client.post(
            "/api/v1/sensors", json={"id": sensor_id, "name": sensor_id}
        )
        assert response.status_code == 201
        batch = [{"recorded_at": _at(o), "metrics": m} for o, m in items]
        response = await api_client.post(
            f"/api/v1/sensors/{sensor_id}/readings:batch", json={"readings": batch}
        )
        assert response.status_code == 201
    response = await api_client.post("/api/v1/sensors", json={"id": "quiet", "name": "no data"})
    assert response.status_code == 201


def _params(**overrides: Any) -> dict[str, Any]:
    return {"from": _at(0 * H), "to": _at(3 * H), **overrides}


def _keys(body: dict[str, Any]) -> list[tuple[str, str]]:
    return [(i["sensor_id"], i["recorded_at"]) for i in body["items"]]


@pytest.mark.usefixtures("data")
async def test_per_sensor_readings_newest_first_grouped_by_instant(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/sensors/s1/readings", params=_params())

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == [
        {
            "sensor_id": "s1",
            "recorded_at": _at(2 * H),
            "metrics": {"humidity": 52.0, "pressure": 1010.0, "temperature": 12.0},
        },
        {"sensor_id": "s1", "recorded_at": _at(1 * H), "metrics": {"temperature": 11.0}},
        {
            "sensor_id": "s1",
            "recorded_at": _at(0 * H),
            "metrics": {"humidity": 50.0, "temperature": 10.0},
        },
    ]
    assert body["next_cursor"] is None
    assert body["query"] == {
        "sensor_ids": ["s1"],
        "metrics": "all",
        "from": _at(0 * H),
        "to": _at(3 * H),
        "limit": 100,
    }


@pytest.mark.usefixtures("data")
async def test_across_sensors_newest_first_and_half_open(api_client: AsyncClient) -> None:
    response = await api_client.get(ALL, params=_params())

    assert response.status_code == 200
    assert _keys(response.json()) == [
        ("s2", _at(2 * H)),
        ("s1", _at(2 * H)),
        ("s2", _at(1 * H)),
        ("s1", _at(1 * H)),
        ("s2", _at(0 * H)),
        ("s1", _at(0 * H)),
    ]
    assert response.json()["query"]["sensor_ids"] == "all"


@pytest.mark.usefixtures("data")
async def test_sensor_and_metric_filters(api_client: AsyncClient) -> None:
    response = await api_client.get(ALL, params=_params(sensor_ids="s2,s3", metrics="temperature"))

    assert response.status_code == 200
    body = response.json()
    assert [(i["sensor_id"], i["recorded_at"], i["metrics"]) for i in body["items"]] == [
        ("s2", _at(2 * H), {"temperature": 22.0}),
        ("s2", _at(0 * H), {"temperature": 20.0}),  # s2 at 1h had humidity only
    ]
    assert body["query"]["metrics"] == ["temperature"]


@pytest.mark.usefixtures("data")
async def test_empty_range_and_sensor_without_data(api_client: AsyncClient) -> None:
    empty = await api_client.get(ALL, params=_params(**{"from": _at(10 * H), "to": _at(11 * H)}))
    quiet = await api_client.get("/api/v1/sensors/quiet/readings", params=_params())

    for response in (empty, quiet):
        assert response.status_code == 200
        assert response.json()["items"] == []
        assert response.json()["next_cursor"] is None


@pytest.mark.usefixtures("data")
@pytest.mark.parametrize("limit", [1, 2, 4, 6])
async def test_walking_every_page_returns_each_instant_exactly_once(
    api_client: AsyncClient, limit: int
) -> None:
    expected = _keys((await api_client.get(ALL, params=_params())).json())
    seen: list[tuple[str, str]] = []
    cursor = None
    for _ in range(20):
        params = _params(limit=limit) | ({"cursor": cursor} if cursor else {})
        body = (await api_client.get(ALL, params=params)).json()
        assert len(body["items"]) <= limit
        seen += _keys(body)
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen == expected
    assert len(set(seen)) == len(seen)


@pytest.mark.usefixtures("data")
async def test_a_cursor_never_widens_the_query(api_client: AsyncClient) -> None:
    # A cursor taken from an all-sensors listing, replayed on a narrower query.
    first = (await api_client.get(ALL, params=_params(limit=1))).json()

    response = await api_client.get(
        "/api/v1/sensors/s1/readings", params=_params(cursor=first["next_cursor"])
    )

    assert {i["sensor_id"] for i in response.json()["items"]} == {"s1"}


@pytest.mark.usefixtures("data")
async def test_items_do_not_expose_internal_ids(api_client: AsyncClient) -> None:
    body = (await api_client.get(ALL, params=_params())).json()

    assert all(set(item) == {"sensor_id", "recorded_at", "metrics"} for item in body["items"])


async def test_unknown_sensor_is_404(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/sensors/ghost/readings", params=_params())

    assert response.status_code == 404
    assert response.json()["detail"] == "Sensor 'ghost' does not exist."


@pytest.mark.usefixtures("data")
async def test_unknown_sensor_ids_are_404_listing_them(api_client: AsyncClient) -> None:
    response = await api_client.get(ALL, params=_params(sensor_ids="s1,zz-top,ghost"))

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown sensor ids: ghost, zz-top."


# --- SQL: one grouped, ordered, index-backed query per page -----------------------------------


@pytest.fixture
def statements(connection: AsyncConnection) -> Iterator[list[tuple[str, Any]]]:
    seen: list[tuple[str, Any]] = []

    def _record(_c: object, _cur: object, statement: str, parameters: Any, *_a: object) -> None:
        seen.append((statement, parameters))

    event.listen(connection.sync_engine, "before_cursor_execute", _record)
    yield seen
    event.remove(connection.sync_engine, "before_cursor_execute", _record)


@pytest.fixture
async def bulk(connection: AsyncConnection) -> None:
    """~23k readings (30 sensors, two metrics, hourly for 16 days) plus fresh statistics, so
    the planner chooses plans as it would on a real table instead of on a handful of rows."""
    await connection.exec_driver_sql(
        "INSERT INTO sensors (id, name) SELECT 'bulk-' || i, 'bulk' FROM generate_series(1, 30) i"
    )
    await connection.exec_driver_sql(
        "INSERT INTO readings (sensor_id, metric, value, recorded_at) "
        "SELECT 'bulk-' || i, m, 1.0, timestamptz '2026-11-16T00:00:00Z' + h * interval '1 hour' "
        "FROM generate_series(1, 30) i, generate_series(0, 383) h, "
        "unnest(array['temperature', 'humidity']) m"
    )
    await connection.exec_driver_sql("ANALYZE readings")


async def _analyze(connection: AsyncConnection, statement: str, parameters: Any) -> str:
    result = await connection.exec_driver_sql("EXPLAIN ANALYZE " + statement, parameters)
    return "\n".join(row[0] for row in result.all())


def _index_rows_read(plan: str) -> int:
    """Total rows the readings index scans returned (rows per loop x loops)."""
    total = 0
    for line in plan.splitlines():
        if "Index Scan" in line and "readings" in line:
            match = re.search(r"actual time=\S+ rows=(\d+)(?:\.\d+)? loops=(\d+)", line)
            assert match, line
            total += int(match.group(1)) * int(match.group(2))
    return total


@pytest.mark.usefixtures("bulk")
@pytest.mark.parametrize(
    ("url", "extra", "pairs"),
    [
        ("/api/v1/sensors/bulk-7/readings", {}, 1 * 5),
        (ALL, {}, 30 * 5),
        # Selective: 30 sensors, but only one of the two metrics they report. Before #43's
        # review fix this read every row in the range before filling a page.
        (ALL, {"metrics": "temperature"}, 30 * 1),
        (ALL, {"sensor_ids": "bulk-1,bulk-2", "metrics": "precipitation"}, 2 * 1),  # no data
    ],
)
async def test_a_page_reads_at_most_limit_plus_one_rows_per_sensor_and_metric(
    *,
    api_client: AsyncClient,
    connection: AsyncConnection,
    statements: list[tuple[str, Any]],
    url: str,
    extra: dict[str, str],
    pairs: int,
) -> None:
    # The widest allowed range over ~23k rows: a scan of the range would read thousands.
    params: dict[str, Any] = {"from": "2026-11-16T00:00:00Z", "to": "2026-12-02T00:00:00Z"}
    params |= {"limit": 10, **extra}
    first = (await api_client.get(url, params=params)).json()
    statements.clear()

    if first["next_cursor"]:  # measure a deeper page where there is one
        params["cursor"] = first["next_cursor"]
    await api_client.get(url, params=params)

    pages = [(s, p) for s, p in statements if "FROM unnest" in s and "readings" in s]
    assert len(pages) == 1
    plan = await _analyze(connection, *pages[0])
    assert "Seq Scan on readings" not in plan, plan
    assert "uq_readings_sensor_id_metric_recorded_at" in plan, plan
    assert _index_rows_read(plan) <= pairs * (10 + 1), plan


async def test_all_sensors_is_capped_like_stats(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sensors_service, "MAX_ALL_SENSORS", 2)
    for sensor_id in ("c1", "c2", "c3"):
        await api_client.post("/api/v1/sensors", json={"id": sensor_id, "name": sensor_id})

    capped = await api_client.get(ALL, params=_params())
    explicit = await api_client.get(ALL, params=_params(sensor_ids="c1,c2,c3"))

    assert capped.status_code == 422
    assert capped.json()["errors"][0]["loc"] == ["query", "sensor_ids"]
    assert explicit.status_code == 200
