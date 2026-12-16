"""Validation rules for sensor registration (FR1)."""

import json
from typing import Any

import pytest
from pydantic import ValidationError

from weather_api.api.schemas import SensorCreate

VALID: dict[str, Any] = {"id": "roof-01", "name": "Roof", "latitude": 53.27, "longitude": -9.05}


def _parse(**overrides: Any) -> SensorCreate:
    payload = {**VALID, **overrides}
    # FastAPI parses JSON first, then validates Python objects: test the same path.
    return SensorCreate.model_validate(json.loads(json.dumps(payload)))


def _error_types(**overrides: Any) -> set[str]:
    with pytest.raises(ValidationError) as excinfo:
        _parse(**overrides)
    return {e["type"] for e in excinfo.value.errors()}


def test_valid_sensor() -> None:
    sensor = _parse()

    assert (sensor.id, sensor.name, sensor.latitude, sensor.longitude) == (
        "roof-01",
        "Roof",
        53.27,
        -9.05,
    )


def test_coordinates_are_optional() -> None:
    sensor = SensorCreate.model_validate({"id": "s1", "name": "Shed"})

    assert sensor.latitude is None
    assert sensor.longitude is None


@pytest.mark.parametrize("sensor_id", ["a", "A_b-9", "x" * 64])
def test_accepts_valid_ids(sensor_id: str) -> None:
    assert _parse(id=sensor_id).id == sensor_id


@pytest.mark.parametrize(
    "sensor_id",
    ["", "x" * 65, "has space", "slash/es", "dot.ted", "ünïcode", "semi;colon", "tab\there"],
)
def test_rejects_invalid_ids(sensor_id: str) -> None:
    assert _error_types(id=sensor_id) & {"string_pattern_mismatch", "string_too_long"}


def test_name_is_trimmed() -> None:
    assert _parse(name="  Roof  ").name == "Roof"


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_rejects_empty_or_long_names(name: str) -> None:
    assert _error_types(name=name)


@pytest.mark.parametrize(
    "name",
    [
        "bad\x00nul",
        "new\nline",
        "bell\x07",
        "del\x7f",
        "c1\x85nel",  # C1 control: NEXT LINE
        "c1\x9bcsi",  # C1 control: terminal escape introducer
        "line\u2028sep",  # LINE SEPARATOR
        "para\u2029sep",  # PARAGRAPH SEPARATOR
        "bidi\u202eoverride",  # RIGHT-TO-LEFT OVERRIDE
        "iso\u2066late",  # LEFT-TO-RIGHT ISOLATE
        "mark\u200fx",  # RIGHT-TO-LEFT MARK
    ],
)
def test_rejects_control_characters_in_name(name: str) -> None:
    # NUL would otherwise reach PostgreSQL, which rejects it in text columns (a 500).
    assert _error_types(name=name) == {"string_pattern_mismatch"}


def test_accepts_unicode_names() -> None:
    name = "Gaillimh \u2013 C\u00e9"  # en dash and accented letter
    assert _parse(name=name).name == name


@pytest.mark.parametrize(("lat", "lon"), [(-90, -180), (90, 180), (0, 0)])
def test_coordinate_bounds_inclusive(lat: float, lon: float) -> None:
    sensor = _parse(latitude=lat, longitude=lon)

    assert (sensor.latitude, sensor.longitude) == (lat, lon)


@pytest.mark.parametrize(
    ("field", "value"),
    [("latitude", 90.0001), ("latitude", -90.0001), ("longitude", 180.5), ("longitude", -181)],
)
def test_rejects_out_of_range_coordinates(field: str, value: float) -> None:
    assert _error_types(**{field: value}) & {"less_than_equal", "greater_than_equal"}


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity"])
def test_rejects_non_finite_coordinates(raw: str) -> None:
    # Python's json module accepts these non-standard tokens, so the API must reject them.
    with pytest.raises(ValidationError):
        SensorCreate.model_validate(json.loads(f'{{"id": "s1", "name": "n", "latitude": {raw}}}'))


@pytest.mark.parametrize("value", [True, "53.2", [1]])
def test_rejects_non_numeric_coordinates(value: object) -> None:
    assert _error_types(latitude=value) == {"float_type"}


def test_rejects_unknown_fields() -> None:
    assert _error_types(owner="me") == {"extra_forbidden"}


def test_rejects_non_string_id() -> None:
    assert _error_types(id=42) == {"string_type"}
