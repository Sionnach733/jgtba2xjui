"""Liveness and readiness probes."""

import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.api.problems import PROBLEM_JSON, Problem
from weather_api.db.engine import get_session
from weather_api.errors import ServiceUnavailableError

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/healthz", summary="Liveness probe (no dependencies checked)")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get(
    "/readyz",
    summary="Readiness probe (database reachable)",
    responses={
        503: {
            "model": Problem,
            "content": {PROBLEM_JSON: {}},
            "description": "Database is not reachable",
        }
    },
)
async def readyz(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> dict[str, str]:
    timeout = request.app.state.settings.readiness_timeout_s
    try:
        async with asyncio.timeout(timeout):
            await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        # Log the exception type only: driver messages can contain host and user names.
        logger.warning("readiness check failed: %s", type(exc).__name__)
        raise ServiceUnavailableError("Database is not reachable.") from None
    return {"status": "ready"}
