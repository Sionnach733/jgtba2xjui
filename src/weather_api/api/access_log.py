"""Access log: one structured line per request (NFR5).

Fields: request_id, key_id (never the key), method, path, status, duration_ms. Deliberately
not logged: query strings, headers, bodies, client IPs (personal data), API keys.

Pure ASGI and the outermost of our middlewares, so it times the whole stack and sees every
response, including rejections by inner middlewares. An exception escaping the app is
logged as 500: Starlette's error middleware, outside ours, turns it into that response.
"""

import logging
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from weather_api.api import state
from weather_api.logs import ACCESS_LOGGER

logger = logging.getLogger(ACCESS_LOGGER)

# Orchestrators poll these every few seconds; keep them out of INFO-level logs.
QUIET_PATHS = frozenset({"/healthz", "/readyz"})

# Anyone can send a 16 KiB request line (even to an unknown, unauthenticated path), so
# logged values are capped: one request can't write an arbitrarily large log line.
MAX_LOGGED_PATH = 512
MAX_LOGGED_METHOD = 16


class AccessLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = 500

        async def capture_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        finally:
            # Inner middlewares store these on the shared scope state.
            request_state = scope.get("state", {})
            path: str = scope["path"]  # path only: the query string is never logged
            logger.log(
                logging.DEBUG if path in QUIET_PATHS else logging.INFO,
                "request",
                extra={
                    "request_id": request_state.get(state.REQUEST_ID),
                    "key_id": request_state.get(state.API_KEY_ID),
                    "method": scope["method"][:MAX_LOGGED_METHOD],
                    "path": path[:MAX_LOGGED_PATH],
                    "path_truncated": len(path) > MAX_LOGGED_PATH,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
