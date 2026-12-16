"""Statistics over metric readings (FR4, FR5, FR6)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from weather_api.domain.metrics import MetricName

# FR5: a requested range spans between one day and a month (31 days), bounds inclusive.
MIN_RANGE = timedelta(days=1)
MAX_RANGE = timedelta(days=31)

# Most sensors one query may cover, whether listed explicitly or by omitting sensor_ids.
# Together with MAX_RANGE and the metric count this bounds the cost of any stats query.
MAX_SENSORS_PER_QUERY = 50


class Statistic(StrEnum):
    MIN = "min"
    MAX = "max"
    SUM = "sum"
    AVG = "avg"


class Mode(StrEnum):
    RANGE = "range"  # statistic over [from, to)
    LATEST = "latest"  # most recent reading per sensor and metric (ADR-0002)


@dataclass(frozen=True, slots=True)
class MetricStat:
    value: float | None  # None when there is no data
    count: int
    recorded_at: datetime | None = None  # latest mode: when that reading was measured


@dataclass(frozen=True, slots=True)
class SensorStats:
    sensor_id: str
    metrics: Mapping[MetricName, MetricStat]


def fill_missing(
    sensor_ids: Sequence[str],
    metrics: Sequence[MetricName],
    found: Mapping[tuple[str, MetricName], MetricStat],
) -> list[SensorStats]:
    """Every requested (sensor, metric) pair, in request order; no data -> (None, 0)."""
    empty = MetricStat(value=None, count=0)
    return [
        SensorStats(sensor_id, {m: found.get((sensor_id, m), empty) for m in metrics})
        for sensor_id in sensor_ids
    ]
