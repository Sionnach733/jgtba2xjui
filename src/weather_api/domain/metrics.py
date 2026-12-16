"""Supported metrics and their physical bounds (FR7): the single source of truth.

Used by request validation (and so the OpenAPI schema) and by the database CHECK
constraints. Bounds are deliberately generous physical limits, not climate norms: they reject
broken sensors and garbage input without rejecting genuine extremes.
"""

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class MetricName(StrEnum):
    TEMPERATURE = "temperature"
    HUMIDITY = "humidity"
    WIND_SPEED = "wind_speed"
    PRESSURE = "pressure"
    PRECIPITATION = "precipitation"


@dataclass(frozen=True, slots=True)
class MetricSpec:
    unit: str
    min: float
    max: float
    description: str


METRICS: MappingProxyType[MetricName, MetricSpec] = MappingProxyType(
    {
        MetricName.TEMPERATURE: MetricSpec("°C", -90, 60, "Air temperature"),
        MetricName.HUMIDITY: MetricSpec("%", 0, 100, "Relative humidity"),
        MetricName.WIND_SPEED: MetricSpec("m/s", 0, 120, "Wind speed"),
        MetricName.PRESSURE: MetricSpec("hPa", 850, 1100, "Atmospheric pressure"),
        MetricName.PRECIPITATION: MetricSpec("mm", 0, 500, "Precipitation"),
    }
)
