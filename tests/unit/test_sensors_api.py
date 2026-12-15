"""Sensor endpoints: request validation happens before any database access.

The fixture's database is unreachable, so every case here must be rejected at the boundary.
"""

import pytest
from fastapi.testclient import TestClient


def test_create_rejects_invalid_body_with_problem_json(client: TestClient) -> None:
    response = client.post("/api/v1/sensors", json={"id": "bad id", "name": ""})

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    locs = sorted(tuple(e["loc"]) for e in response.json()["errors"])
    assert locs == [("body", "id"), ("body", "name")]


def test_create_requires_json_body(client: TestClient) -> None:
    assert client.post("/api/v1/sensors").status_code == 422


@pytest.mark.parametrize("sensor_id", ["has%20space", "x" * 65, "semi;colon"])
def test_get_rejects_malformed_id_before_database(client: TestClient, sensor_id: str) -> None:
    response = client.get(f"/api/v1/sensors/{sensor_id}")

    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["path", "sensor_id"]


@pytest.mark.parametrize(
    "params",
    [{"limit": "0"}, {"limit": "101"}, {"offset": "-1"}, {"offset": "10001"}, {"limit": "ten"}],
)
def test_list_rejects_out_of_bounds_pagination(client: TestClient, params: dict[str, str]) -> None:
    response = client.get("/api/v1/sensors", params=params)

    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"][0] == "query"


def test_openapi_documents_sensor_routes(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert set(paths["/api/v1/sensors"]) == {"get", "post"}
    assert set(paths["/api/v1/sensors/{sensor_id}"]) == {"get"}
    create_responses = paths["/api/v1/sensors"]["post"]["responses"]
    assert {"201", "409", "422"} <= set(create_responses)
