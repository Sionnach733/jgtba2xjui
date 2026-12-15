"""Liveness and readiness probes."""

import asyncio
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.db.engine import get_session

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])

PROBLEM_JSON = "application/problem+json"
_NOT_READY: dict[str, Any] = {
    "type": "about:blank",
    "title": "Service Unavailable",
    "status": 503,
    "detail": "Database is not reachable.",
}


@router.get("/healthz", summary="Liveness probe (no dependencies checked)")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get(
    "/readyz",
    summary="Readiness probe (database reachable)",
    responses={503: {"description": "Database is not reachable", "content": {PROBLEM_JSON: {}}}},
    response_model=None,
)
async def readyz(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> dict[str, str] | JSONResponse:
    timeout = request.app.state.settings.readiness_timeout_s
    try:
        async with asyncio.timeout(timeout):
            await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        # Log the exception type only: driver messages can contain host and user names.
        logger.warning("readiness check failed: %s", type(exc).__name__)
        return JSONResponse(_NOT_READY, status_code=503, media_type=PROBLEM_JSON)
    return {"status": "ready"}
