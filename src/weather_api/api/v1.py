"""The /api/v1 parent router. Every route included here requires an API key."""

from fastapi import APIRouter, Depends

from weather_api.api import readings, sensors, stats
from weather_api.api.auth import authorize
from weather_api.api.paths import API_V1_PREFIX
from weather_api.api.problems import problem_doc

router = APIRouter(
    prefix=API_V1_PREFIX,
    dependencies=[Depends(authorize)],
    responses={
        401: problem_doc("Missing or invalid API key"),
        403: problem_doc("API key lacks the required scope"),
        429: problem_doc("Rate limit exceeded; see the Retry-After header"),
    },
)
router.include_router(sensors.router)
router.include_router(readings.router)
router.include_router(readings.list_router)
router.include_router(stats.router)
