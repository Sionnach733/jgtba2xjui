"""Request and response models for the public API.

Request models are strict (no type coercion: ``true`` or ``"53.2"`` is not a latitude) and
forbid unknown fields, so typos fail loudly instead of being silently ignored.
"""

import base64
import binascii
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainValidator,
    StringConstraints,
    ValidationError,
    WithJsonSchema,
    model_validator,
)

from weather_api.domain.metrics import METRICS, MetricName
from weather_api.domain.readings import (
    DEFAULT_PAGE_SIZE,
    MAX_CLOCK_SKEW,
    MAX_PAGE_SIZE,
    MIN_RECORDED_AT,
    Position,
)
from weather_api.domain.sensors import (
    LATITUDE_MAX,
    LATITUDE_MIN,
    LONGITUDE_MAX,
    LONGITUDE_MIN,
    SENSOR_ID_PATTERN,
    SENSOR_NAME_MAX_LEN,
    SENSOR_NAME_PATTERN,
)
from weather_api.domain.stats import MAX_RANGE, MAX_SENSORS_PER_QUERY, MIN_RANGE, Mode, Statistic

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


# --- statistics query (FR4, FR5, FR6) ---------------------------------------------------------

MAX_QUERY_SENSORS = MAX_SENSORS_PER_QUERY
MAX_QUERY_METRICS = 10


def _split_csv(value: object) -> object:
    """Accept "a,b", repeated parameters (["a", "b"]) or both; trims spaces around items."""
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list):
        return value
    return [part.strip() for item in items for part in str(item).split(",")]


def _dedupe[T](values: list[T]) -> list[T]:
    return list(dict.fromkeys(values))


def _to_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:  # e.g. year 9999 with a negative offset; not a ValueError
        msg = "timestamp is out of range"
        raise ValueError(msg) from None


# A range bound: ISO 8601 with an offset, normalised to UTC. Unlike RecordedAt there is no
# plausibility floor: querying old ranges is harmless (it just finds nothing).
QueryInstant = Annotated[
    AwareDatetime,
    BeforeValidator(_iso8601_string_only),
    AfterValidator(_to_utc),
]


class StatsQuery(BaseModel):
    """Query parameters for GET /api/v1/metrics/stats."""

    # Query strings are always text, so lax mode; every field still has a precise type.
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    sensor_ids: (
        Annotated[
            # Field first: its length limit applies to the raw list, before de-duplication.
            list[SensorId],
            Field(min_length=1, max_length=MAX_QUERY_SENSORS),
            BeforeValidator(_split_csv),
            AfterValidator(_dedupe),
        ]
        | None
    ) = Field(
        default=None,
        description=(
            f"Comma-separated sensor ids (1-{MAX_QUERY_SENSORS}). "
            f"Omit to include every registered sensor (at most {MAX_QUERY_SENSORS}; "
            "with more, pass sensor_ids)."
        ),
        examples=["roof-01,garden"],
    )
    metrics: Annotated[
        # Field first: its length limit applies to the raw list, before de-duplication.
        list[MetricName],
        Field(
            min_length=1,
            max_length=MAX_QUERY_METRICS,
            description="Comma-separated metric names.",
            examples=["temperature,humidity"],
        ),
        BeforeValidator(_split_csv),
        AfterValidator(_dedupe),
    ]
    statistic: Statistic = Field(default=Statistic.AVG, description="Defaults to avg.")
    from_: QueryInstant | None = Field(
        default=None,
        alias="from",
        description=(
            "Range start, inclusive. ISO 8601 with a timezone offset, e.g. "
            "2026-12-08T00:00:00Z. In a URL, encode '+' as %2B (a raw '+' means a space)."
        ),
        examples=["2026-12-08T00:00:00Z"],
    )
    to: QueryInstant | None = Field(
        default=None,
        description=(
            "Range end, exclusive. 1 to 31 days after `from`; may be in the future. "
            "In a URL, encode '+' as %2B."
        ),
        examples=["2026-12-15T00:00:00Z"],
    )

    @property
    def mode(self) -> Mode:
        return Mode.LATEST if self.from_ is None else Mode.RANGE

    @model_validator(mode="after")
    def _valid_range(self) -> Self:
        if self.from_ is None and self.to is None:
            return self  # latest mode (ADR-0002)
        if self.from_ is None or self.to is None:
            msg = "give both 'from' and 'to', or neither"
            raise ValueError(msg)
        if not MIN_RANGE <= self.to - self.from_ <= MAX_RANGE:
            msg = "the range must be between 1 day and 31 days ('to' minus 'from')"
            raise ValueError(msg)
        # No "not in the future" rule: calendar ranges such as [today, tomorrow) end in the
        # future and simply return the data so far. Cost stays bounded by the 31-day span.
        return self


class MetricStatOut(BaseModel):
    statistic: Statistic
    value: float | None = Field(description="null when there is no data in the range.")
    count: int = Field(description="Number of readings the statistic was computed over.")


