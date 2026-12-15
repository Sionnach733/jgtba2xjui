"""Request-ID middleware.

Pure ASGI (not BaseHTTPMiddleware): no extra task per request, and it doesn't interfere with
streaming responses or exception propagation.
"""

import re
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from weather_api.api import state

REQUEST_ID_HEADER = "X-Request-ID"
_HEADER_KEY = REQUEST_ID_HEADER.lower().encode("latin-1")
_CANONICAL_UUID_LEN = 36

# Canonical 8-4-4-4-12 hex only. uuid.UUID() alone also accepts braces, "urn:uuid:" prefixes
# and missing hyphens; a strict shape keeps logs and headers predictable.
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _accept_or_generate(raw: bytes | None) -> str:
    if raw is not None and len(raw) == _CANONICAL_UUID_LEN:
        candidate = raw.decode("latin-1").lower()
        if _UUID_RE.fullmatch(candidate):
            return candidate
    return str(uuid.uuid4())


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw = next((v for k, v in scope["headers"] if k == _HEADER_KEY), None)
        request_id = _accept_or_generate(raw)
        # Stored on the request state so handlers and logging can use it. The scope's state
        # dict is shared with outer layers, so the 500 handler can read it too.
        scope.setdefault("state", {})[state.REQUEST_ID] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        await self.app(scope, receive, send_with_id)
