"""Async engine, session factory and the FastAPI session dependency."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from weather_api.config import Settings


def build_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        # Keep statement parameters (request values) out of exception messages, which end up
        # in tracebacks in the logs.
        hide_parameters=True,
        connect_args={
            "timeout": settings.db_connect_timeout_s,
            # Server-side cap on every statement: a runaway query can't hold a connection.
            "server_settings": {
                "statement_timeout": str(settings.db_statement_timeout_ms),
                "application_name": "weather-api",
            },
        },
    )


def build_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session
