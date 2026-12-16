"""Request body size limit (NFR1): reject oversized bodies before they are parsed.

Two checks:
1. A declared ``Content-Length`` over the limit is refused at once; the body is never read.
2. Bodies without a usable length (chunked uploads) are counted as they stream in. Going
   over the limit raises an ``HTTPException`` subclass from ``receive()``. FastAPI re-raises
   HTTPExceptions met while reading a body, so our problem+json handler answers it.

Not Starlette/FastAPI's built-in ``max_body_size``: that answers some cases with a plain-text
413 (breaking NFR2's problem+json rule), and it sits outside our auth middleware, so an
anonymous oversized request would get 413 instead of 401.

Placed inside the API-key middleware: authentication is decided first.
"""

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from weather_api.api.problems import problem_response

STATUS = 413
TITLE = "Content Too Large"


class _BodyTooLarge(HTTPException):
    def __init__(self, limit: int) -> None:
        super().__init__(status_code=STATUS, detail=f"Request body exceeds {limit} bytes.")


def _declared_length(scope: Scope) -> int | None:
    for name, value in scope["headers"]:
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None  # the server rejects malformed lengths; the stream check remains
    return None


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = _declared_length(scope)
        if declared is not None and declared > self.max_bytes:
            await self._reject(scope, receive, send)
            return

        received = 0
        response_started = False

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge(self.max_bytes)
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _BodyTooLarge:
            # Only reached if the body was read outside FastAPI's handler (e.g. a middleware).
            if response_started:
                raise
            await self._reject(scope, receive, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = problem_response(
            Request(scope),
            status=STATUS,
            title=TITLE,
            detail=f"Request body exceeds {self.max_bytes} bytes.",
        )
        await response(scope, receive, send)
