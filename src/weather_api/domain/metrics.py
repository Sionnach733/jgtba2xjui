"""Supported metrics: the single source of truth for API validation and the DB CHECK."""

from enum import StrEnum


class MetricName(StrEnum):
    TEMPERATURE = "temperature"
    HUMIDITY = "humidity"
    WIND_SPEED = "wind_speed"
    PRESSURE = "pressure"
    PRECIPITATION = "precipitation"
