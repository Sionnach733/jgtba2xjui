"""Liveness and readiness probes."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from weather_api.api.problems import problem_doc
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
    responses={503: problem_doc("Database is not reachable")},
)
async def readyz(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> dict[str, str]:
    cache: ReadinessCache = request.app.state.readiness
    timeout = request.app.state.settings.readiness_timeout_s

    async def probe() -> bool:
        try:
            async with asyncio.timeout(timeout):
                await session.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            # Log the exception type only: driver messages can contain host and user names.
            logger.warning("readiness check failed: %s", type(exc).__name__)
            return False
        return True

    if not await cache.get(probe):
        raise ServiceUnavailableError("Database is not reachable.")
    return {"status": "ready"}


class ReadinessCache:
    """Reuse a readiness result for ``ttl_s`` and run at most one probe at a time.

    /readyz is unauthenticated and not rate limited, so without this every call would take a
    connection from the pool: an anonymous flood could starve real traffic (code review on
    #35). With it the database sees at most about one probe per ``ttl_s``, however hard the
    endpoint is hit. Orchestrators probe every few seconds, so 1 s of staleness is harmless.
    """

    def __init__(self, ttl_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl_s = ttl_s
        self._clock = clock
        self._lock = asyncio.Lock()
        self._result: bool | None = None
        self._checked_at = 0.0

    def _fresh(self) -> bool:
        return self._result is not None and self._clock() - self._checked_at < self._ttl_s

    async def get(self, probe: Callable[[], Awaitable[bool]]) -> bool:
        if self._fresh():
            return bool(self._result)
        async with self._lock:  # concurrent callers wait for one probe instead of each running one
            if not self._fresh():
                self._result = await probe()
                self._checked_at = self._clock()
            return bool(self._result)
