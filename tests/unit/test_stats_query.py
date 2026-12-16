"""Statistics query parameters (FR4, FR5): parsing and range rules."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from weather_api.api.schemas import MAX_QUERY_METRICS, MAX_QUERY_SENSORS, StatsQuery
from weather_api.domain.metrics import MetricName
from weather_api.domain.stats import Statistic
from weather_api.services.stats import MAX_ALL_SENSORS

TO = datetime(2026, 12, 8, tzinfo=UTC)
WEEK_AGO = TO - timedelta(days=7)
URL = "/api/v1/metrics/stats"


def _q(**overrides: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        "sensor_ids": "s1",
        "metrics": "temperature",
        "from": WEEK_AGO.isoformat(),
        "to": TO.isoformat(),
    }
    params.update(overrides)
    return {k: v for k, v in params.items() if v is not None}


def _parse(**overrides: Any) -> StatsQuery:
    return StatsQuery.model_validate(_q(**overrides))


def _errors(**overrides: Any) -> list[dict[str, Any]]:
    with pytest.raises(ValidationError) as excinfo:
        _parse(**overrides)
    return [dict(e) for e in excinfo.value.errors()]


# --- lists ---------------------------------------------------------------------------------------


def test_parses_the_brief_example() -> None:
    # "average temperature and humidity for sensor 1 in the last week"
    q = _parse(sensor_ids="1", metrics="temperature,humidity")

    assert q.sensor_ids == ["1"]
    assert q.metrics == [MetricName.TEMPERATURE, MetricName.HUMIDITY]
    assert q.statistic is Statistic.AVG
    assert (q.from_, q.to) == (WEEK_AGO, TO)


def test_lists_accept_commas_and_repeats_and_drop_duplicates() -> None:
    q = _parse(sensor_ids=["s2,s1", "s2"], metrics=" humidity , temperature,humidity")

    assert q.sensor_ids == ["s2", "s1"]
    assert q.metrics == [MetricName.HUMIDITY, MetricName.TEMPERATURE]


@pytest.mark.parametrize("statistic", list(Statistic))
def test_every_statistic_is_accepted(statistic: Statistic) -> None:
    assert _parse(statistic=statistic.value).statistic is statistic


@pytest.mark.parametrize(
    ("overrides", "loc"),
    [
        ({"metrics": None}, ("metrics",)),
        ({"sensor_ids": "s1,,s2"}, ("sensor_ids", 1)),
        ({"sensor_ids": "bad id"}, ("sensor_ids", 0)),
        ({"metrics": "temperature,mood"}, ("metrics", 1)),
        ({"statistic": "median"}, ("statistic",)),
        ({"sensor_ids": ",".join(f"s{i}" for i in range(MAX_QUERY_SENSORS + 1))}, ("sensor_ids",)),
        ({"metrics": ",".join(["humidity"] * (MAX_QUERY_METRICS + 1))}, ("metrics",)),
        ({"extra": "1"}, ("extra",)),
    ],
)
def test_invalid_parameters_are_rejected(overrides: dict[str, Any], loc: tuple[Any, ...]) -> None:
    assert _errors(**overrides)[0]["loc"] == loc


def test_list_limits() -> None:
    assert MAX_QUERY_SENSORS == 50
    assert MAX_QUERY_METRICS == 10
    ids = ",".join(f"s{i}" for i in range(MAX_QUERY_SENSORS))
    assert _parse(sensor_ids=ids).sensor_ids == [f"s{i}" for i in range(MAX_QUERY_SENSORS)]


# --- date range ----------------------------------------------------------------------------------


@pytest.mark.parametrize("span", [timedelta(days=1), timedelta(days=31), timedelta(days=7)])
def test_range_bounds_are_inclusive(span: timedelta) -> None:
    q = _parse(**{"from": (TO - span).isoformat()})

    assert q.to is not None
    assert q.from_ is not None
    assert q.to - q.from_ == span


@pytest.mark.parametrize(
    "span", [timedelta(days=1) - timedelta(seconds=1), timedelta(days=31, seconds=1)]
)
def test_range_outside_one_day_to_31_days_is_rejected(span: timedelta) -> None:
    errors = _errors(**{"from": (TO - span).isoformat()})

    assert "between 1 day and 31 days" in errors[0]["msg"]


def test_from_after_to_is_rejected() -> None:
    assert _errors(**{"from": TO.isoformat(), "to": WEEK_AGO.isoformat()})


@pytest.mark.parametrize("missing", ["from", "to"])
def test_only_one_bound_is_rejected(missing: str) -> None:
    errors = _errors(**{missing: None})

    assert "both" in errors[0]["msg"]


def test_no_range_is_rejected_until_latest_mode_exists() -> None:
    # Issue #11 turns "neither given" into "latest data"; until then it is an error.
    errors = _errors(**{"from": None, "to": None})

    assert "from" in errors[0]["msg"]
    assert "to" in errors[0]["msg"]


def test_calendar_ranges_ending_in_the_future_are_allowed() -> None:
    # "Today" and "this month" as half-open calendar ranges end in the future; that's fine
    # for a query (it finds the data so far). Changed after code review on #32.
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = today + timedelta(days=1)

    q = _parse(**{"from": today.isoformat(), "to": tomorrow.isoformat()})

    assert (q.from_, q.to) == (today, tomorrow)


def test_far_future_ranges_are_allowed_but_still_bounded() -> None:
    start = datetime(2030, 1, 1, tzinfo=UTC)

    assert _parse(**{"from": start.isoformat(), "to": (start + timedelta(days=31)).isoformat()})
    assert _errors(**{"from": start.isoformat(), "to": (start + timedelta(days=32)).isoformat()})


def test_bounds_are_normalised_to_utc() -> None:
    q = _parse(**{"from": "2026-12-01T01:00:00+01:00", "to": "2026-12-08T01:00:00+01:00"})

    assert q.from_ == datetime(2026, 12, 1, tzinfo=UTC)
    assert q.to == TO


@pytest.mark.parametrize("raw", ["2026-12-01T00:00:00", "1764547200", "2026-12-01"])
def test_bounds_must_be_iso8601_with_offset(raw: str) -> None:
    assert _errors(**{"from": raw})[0]["loc"] == ("from",)


# --- API boundary (no database reachable) --------------------------------------------------------


def test_invalid_query_is_422_problem(client: TestClient) -> None:
    response = client.get(URL, params=_q(metrics="mood", statistic="median"))

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    locs = sorted(tuple(e["loc"]) for e in response.json()["errors"])
    assert locs == [("query", "metrics", 0), ("query", "statistic")]


def test_range_error_is_422_problem(client: TestClient) -> None:
    response = client.get(URL, params=_q(**{"from": (TO - timedelta(days=40)).isoformat()}))

    assert response.status_code == 422
    assert "between 1 day and 31 days" in response.json()["errors"][0]["msg"]


def test_stats_requires_read_scope(anon_client: TestClient) -> None:
    assert anon_client.get(URL, params=_q()).status_code == 401


def test_openapi_documents_query_parameters(client: TestClient) -> None:
    operation = client.get("/openapi.json").json()["paths"][URL]["get"]

    assert {p["name"] for p in operation["parameters"]} == {
        "sensor_ids",
        "metrics",
        "statistic",
        "from",
        "to",
    }
    assert {"200", "401", "404", "422"} <= set(operation["responses"])


# --- all sensors (#10) -------------------------------------------------------------------------


def test_sensor_ids_are_optional() -> None:
    assert _parse(sensor_ids=None).sensor_ids is None


def test_empty_sensor_ids_is_rejected_rather_than_meaning_all() -> None:
    # "?sensor_ids=" is almost certainly a client bug; only omission means "all sensors".
    assert _errors(sensor_ids="")[0]["loc"][0] == "sensor_ids"


def test_bound_descriptions_explain_plus_encoding(client: TestClient) -> None:
    params = client.get("/openapi.json").json()["paths"][URL]["get"]["parameters"]
    descriptions = {p["name"]: p.get("description", "") for p in params}

    assert "%2B" in descriptions["from"]
    assert "%2B" in descriptions["to"]


def test_all_sensors_cap_equals_explicit_list_cap() -> None:
    # One cost bound for the endpoint, however the sensors are chosen (review on #33).
    assert MAX_ALL_SENSORS == MAX_QUERY_SENSORS == 50
