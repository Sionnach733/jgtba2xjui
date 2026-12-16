"""Request and response models for the public API.

Request models are strict (no type coercion: ``true`` or ``"53.2"`` is not a latitude) and
forbid unknown fields, so typos fail loudly instead of being silently ignored.
"""

import re
from datetime import UTC, datetime
from typing import Annotated, Any, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from weather_api.domain.metrics import METRICS, MetricName
from weather_api.domain.readings import MAX_CLOCK_SKEW, MIN_RECORDED_AT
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


# ISO 8601 extended date-time: YYYY-MM-DDThh:mm, then optional seconds/fraction, then offset.
_ISO8601_DATETIME_PREFIX = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def _iso8601_string_only(value: object) -> object:
    """Accept ISO 8601 extended date-time text (or None); nothing else.

    The field is validated in lax mode because FastAPI validates parsed JSON (Python
    objects), and strict mode would then refuse every string. Lax mode alone also accepts
    Unix epochs, as numbers *or numeric strings*, guessing seconds vs milliseconds; this
    check refuses anything not shaped like an ISO 8601 date-time.
    """
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str) and _ISO8601_DATETIME_PREFIX.match(value):
        return value
    msg = "recorded_at must be an ISO 8601 date-time with a timezone offset"
    raise ValueError(msg)


def _utc_in_plausible_range(value: datetime) -> datetime:
    try:
        value = value.astimezone(UTC)
    except OverflowError:  # e.g. year 9999 with a negative offset; not a ValueError
        msg = "recorded_at is out of range"
        raise ValueError(msg) from None
    if value < MIN_RECORDED_AT:
        msg = f"recorded_at must not be before {MIN_RECORDED_AT.date().isoformat()}"
        raise ValueError(msg)
    if value > datetime.now(UTC) + MAX_CLOCK_SKEW:
        msg = "recorded_at is more than 5 minutes in the future"
        raise ValueError(msg)
    return value


# One definition of a valid measurement time, shared by single and batch submissions:
# ISO 8601 with an offset, normalised to UTC, between MIN_RECORDED_AT and now + 5 minutes.
RecordedAt = Annotated[
    AwareDatetime,
    BeforeValidator(_iso8601_string_only),
    AfterValidator(_utc_in_plausible_range),
    Field(
        strict=False,
        description="When the values were measured: ISO 8601 with a timezone offset.",
        examples=["2026-12-16T09:00:00Z"],
    ),
]


class ReadingCreate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    recorded_at: RecordedAt | None = Field(
        default=None,
        description=(
            "When the values were measured: ISO 8601 with a timezone offset. "
            "Defaults to the server's receive time. At most 5 minutes in the future."
        ),
    )
    metrics: MetricValues


MAX_BATCH_SIZE = 500


class BatchItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    recorded_at: RecordedAt  # required in a batch: items are buffered, "now" would be wrong
    metrics: MetricValues


class ReadingBatchCreate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    readings: Annotated[
        list[BatchItem],
        Field(
            min_length=1,
            max_length=MAX_BATCH_SIZE,
            description=f"1 to {MAX_BATCH_SIZE} readings, stored all-or-nothing.",
        ),
    ]


class BatchStored(BaseModel):
    stored: int = Field(
        description="Distinct (metric, recorded_at) values written, inserted or overwritten."
    )


class ReadingsOut(BaseModel):
    sensor_id: str
    recorded_at: datetime
    metrics: dict[MetricName, float]
