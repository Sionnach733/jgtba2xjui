"""Reading ingestion endpoint (FR2, FR3, FR7)."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.api.problems import problem_doc
from weather_api.api.schemas import BatchStored, ReadingBatchCreate, ReadingCreate, ReadingsOut
from weather_api.api.sensors import SensorIdPath
from weather_api.db.engine import get_session
from weather_api.domain.readings import ReadingValues
from weather_api.services.readings import ReadingService

router = APIRouter(prefix="/sensors/{sensor_id}", tags=["readings"])


def get_reading_service(session: Annotated[AsyncSession, Depends(get_session)]) -> ReadingService:
    return ReadingService(session)


Service = Annotated[ReadingService, Depends(get_reading_service)]


@router.post(
    "/readings",
    status_code=status.HTTP_201_CREATED,
    summary="Submit metric values measured by a sensor",
    description=(
        "Stores one value per metric at `recorded_at`. Re-sending a value for the same "
        "sensor, metric and instant overwrites it (idempotent retries; last write wins)."
    ),
    responses={404: problem_doc("No sensor with this id")},
)
async def submit_reading(
    sensor_id: SensorIdPath,
    body: ReadingCreate,
    service: Service,
) -> ReadingsOut:
    stored = await service.record(
        sensor_id=sensor_id, recorded_at=body.recorded_at, values=body.metrics.as_dict()
    )
    return ReadingsOut(
        sensor_id=stored.sensor_id, recorded_at=stored.recorded_at, metrics=dict(stored.values)
    )


@router.post(
    "/readings:batch",
    status_code=status.HTTP_201_CREATED,
    summary="Submit up to 500 readings at once (all or nothing)",
    description=(
        "For sensors catching up after being offline. Every item is validated first; any "
        "invalid item rejects the whole batch with a 422 naming its index, and nothing is "
        "stored. Values repeated within the batch for the same metric and instant: the last "
        "one wins. Existing values are overwritten, as with single submissions."
    ),
    responses={404: problem_doc("No sensor with this id")},
)
async def submit_batch(
    sensor_id: SensorIdPath, body: ReadingBatchCreate, service: Service
) -> BatchStored:
    items = [ReadingValues(r.recorded_at, r.metrics.as_dict()) for r in body.readings]
    return BatchStored(stored=await service.record_batch(sensor_id=sensor_id, items=items))
