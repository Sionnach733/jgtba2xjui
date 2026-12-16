"""Request and response models for the public API.

Request models are strict (no type coercion: ``true`` or ``"53.2"`` is not a latitude) and
forbid unknown fields, so typos fail loudly instead of being silently ignored.
"""

from datetime import UTC, datetime
from typing import Annotated, Any, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from weather_api.domain.metrics import METRICS, MetricName
from weather_api.domain.readings import MAX_CLOCK_SKEW
from weather_api.domain.sensors import (
    LATITUDE_MAX,
    LATITUDE_MIN,
    LONGITUDE_MAX,
    LONGITUDE_MIN,
    SENSOR_ID_PATTERN,
    SENSOR_NAME_MAX_LEN,
    SENSOR_NAME_PATTERN,
)

SensorId = Annotated[
    str,
    StringConstraints(pattern=SENSOR_ID_PATTERN),
    Field(description="1-64 characters: letters, digits, '_' and '-'.", examples=["roof-01"]),
]
SensorName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=SENSOR_NAME_MAX_LEN,
        pattern=SENSOR_NAME_PATTERN,
    ),
    Field(description="Display name, 1-100 characters, no control characters.", examples=["Roof"]),
]
Latitude = Annotated[float, Field(ge=LATITUDE_MIN, le=LATITUDE_MAX, allow_inf_nan=False)]
Longitude = Annotated[float, Field(ge=LONGITUDE_MIN, le=LONGITUDE_MAX, allow_inf_nan=False)]


class SensorCreate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    id: SensorId
    name: SensorName
    latitude: Latitude | None = None
    longitude: Longitude | None = None


class SensorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    latitude: float | None
    longitude: float | None
    created_at: datetime


class SensorPage(BaseModel):
    items: list[SensorOut]
    limit: int
    offset: int


# --- readings ---------------------------------------------------------------------------------


def _metric_field(metric: MetricName) -> Any:
    spec = METRICS[metric]
    return Field(
        default=None,
        ge=spec.min,
        le=spec.max,
        allow_inf_nan=False,
        description=f"{spec.description} in {spec.unit}, {spec.min} to {spec.max}.",
    )


class MetricValues(BaseModel):
    """One optional field per registered metric, bounds taken from the registry.

    A typed object rather than a free-form map: unknown metrics are rejected
    (``extra="forbid"``), errors point at the exact metric, and the bounds and units are
    published in the OpenAPI schema. A unit test keeps the fields equal to the registry.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    temperature: float | None = _metric_field(MetricName.TEMPERATURE)
    humidity: float | None = _metric_field(MetricName.HUMIDITY)
    wind_speed: float | None = _metric_field(MetricName.WIND_SPEED)
    pressure: float | None = _metric_field(MetricName.PRESSURE)
    precipitation: float | None = _metric_field(MetricName.PRECIPITATION)

    @model_validator(mode="after")
    def _at_least_one_value_and_no_nulls(self) -> Self:
        if not self.model_fields_set:
            msg = "at least one metric is required"
            raise ValueError(msg)
        nulls = sorted(n for n in self.model_fields_set if getattr(self, n) is None)
        if nulls:
            msg = f"metric values must be numbers, not null: {', '.join(nulls)}"
            raise ValueError(msg)
        return self

    def as_dict(self) -> dict[MetricName, float]:
        """The submitted values, in registry order."""
        return {
            m: value
            for m in MetricName
            if m.value in self.model_fields_set and (value := getattr(self, m.value)) is not None
        }


def _iso8601_string_only(value: object) -> object:
    """Accept ISO 8601 text (or None), never numbers.

    The field is validated in lax mode because FastAPI validates parsed JSON (Python
    objects), and strict mode would then refuse every string. Lax mode alone would accept
    Unix epoch numbers, which are ambiguous (seconds or milliseconds?); this check refuses them.
    """
    if value is None or isinstance(value, str | datetime):
        return value
    msg = "recorded_at must be an ISO 8601 string with a timezone offset"
    raise ValueError(msg)


class ReadingCreate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    recorded_at: Annotated[AwareDatetime | None, BeforeValidator(_iso8601_string_only)] = Field(
        default=None,
        strict=False,
        description=(
            "When the values were measured: ISO 8601 with a timezone offset. "
            "Defaults to the server's receive time. At most 5 minutes in the future."
        ),
        examples=["2026-12-16T09:00:00Z"],
    )
    metrics: MetricValues

    @field_validator("recorded_at")
    @classmethod
    def _utc_and_not_in_future(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        value = value.astimezone(UTC)
        if value > datetime.now(UTC) + MAX_CLOCK_SKEW:
            msg = "recorded_at is more than 5 minutes in the future"
            raise ValueError(msg)
        return value


class ReadingsOut(BaseModel):
    sensor_id: str
    recorded_at: datetime
    metrics: dict[MetricName, float]
