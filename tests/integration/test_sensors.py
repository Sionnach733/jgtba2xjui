"""Sensor registration against a real database (FR1)."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ROOF = {"id": "roof-01", "name": "Roof", "latitude": 53.27, "longitude": -9.05}


async def test_create_sensor_returns_201_location_and_body(api_client: AsyncClient) -> None:
    response = await api_client.post("/api/v1/sensors", json=ROOF)

    assert response.status_code == 201
    assert response.headers["location"] == "/api/v1/sensors/roof-01"
    body = response.json()
    created_at = datetime.fromisoformat(body.pop("created_at"))
    assert body == ROOF
    assert created_at.tzinfo is not None
    assert abs(datetime.now(UTC) - created_at) < timedelta(minutes=1)


async def test_create_without_coordinates(api_client: AsyncClient) -> None:
    response = await api_client.post("/api/v1/sensors", json={"id": "shed", "name": "Shed"})

    assert response.status_code == 201
    assert response.json()["latitude"] is None


async def test_duplicate_id_is_409_problem(api_client: AsyncClient) -> None:
    await api_client.post("/api/v1/sensors", json=ROOF)

    response = await api_client.post("/api/v1/sensors", json={**ROOF, "name": "Other"})

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["type"] == "urn:weather-api:problem:conflict"
    assert body["detail"] == "A sensor with id 'roof-01' already exists."
    # The original registration is untouched.
    assert (await api_client.get("/api/v1/sensors/roof-01")).json()["name"] == "Roof"


async def test_get_sensor(api_client: AsyncClient) -> None:
    created = (await api_client.post("/api/v1/sensors", json=ROOF)).json()

    response = await api_client.get("/api/v1/sensors/roof-01")

    assert response.status_code == 200
    assert response.json() == created


async def test_get_unknown_sensor_is_404_problem(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/sensors/nope")

    assert response.status_code == 404
    body = response.json()
    assert body["type"] == "urn:weather-api:problem:not-found"
    assert body["detail"] == "Sensor 'nope' does not exist."


async def test_list_is_ordered_by_id_and_paginated(api_client: AsyncClient) -> None:
    for sensor_id in ["c", "a", "e", "b", "d"]:
        await api_client.post("/api/v1/sensors", json={"id": sensor_id, "name": sensor_id})

    first = (await api_client.get("/api/v1/sensors", params={"limit": 2})).json()
    second = (await api_client.get("/api/v1/sensors", params={"limit": 2, "offset": 2})).json()
    last = (await api_client.get("/api/v1/sensors", params={"limit": 2, "offset": 4})).json()
    beyond = (await api_client.get("/api/v1/sensors", params={"offset": 99})).json()

    assert [s["id"] for s in first["items"]] == ["a", "b"]
    assert (first["limit"], first["offset"]) == (2, 0)
    assert [s["id"] for s in second["items"]] == ["c", "d"]
    assert [s["id"] for s in last["items"]] == ["e"]
    assert beyond["items"] == []


async def test_list_defaults(api_client: AsyncClient) -> None:
    body = (await api_client.get("/api/v1/sensors")).json()

    assert body == {"items": [], "limit": 50, "offset": 0}
