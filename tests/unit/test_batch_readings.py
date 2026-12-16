"""Batch submissions: validation (FR2b) and in-batch de-duplication (FR3)."""

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from weather_api.api.schemas import MAX_BATCH_SIZE, ReadingBatchCreate
from weather_api.domain.metrics import MetricName
from weather_api.domain.readings import ReadingValues, flatten_last_wins

T0 = datetime(2026, 12, 1, 12, tzinfo=UTC)
URL = "/api/v1/sensors/roof-01/readings:batch"


def _item(minutes: int = 0, **metrics: float) -> dict[str, Any]:
    return {
        "recorded_at": (T0 + timedelta(minutes=minutes)).isoformat(),
        "metrics": metrics or {"humidity": 50.0},
    }


def _errors(payload: dict[str, Any]) -> list[dict[str, Any]]:
    with pytest.raises(ValidationError) as excinfo:
        ReadingBatchCreate.model_validate(json.loads(json.dumps(payload)))
    return [dict(e) for e in excinfo.value.errors()]


# --- schema -------------------------------------------------------------------------------------


def test_batch_size_limits() -> None:
    assert MAX_BATCH_SIZE == 500
    full = {"readings": [_item(i) for i in range(MAX_BATCH_SIZE)]}

    assert len(ReadingBatchCreate.model_validate(full).readings) == MAX_BATCH_SIZE
    assert _errors({"readings": [*full["readings"], _item(999)]})[0]["loc"] == ("readings",)
    assert _errors({"readings": []})[0]["loc"] == ("readings",)


def test_recorded_at_is_required_per_item() -> None:
    errors = _errors({"readings": [_item(), {"metrics": {"humidity": 1}}]})

    assert [e["loc"] for e in errors] == [("readings", 1, "recorded_at")]


def test_invalid_item_is_named_by_index() -> None:
    errors = _errors({"readings": [_item(0), _item(1), _item(2, temperature=99)]})

    assert [e["loc"] for e in errors] == [("readings", 2, "metrics", "temperature")]


def test_items_share_single_reading_rules() -> None:
    future = datetime.now(UTC) + timedelta(hours=1)
    payload = {
        "readings": [
            {"recorded_at": future.isoformat(), "metrics": {"humidity": 1}},
            {"recorded_at": "1765879200", "metrics": {"humidity": 1}},
            {"recorded_at": T0.isoformat(), "metrics": {}},
            {"recorded_at": T0.isoformat(), "metrics": {"humidity": 1}, "x": 1},
        ]
    }

    locs = {e["loc"][:2] for e in _errors(payload)}

    assert locs == {("readings", 0), ("readings", 1), ("readings", 2), ("readings", 3)}


def test_recorded_at_normalised_to_utc_per_item() -> None:
    plus_one = T0.astimezone(timezone(timedelta(hours=1))).isoformat()

    batch = ReadingBatchCreate.model_validate(
        {"readings": [{"recorded_at": plus_one, "metrics": {"humidity": 1}}]}
    )

    assert batch.readings[0].recorded_at == T0
    assert batch.readings[0].recorded_at.utcoffset() == timedelta(0)


def test_worst_case_batch_fits_postgres_bind_parameter_limit() -> None:
    # asyncpg allows 32767 bind parameters per statement; each row binds 4 values.
    assert MAX_BATCH_SIZE * len(MetricName) * 4 < 32_767


# --- de-duplication -------------------------------------------------------------------------------


def test_flatten_produces_one_value_per_metric_and_instant() -> None:
    items = [
        ReadingValues(T0, {MetricName.TEMPERATURE: 1.0, MetricName.HUMIDITY: 50.0}),
        ReadingValues(T0 + timedelta(minutes=1), {MetricName.TEMPERATURE: 2.0}),
    ]

    assert flatten_last_wins(items) == {
        (MetricName.TEMPERATURE, T0): 1.0,
        (MetricName.HUMIDITY, T0): 50.0,
        (MetricName.TEMPERATURE, T0 + timedelta(minutes=1)): 2.0,
    }


def test_duplicates_in_batch_last_one_wins() -> None:
    items = [
        ReadingValues(T0, {MetricName.TEMPERATURE: 1.0, MetricName.HUMIDITY: 50.0}),
        ReadingValues(T0, {MetricName.TEMPERATURE: 3.0}),
    ]

    # The later item overrides only the metric it repeats.
    assert flatten_last_wins(items) == {
        (MetricName.TEMPERATURE, T0): 3.0,
        (MetricName.HUMIDITY, T0): 50.0,
    }


# --- API boundary (no database reachable) --------------------------------------------------------


def test_batch_validation_error_is_problem_json_with_index(client: TestClient) -> None:
    response = client.post(URL, json={"readings": [_item(0), _item(1, humidity=101)]})

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["errors"][0]["loc"] == ["body", "readings", 1, "metrics", "humidity"]


def test_oversized_batch_is_rejected_before_database(client: TestClient) -> None:
    response = client.post(URL, json={"readings": [_item(i) for i in range(MAX_BATCH_SIZE + 1)]})

    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["body", "readings"]


def test_batch_requires_ingest_scope(anon_client: TestClient) -> None:
    assert anon_client.post(URL, json={"readings": [_item()]}).status_code == 401
