"""Reading endpoints: ingestion (FR2, FR3, FR7) and listing (FR9)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.api.problems import problem_doc
from weather_api.api.schemas import (
    BatchStored,
    ReadingBatchCreate,
    ReadingCreate,
    ReadingFilter,
    ReadingListEcho,
    ReadingListQuery,
    ReadingListResponse,
    ReadingsOut,
    encode_cursor,
)
from weather_api.api.sensors import SensorIdPath
from weather_api.db.engine import get_session
from weather_api.domain.readings import ReadingPage, ReadingValues
from weather_api.services.readings import ReadingService

router = APIRouter(prefix="/sensors/{sensor_id}", tags=["readings"])
# GET /readings across sensors has no sensor in its path, so it needs its own router.
list_router = APIRouter(tags=["readings"])

_LISTING = (
    "Newest first, one item per sensor per instant with every stored metric (or those in "
    "`metrics`). The range `[from, to)` is required and at most 31 days. Page through with "
    "`next_cursor`; it is null on the last page."
)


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


@router.get(
    "/readings",
    summary="List a sensor's readings over a time range",
    description=_LISTING,
    responses={404: problem_doc("No sensor with this id")},
)
async def list_sensor_readings(
    sensor_id: SensorIdPath, query: Annotated[ReadingFilter, Query()], service: Service
) -> ReadingListResponse:
    page = await service.for_sensor(
        sensor_id=sensor_id,
        metrics=query.metrics,
        start=query.from_,
        end=query.to,
        after=query.cursor,
        limit=query.limit,
    )
    return _response(page, query, sensor_ids=[sensor_id])


@list_router.get(
    "/readings",
    summary="List readings across sensors over a time range",
    description=_LISTING + " Omit `sensor_ids` for every sensor.",
    responses={404: problem_doc("One or more sensor ids do not exist")},
)
async def list_readings(
    query: Annotated[ReadingListQuery, Query()], service: Service
) -> ReadingListResponse:
    page = await service.across_sensors(
        sensor_ids=query.sensor_ids,
        metrics=query.metrics,
        start=query.from_,
        end=query.to,
        after=query.cursor,
        limit=query.limit,
    )
    return _response(page, query, sensor_ids=query.sensor_ids or "all")


def _response(
    page: ReadingPage, query: ReadingFilter, *, sensor_ids: list[str] | Literal["all"]
) -> ReadingListResponse:
    return ReadingListResponse(
        query=ReadingListEcho(
            sensor_ids=sensor_ids,
            metrics=query.metrics or "all",
            from_=query.from_,
            to=query.to,
            limit=query.limit,
        ),
        items=[
            ReadingsOut(sensor_id=r.sensor_id, recorded_at=r.recorded_at, metrics=dict(r.values))
            for r in page.items
        ],
        next_cursor=None if page.next is None else encode_cursor(page.next),
    )