class LatestMetricStatOut(MetricStatOut):
    """Latest mode: the statistic of a single reading is that reading's value (count 1)."""

    recorded_at: datetime | None = Field(
        description="When the latest reading was measured; null when there is none."
    )


class SensorStatsOut(BaseModel):
    sensor_id: str
    metrics: dict[MetricName, LatestMetricStatOut | MetricStatOut]


class StatsQueryEcho(BaseModel):
    """The query as resolved: de-duplicated lists, default statistic, UTC bounds."""

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    mode: Mode
    sensor_ids: list[str] | Literal["all"]
    metrics: list[MetricName]
    statistic: Statistic
    from_: datetime | None = Field(alias="from")
    to: datetime | None


class StatsResponse(BaseModel):
    query: StatsQueryEcho
    results: list[SensorStatsOut]


# --- listing readings (#42, FR9) ---------------------------------------------------------------

DEFAULT_READINGS_PAGE = DEFAULT_PAGE_SIZE
MAX_READINGS_PAGE = MAX_PAGE_SIZE
# Ours are ~90 characters (a timestamp and a sensor id of at most 64); anything far longer
# isn't one of ours and isn't worth decoding.
MAX_CURSOR_LEN = 200
_INVALID_CURSOR = "invalid cursor"


class _CursorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: QueryInstant
    sensor_id: SensorId


def encode_cursor(position: Position) -> str:
    """Opaque to clients: base64url (unpadded) of a small JSON object."""
    raw = json.dumps(
        {"at": position.recorded_at.isoformat(), "sensor_id": position.sensor_id},
        separators=(",", ":"),
    )
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode()


def _decode_cursor(value: object) -> Position:
    """Parse a cursor back into typed values, or fail with one generic message.

    A cursor only says where the previous page ended. Every filter is re-applied from the
    query itself, so a forged or foreign cursor can reposition the listing but never widen
    it: no signature needed. The message never echoes the input.
    """
    if not isinstance(value, str) or len(value) > MAX_CURSOR_LEN:
        raise ValueError(_INVALID_CURSOR)
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        body = _CursorBody.model_validate(json.loads(raw))
    except (binascii.Error, UnicodeDecodeError, ValueError, ValidationError):
        raise ValueError(_INVALID_CURSOR) from None
    return Position(recorded_at=body.at, sensor_id=body.sensor_id)


Cursor = Annotated[
    Position,
    PlainValidator(_decode_cursor),
    WithJsonSchema({"type": "string", "maxLength": MAX_CURSOR_LEN}),
]


class ReadingFilter(BaseModel):
    """Query parameters shared by both reading listings."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    metrics: (
        Annotated[
            list[MetricName],
            Field(min_length=1, max_length=MAX_QUERY_METRICS),
            BeforeValidator(_split_csv),
            AfterValidator(_dedupe),
        ]
        | None
    ) = Field(
        default=None,
        description="Comma-separated metric names. Omit for every metric.",
        examples=["temperature,humidity"],
    )
    from_: QueryInstant = Field(
        alias="from",
        description=(
            "Range start, inclusive. ISO 8601 with a timezone offset. In a URL, encode '+' as %2B."
        ),
        examples=["2026-12-15T00:00:00Z"],
    )
    to: QueryInstant = Field(
        description="Range end, exclusive. At most 31 days after `from`.",
        examples=["2026-12-16T00:00:00Z"],
    )
    limit: int = Field(
        default=DEFAULT_READINGS_PAGE,
        ge=1,
        le=MAX_READINGS_PAGE,
        description="Items per page: one item is one sensor at one instant.",
    )
    cursor: Cursor | None = Field(
        default=None,
        description="`next_cursor` from the previous page. Omit for the first page.",
    )

    @model_validator(mode="after")
    def _valid_range(self) -> Self:
        # Shorter than the stats minimum on purpose: listing an hour of readings is useful.
        if not timedelta(0) < self.to - self.from_ <= MAX_RANGE:
            msg = "the range must be more than 0 and at most 31 days ('to' minus 'from')"
            raise ValueError(msg)
        return self


class ReadingListQuery(ReadingFilter):
    """Query parameters for GET /api/v1/readings."""

    sensor_ids: (
        Annotated[
            # Field first: its length limit applies to the raw list, before de-duplication.
            list[SensorId],
            Field(min_length=1, max_length=MAX_QUERY_SENSORS),
            BeforeValidator(_split_csv),
            AfterValidator(_dedupe),
        ]
        | None
    ) = Field(
        default=None,
        description=f"Comma-separated sensor ids (1-{MAX_QUERY_SENSORS}). Omit for every sensor.",
        examples=["dublin-01,galway-01"],
    )


class ReadingListEcho(BaseModel):
    """The query as resolved: de-duplicated lists, UTC bounds, page size."""

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    sensor_ids: list[str] | Literal["all"]
    metrics: list[MetricName] | Literal["all"]
    from_: datetime = Field(alias="from")
    to: datetime
    limit: int


class ReadingListResponse(BaseModel):
    query: ReadingListEcho
    items: list[ReadingsOut] = Field(description="Newest first; one item per sensor per instant.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` for the next page; null on the last."
    )
