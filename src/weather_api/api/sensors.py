"""Sensor registration endpoints (FR1)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.api.paths import API_V1_PREFIX
from weather_api.api.problems import problem_doc
from weather_api.api.schemas import SensorCreate, SensorOut, SensorPage
from weather_api.db.engine import get_session
from weather_api.domain.sensors import SENSOR_ID_PATTERN
from weather_api.services.sensors import SensorService

PREFIX = "/sensors"
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 50
# Deep OFFSET still scans the skipped rows; cap it. Keyset pagination is the scalable fix.
MAX_OFFSET = 10_000

router = APIRouter(prefix=PREFIX, tags=["sensors"])

SensorIdPath = Annotated[
    str, Path(pattern=SENSOR_ID_PATTERN, description="Sensor id.", examples=["roof-01"])
]


def get_sensor_service(session: Annotated[AsyncSession, Depends(get_session)]) -> SensorService:
    return SensorService(session)


Service = Annotated[SensorService, Depends(get_sensor_service)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Register a sensor",
    responses={409: problem_doc("A sensor with this id already exists")},
)
async def register_sensor(body: SensorCreate, response: Response, service: Service) -> SensorOut:
    sensor = await service.register(
        sensor_id=body.id, name=body.name, latitude=body.latitude, longitude=body.longitude
    )
    # Relative reference (RFC 9110 allows it): no Host header involved, so it can't be spoofed.
    response.headers["Location"] = f"{API_V1_PREFIX}{PREFIX}/{sensor.id}"
    return SensorOut.model_validate(sensor)


@router.get("", summary="List sensors, ordered by id")
async def list_sensors(
    service: Service,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
) -> SensorPage:
    sensors = await service.list(limit=limit, offset=offset)
    return SensorPage(
        items=[SensorOut.model_validate(s) for s in sensors], limit=limit, offset=offset
    )


@router.get(
    "/{sensor_id}",
    summary="Get a sensor",
    responses={404: problem_doc("No sensor with this id")},
)
async def get_sensor(sensor_id: SensorIdPath, service: Service) -> SensorOut:
    return SensorOut.model_validate(await service.get(sensor_id))
