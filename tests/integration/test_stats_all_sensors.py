"""Statistics for every sensor when sensor_ids is omitted (#10, FR4)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient

from weather_api.services import sensors as sensors_service

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

URL = "/api/v1/metrics/stats"
T0 = datetime(2026, 12, 1, tzinfo=UTC)
PARAMS: dict[str, Any] = {
    "metrics": "temperature",
    "statistic": "max",
    "from": T0.isoformat(),
    "to": (T0 + timedelta(days=1)).isoformat(),
}


async def _register(api_client: AsyncClient, *sensor_ids: str) -> None:
    for sensor_id in sensor_ids:
        response = await api_client.post(
            "/api/v1/sensors", json={"id": sensor_id, "name": sensor_id}
        )
        assert response.status_code == 201


async def _reading(api_client: AsyncClient, sensor_id: str, value: float) -> None:
    response = await api_client.post(
        f"/api/v1/sensors/{sensor_id}/readings",
        json={"recorded_at": T0.isoformat(), "metrics": {"temperature": value}},
    )
    assert response.status_code == 201


async def test_omitting_sensor_ids_covers_every_sensor_ordered_by_id(
    api_client: AsyncClient,
) -> None:
    await _register(api_client, "charlie", "alpha", "bravo")
    await _reading(api_client, "charlie", 3.0)
    await _reading(api_client, "alpha", 1.0)

    response = await api_client.get(URL, params=PARAMS)

    assert response.status_code == 200
    body = response.json()
    assert body["query"]["sensor_ids"] == "all"
    assert [(r["sensor_id"], r["metrics"]["temperature"]) for r in body["results"]] == [
        ("alpha", {"statistic": "max", "value": 1.0, "count": 1}),
        ("bravo", {"statistic": "max", "value": None, "count": 0}),
        ("charlie", {"statistic": "max", "value": 3.0, "count": 1}),
    ]


async def test_no_registered_sensors_returns_empty_results(api_client: AsyncClient) -> None:
    response = await api_client.get(URL, params=PARAMS)

    assert response.status_code == 200
    assert response.json()["results"] == []


async def test_too_many_sensors_is_422_suggesting_a_filter(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sensors_service, "MAX_ALL_SENSORS", 2)
    await _register(api_client, "s1", "s2", "s3")

    response = await api_client.get(URL, params=PARAMS)

    assert response.status_code == 422
    body = response.json()
    assert body["detail"] == "More than 2 sensors are registered; pass sensor_ids to filter."
    assert body["errors"][0]["loc"] == ["query", "sensor_ids"]


async def test_exactly_the_cap_is_allowed(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sensors_service, "MAX_ALL_SENSORS", 2)
    await _register(api_client, "s1", "s2")

    response = await api_client.get(URL, params=PARAMS)

    assert response.status_code == 200
    assert len(response.json()["results"]) == 2


async def test_explicit_sensor_ids_keep_request_order(api_client: AsyncClient) -> None:
    await _register(api_client, "alpha", "bravo")

    body = (await api_client.get(URL, params={**PARAMS, "sensor_ids": "bravo,alpha"})).json()

    assert body["query"]["sensor_ids"] == ["bravo", "alpha"]
    assert [r["sensor_id"] for r in body["results"]] == ["bravo", "alpha"]
