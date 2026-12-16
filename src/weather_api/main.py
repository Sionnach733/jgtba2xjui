"""FastAPI application factory.

Run with ``uvicorn --factory weather_api.main:create_app``. There is deliberately no
module-level ``app``: building one at import time would require database settings just to
import the module.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from weather_api import __version__
from weather_api.api import health, v1
from weather_api.api.access_log import AccessLogMiddleware
from weather_api.api.auth import API_KEYS_STATE_KEY, ApiKeyMiddleware, RateLimits
from weather_api.api.body_limit import BodySizeLimitMiddleware
from weather_api.api.connection import CloseOnUnreadBodyMiddleware
from weather_api.api.problems import (
    PROBLEM_RESPONSES,
    install_problem_openapi,
    register_problem_handlers,
)
from weather_api.api.request_id import RequestIdMiddleware
from weather_api.api.security_headers import SecurityHeadersMiddleware
from weather_api.config import Settings, get_settings
from weather_api.db.engine import build_engine, build_sessionmaker
from weather_api.logs import configure_logging
from weather_api.security.api_keys import Scope, parse_api_keys


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.environment != "test":
        # Tests keep pytest's log capture; everything else logs JSON at the configured level.
        configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The engine is created inside the server's event loop and disposed on shutdown,
        # so pooled connections are closed cleanly.
        engine = build_engine(settings)
        app.state.sessionmaker = build_sessionmaker(engine)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
        responses=PROBLEM_RESPONSES,
    )
    app.state.settings = settings
    app.state.readiness = health.ReadinessCache(ttl_s=settings.readiness_cache_s)
    api_keys = parse_api_keys(settings.api_keys.get_secret_value())
    setattr(app.state, API_KEYS_STATE_KEY, api_keys)
    # Starlette runs the last-added middleware first, so the order of execution is:
    #   AccessLog -> CloseOnUnreadBody -> SecurityHeaders -> RequestId -> ApiKey
    #     -> BodySizeLimit -> routes
    # Every response (rejections included) gets the headers and a request id; authentication
    # is decided before any body is read or size-checked; and any response sent before the
    # body was read closes the connection instead of draining the upload.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    limits = (
        RateLimits(
            per_scope={
                Scope.READ: settings.rate_limit_read_per_minute,
                Scope.INGEST: settings.rate_limit_ingest_per_minute,
            },
            unauthenticated=settings.rate_limit_unauthenticated_per_minute,
        )
        if settings.rate_limit_enabled
        else None
    )
    app.add_middleware(ApiKeyMiddleware, keys=api_keys, limits=limits)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, docs_url=app.docs_url)
    app.add_middleware(CloseOnUnreadBodyMiddleware)
    app.add_middleware(AccessLogMiddleware)  # outermost: times and logs every response
    register_problem_handlers(app)
    install_problem_openapi(app)
    app.include_router(health.router)
    app.include_router(v1.router)
    return app
