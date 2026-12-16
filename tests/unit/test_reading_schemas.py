"""Validation of reading submissions (FR2, FR7)."""

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from weather_api.api.schemas import MetricValues, ReadingCreate
from weather_api.domain.metrics import METRICS, MetricName


def _parse(payload: dict[str, Any]) -> ReadingCreate:
    # FastAPI parses JSON first, then validates Python objects; strict mode behaves
    # differently on that path than on model_validate_json, so test the same path.
    return ReadingCreate.model_validate(json.loads(json.dumps(payload)))


def _errors(payload: dict[str, Any] | str) -> list[dict[str, Any]]:
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    with pytest.raises(ValidationError) as excinfo:
        ReadingCreate.model_validate(json.loads(raw))
    return [dict(e) for e in excinfo.value.errors()]


# --- registry is the single source of truth --------------------------------------------------


def test_metric_values_has_exactly_one_field_per_registered_metric() -> None:
    assert set(MetricValues.model_fields) == {m.value for m in MetricName}
    assert set(METRICS) == set(MetricName)


def test_registry_bounds_match_the_requirements() -> None:
    expected = {
        "temperature": (-90, 60),
        "humidity": (0, 100),
        "wind_speed": (0, 120),
        "pressure": (850, 1100),
        "precipitation": (0, 500),
    }
    assert {m.value: (s.min, s.max) for m, s in METRICS.items()} == expected


# --- bounds: exact boundary values ------------------------------------------------------------


@pytest.mark.parametrize("metric", list(MetricName))
def test_boundary_values_are_accepted(metric: MetricName) -> None:
    spec = METRICS[metric]
    for value in (spec.min, spec.max):
        parsed = _parse({"metrics": {metric.value: value}})
        assert parsed.metrics.as_dict() == {metric: value}


@pytest.mark.parametrize("metric", list(MetricName))
def test_values_just_outside_bounds_are_rejected(metric: MetricName) -> None:
    spec = METRICS[metric]
    for value in (spec.min - 0.001, spec.max + 0.001):
        errors = _errors({"metrics": {metric.value: value}})
        assert [e["loc"] for e in errors] == [("metrics", metric.value)]
        assert errors[0]["type"] in {"greater_than_equal", "less_than_equal"}


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_values_are_rejected(raw: str) -> None:
    errors = _errors(f'{{"metrics": {{"temperature": {raw}}}}}')

    assert errors[0]["loc"] == ("metrics", "temperature")


@pytest.mark.parametrize("value", ["21.5", True, None, [21.5]])
def test_non_numeric_values_are_rejected(value: object) -> None:
    errors = _errors({"metrics": {"temperature": value}})

    assert errors[0]["loc"][:2] == ("metrics", "temperature") or errors[0]["loc"] == ("metrics",)


def test_integers_are_accepted_as_numbers() -> None:
    assert _parse({"metrics": {"humidity": 55}}).metrics.as_dict() == {MetricName.HUMIDITY: 55.0}


# --- metric set -----------------------------------------------------------------------------


def test_unknown_metric_is_rejected() -> None:
    errors = _errors({"metrics": {"temperature": 20, "mood": 3}})

    assert [(e["loc"], e["type"]) for e in errors] == [(("metrics", "mood"), "extra_forbidden")]


def test_empty_metrics_is_rejected() -> None:
    errors = _errors({"metrics": {}})

    assert errors[0]["loc"] == ("metrics",)
    assert "at least one metric" in errors[0]["msg"]


def test_metrics_is_required() -> None:
    assert _errors({})[0]["loc"] == ("metrics",)


def test_all_metrics_at_once() -> None:
    values = {m.value: METRICS[m].min for m in MetricName}

    assert len(_parse({"metrics": values}).metrics.as_dict()) == len(MetricName)


def test_unknown_top_level_field_is_rejected() -> None:
    assert _errors({"metrics": {"humidity": 50}, "sensor": "x"})[0]["type"] == "extra_forbidden"


# --- recorded_at -------------------------------------------------------------------------------


def test_recorded_at_is_optional() -> None:
    assert _parse({"metrics": {"humidity": 50}}).recorded_at is None


def test_recorded_at_is_normalised_to_utc() -> None:
    parsed = _parse({"recorded_at": "2026-12-01T13:00:00+01:00", "metrics": {"humidity": 50}})

    assert parsed.recorded_at == datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert parsed.recorded_at.utcoffset() == timedelta(0)


@pytest.mark.parametrize("raw", ["2026-12-01T12:00:00", 1765879200, "yesterday"])
def test_recorded_at_must_be_timezone_aware_iso8601(raw: object) -> None:
    errors = _errors({"recorded_at": raw, "metrics": {"humidity": 50}})

    assert errors[0]["loc"] == ("recorded_at",)


def test_recorded_at_slightly_in_the_future_is_tolerated() -> None:
    soon = datetime.now(UTC) + timedelta(minutes=4)

    assert _parse({"recorded_at": soon.isoformat(), "metrics": {"humidity": 50}}).recorded_at


def test_recorded_at_more_than_five_minutes_ahead_is_rejected() -> None:
    later = datetime.now(timezone(timedelta(hours=-5))) + timedelta(minutes=6)

    errors = _errors({"recorded_at": later.isoformat(), "metrics": {"humidity": 50}})

    assert errors[0]["loc"] == ("recorded_at",)
    assert "future" in errors[0]["msg"]


# --- code review on #28: recorded_at edge cases ----------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "1765879200",  # epoch seconds as a string
        "1765879200000",  # epoch milliseconds as a string
        "20261216T120000Z",  # ISO 8601 basic format
        "2026-12-16",  # date only
        "2026-12-16 12:00:00+00:00",  # space separator
    ],
)
def test_recorded_at_requires_iso8601_extended_datetime(raw: str) -> None:
    errors = _errors({"recorded_at": raw, "metrics": {"humidity": 50}})

    assert errors[0]["loc"] == ("recorded_at",)


@pytest.mark.parametrize(
    "raw",
    ["9999-12-31T23:59:59-01:00", "0001-01-01T00:00:00+01:00", "1999-12-31T23:59:59Z"],
)
def test_out_of_range_recorded_at_is_a_validation_error(raw: str) -> None:
    errors = _errors({"recorded_at": raw, "metrics": {"humidity": 50}})

    assert errors[0]["loc"] == ("recorded_at",)


def test_earliest_plausible_recorded_at_is_accepted() -> None:
    parsed = _parse({"recorded_at": "2000-01-01T00:00:00Z", "metrics": {"humidity": 50}})

    assert parsed.recorded_at == datetime(2000, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("raw", ["2026-12-01T12:00:00.123456Z", "2026-12-01T12:00Z"])
def test_common_iso8601_variants_are_accepted(raw: str) -> None:
    assert _parse({"recorded_at": raw, "metrics": {"humidity": 50}}).recorded_at
