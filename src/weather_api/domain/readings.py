"""Reading rules shared across layers."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from weather_api.domain.metrics import MetricName

# Sensor clocks drift; allow a small amount of "future" before treating a timestamp as bogus.
MAX_CLOCK_SKEW = timedelta(minutes=5)

# Plausibility floor. Rejects garbage and the default dates of sensors with unset clocks
# (1970-01-01, 2000-01-01 midnight is the earliest accepted). Raise it once real data starts.
MIN_RECORDED_AT = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ReadingValues:
    """Values one sensor measured at one instant (``recorded_at`` is UTC)."""

    recorded_at: datetime
    values: Mapping[MetricName, float]


def flatten_last_wins(items: Iterable[ReadingValues]) -> dict[tuple[MetricName, datetime], float]:
    """One value per (metric, instant); a later item overrides an earlier one.

    Needed before a single ``INSERT ... ON CONFLICT DO UPDATE``: PostgreSQL refuses to update
    the same row twice in one statement. Instants compare as aware datetimes, so the same
    moment written with different offsets is the same key.
    """
    flat: dict[tuple[MetricName, datetime], float] = {}
    for item in items:
        for metric, value in item.values.items():
            flat[(metric, item.recorded_at)] = value
    return flat


# --- listing readings (#42, FR9) ---------------------------------------------------------------

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 1000


@dataclass(frozen=True, slots=True)
class Position:
    """A place in the newest-first listing: the last (recorded_at, sensor_id) of a page.

    Pages are ordered by ``(recorded_at DESC, sensor_id DESC)``, a total order over the items
    (one item per sensor per instant), so "everything after this position" never skips or
    repeats an item, even when sensors report at the same instant.
    """

    recorded_at: datetime
    sensor_id: str


@dataclass(frozen=True, slots=True)
class SensorReading:
    """Every stored value one sensor measured at one instant."""

    sensor_id: str
    recorded_at: datetime
    values: Mapping[MetricName, float]


@dataclass(frozen=True, slots=True)
class ReadingPage:
    items: list[SensorReading]
    next: Position | None  # None on the last page
