"""Statistics over metric readings (FR4, FR5, FR6)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from weather_api.domain.metrics import MetricName

# FR5: a requested range spans between one day and a month (31 days), bounds inclusive.
MIN_RANGE = timedelta(days=1)
MAX_RANGE = timedelta(days=31)


class Statistic(StrEnum):
    MIN = "min"
    MAX = "max"
    SUM = "sum"
    AVG = "avg"


@dataclass(frozen=True, slots=True)
class MetricStat:
    value: float | None  # None when there is no data
    count: int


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
