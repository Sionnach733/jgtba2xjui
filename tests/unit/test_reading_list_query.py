"""Listing readings (#42, FR9): query parameters, the keyset cursor and auth."""

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.conftest import INGEST_KEY, READ_KEY
from weather_api.api.schemas import (
    DEFAULT_READINGS_PAGE,
    MAX_QUERY_METRICS,
    MAX_QUERY_SENSORS,
    MAX_READINGS_PAGE,
    ReadingListQuery,
    encode_cursor,
)
from weather_api.domain.metrics import MetricName
from weather_api.domain.readings import Position
from weather_api.security.api_keys import API_KEY_HEADER

TO = datetime(2026, 12, 8, tzinfo=UTC)
FROM = TO - timedelta(hours=6)
URLS = ["/api/v1/readings", "/api/v1/sensors/s1/readings"]


def _q(**overrides: Any) -> dict[str, Any]:
    params: dict[str, Any] = {"from": FROM.isoformat(), "to": TO.isoformat()}
    params.update(overrides)
    return {k: v for k, v in params.items() if v is not None}


def test_defaults_every_metric_every_sensor_first_page() -> None:
    q = ReadingListQuery.model_validate(_q())

    assert (q.sensor_ids, q.metrics, q.cursor) == (None, None, None)
    assert q.limit == DEFAULT_READINGS_PAGE
    assert (q.from_, q.to) == (FROM, TO)


def test_filters_accept_commas_and_deduplicate() -> None:
    q = ReadingListQuery.model_validate(
        _q(sensor_ids="s1, s2,s1", metrics="humidity,temperature,humidity")
    )

    assert q.sensor_ids == ["s1", "s2"]
    assert q.metrics == [MetricName.HUMIDITY, MetricName.TEMPERATURE]


def test_bounds_are_normalised_to_utc() -> None:
    q = ReadingListQuery.model_validate(_q(**{"from": "2026-12-08T01:00:00+02:00"}))

    assert q.from_ == datetime(2026, 12, 7, 23, tzinfo=UTC)


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"from": None}, "from"),
        ({"to": None}, "to"),
        ({"from": TO.isoformat()}, "more than 0"),  # empty range
        ({"from": (TO + timedelta(hours=1)).isoformat()}, "more than 0"),  # backwards
        ({"from": (TO - timedelta(days=31, seconds=1)).isoformat()}, "31 days"),
        ({"from": "2026-12-08T00:00:00"}, "timezone"),  # naive
        ({"limit": "0"}, "limit"),
        ({"limit": str(MAX_READINGS_PAGE + 1)}, "limit"),
        ({"metrics": "mood"}, "metrics"),
        ({"metrics": ",".join(["temperature"] * (MAX_QUERY_METRICS + 1))}, "metrics"),
        ({"sensor_ids": ",".join(f"s{i}" for i in range(MAX_QUERY_SENSORS + 1))}, "sensor_ids"),
        ({"sensor_ids": "bad id"}, "sensor_ids"),
        ({"unknown": "x"}, "unknown"),
    ],
)
def test_invalid_queries_are_rejected(overrides: dict[str, Any], fragment: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        ReadingListQuery.model_validate(_q(**overrides))

    assert fragment in str(excinfo.value)


def test_a_full_31_day_range_is_allowed() -> None:
    q = ReadingListQuery.model_validate(_q(**{"from": (TO - timedelta(days=31)).isoformat()}))

    assert q.to - q.from_ == timedelta(days=31)


# --- cursor -----------------------------------------------------------------------------------


def test_cursor_round_trips_to_a_position() -> None:
    position = Position(
        recorded_at=datetime(2026, 12, 7, 23, 0, 0, 123456, tzinfo=UTC), sensor_id="s-1"
    )

    q = ReadingListQuery.model_validate(_q(cursor=encode_cursor(position)))

    assert q.cursor == position


def test_cursor_is_opaque_url_safe_text() -> None:
    token = encode_cursor(Position(recorded_at=TO, sensor_id="s1"))

    assert token.replace("-", "").replace("_", "").isalnum()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.mark.parametrize(
    "cursor",
    [
        "not base64!",
        _b64(b"not json"),
        _b64(json.dumps(["2026-12-08T00:00:00+00:00", "s1"]).encode()),
        _b64(json.dumps({"at": "2026-12-08T00:00:00+00:00"}).encode()),  # no sensor
        _b64(json.dumps({"at": "yesterday", "sensor_id": "s1"}).encode()),
        _b64(json.dumps({"at": "2026-12-08T00:00:00", "sensor_id": "s1"}).encode()),  # naive
        _b64(json.dumps({"at": "2026-12-08T00:00:00Z", "sensor_id": "bad id"}).encode()),
        _b64(json.dumps({"at": "2026-12-08T00:00:00Z", "sensor_id": "s1", "x": 1}).encode()),
        _b64(json.dumps({"at": 1765152000, "sensor_id": "s1"}).encode()),  # epoch number
        "A" * 1000,  # too long to be ours
    ],
)
def test_malformed_or_tampered_cursor_is_rejected_without_echoing_it(cursor: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        ReadingListQuery.model_validate(_q(cursor=cursor))

    errors = excinfo.value.errors()
    assert [e["loc"] for e in errors] == [("cursor",)]
    assert errors[0]["msg"] == "Value error, invalid cursor"


# --- through the app (no database needed: these fail before any query) ------------------------


@pytest.mark.parametrize("url", URLS)
def test_listing_needs_a_key(anon_client: TestClient, url: str) -> None:
    assert anon_client.get(url, params=_q()).status_code == 401


@pytest.mark.parametrize("url", URLS)
def test_listing_needs_the_read_scope(anon_client: TestClient, url: str) -> None:
    response = anon_client.get(url, params=_q(), headers={API_KEY_HEADER: INGEST_KEY})

    assert response.status_code == 403


@pytest.mark.parametrize("url", URLS)
def test_bad_cursor_is_422_problem_json(anon_client: TestClient, url: str) -> None:
    response = anon_client.get(url, params=_q(cursor="%%%"), headers={API_KEY_HEADER: READ_KEY})

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["errors"] == [
        {"loc": ["query", "cursor"], "msg": "Value error, invalid cursor"}
    ]
    assert "%%%" not in response.text


def test_per_sensor_listing_does_not_take_sensor_ids(client: TestClient) -> None:
    response = client.get(URLS[1], params=_q(sensor_ids="s2"))

    assert response.status_code == 422
