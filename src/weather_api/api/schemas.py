"""Request and response models for the public API.

Request models are strict (no type coercion: ``true`` or ``"53.2"`` is not a latitude) and
forbid unknown fields, so typos fail loudly instead of being silently ignored.
"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
