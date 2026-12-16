"""Statistics endpoint (FR4, FR5, FR6)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.api.problems import problem_doc
from weather_api.api.schemas import (
    MetricStatOut,
    SensorStatsOut,
    StatsQuery,
    StatsQueryEcho,
    StatsResponse,
)
from weather_api.db.engine import get_session
from weather_api.services.stats import StatsService

router = APIRouter(prefix="/metrics", tags=["statistics"])


def get_stats_service(session: Annotated[AsyncSession, Depends(get_session)]) -> StatsService:
    return StatsService(session)


@router.get(
    "/stats",
    summary="min / max / sum / avg of metrics per sensor over a date range",
    description=(
        "Example: average temperature and humidity for sensor 1 in the last week: "
        "`?sensor_ids=1&metrics=temperature,humidity&statistic=avg"
        "&from=2026-12-08T00:00:00Z&to=2026-12-15T00:00:00Z`.\n\n"
        "The range is half-open, `[from, to)`: a reading exactly at `to` belongs to the next "
        "range. Requested sensor/metric pairs without data return `value: null, count: 0`."
    ),
    responses={404: problem_doc("One or more sensor ids do not exist")},
)
async def get_stats(
    query: Annotated[StatsQuery, Query()],
    service: Annotated[StatsService, Depends(get_stats_service)],
) -> StatsResponse:
    # The model validator guarantees both bounds are set until "latest" mode exists (#11).
    if query.from_ is None or query.to is None:  # pragma: no cover - unreachable
        msg = "range bounds are required"
        raise AssertionError(msg)
    results = await service.over_range(
        sensor_ids=query.sensor_ids,
        metrics=query.metrics,
        statistic=query.statistic,
        start=query.from_,
        end=query.to,
    )
    return StatsResponse(
        query=StatsQueryEcho(
            sensor_ids="all" if query.sensor_ids is None else query.sensor_ids,
            metrics=query.metrics,
            statistic=query.statistic,
            from_=query.from_,
            to=query.to,
        ),
        results=[
            SensorStatsOut(
                sensor_id=r.sensor_id,
                metrics={
                    m: MetricStatOut(statistic=query.statistic, value=s.value, count=s.count)
                    for m, s in r.metrics.items()
                },
            )
            for r in results
        ],
    )
