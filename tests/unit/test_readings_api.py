"""Reading endpoint: everything here is rejected before any database access."""

import pytest
from fastapi.testclient import TestClient

URL = "/api/v1/sensors/roof-01/readings"


def test_invalid_reading_is_422_problem(client: TestClient) -> None:
    response = client.post(URL, json={"metrics": {"temperature": 99, "mood": 1}})

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    locs = sorted(tuple(e["loc"]) for e in response.json()["errors"])
    assert locs == [("body", "metrics", "mood"), ("body", "metrics", "temperature")]


@pytest.mark.parametrize("sensor_id", ["bad%20id", "x" * 65])
def test_malformed_sensor_id_is_422(client: TestClient, sensor_id: str) -> None:
    response = client.post(
        f"/api/v1/sensors/{sensor_id}/readings", json={"metrics": {"humidity": 1}}
    )

    assert response.status_code == 422
    assert ["path", "sensor_id"] in [e["loc"] for e in response.json()["errors"]]


def test_openapi_publishes_metric_bounds_and_units(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    temperature = schemas["MetricValues"]["properties"]["temperature"]
    bounds = next(o for o in temperature["anyOf"] if o.get("type") == "number")
    assert (bounds["minimum"], bounds["maximum"]) == (-90, 60)
    assert "°C" in temperature["description"]


def test_valid_recorded_at_passes_request_validation(client: TestClient) -> None:
    # Regression: strict mode rejected ISO strings on FastAPI's (Python-object) path.
    response = client.post(
        URL, json={"recorded_at": "2026-12-01T12:00:00+00:00", "metrics": {"mood": 1}}
    )

    assert [e["loc"] for e in response.json()["errors"]] == [["body", "metrics", "mood"]]


def test_overflowing_recorded_at_is_422_not_500(client: TestClient) -> None:
    response = client.post(
        URL, json={"recorded_at": "9999-12-31T23:59:59-01:00", "metrics": {"humidity": 50}}
    )

    assert response.status_code == 422
