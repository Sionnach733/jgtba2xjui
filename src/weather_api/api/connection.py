"""Close the connection when a response is sent before the request body was read.

Rejections such as 401 (no key), 404, 405 and 413 are decided without reading the body. On
a keep-alive connection the server would then have to drain the unread upload before the
next request, and with a chunked body that never ends it drains forever, holding one of the
server's limited connection slots. ``Connection: close`` tells the server (and client) to
hang up instead. Found in code review on #31.

Pure ASGI and outermost, so it sees every response our app sends.
"""

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def _has_body(scope: Scope) -> bool:
    headers = Headers(scope=scope)
    if "chunked" in headers.get("transfer-encoding", "").lower():
        return True
    length = headers.get("content-length", "0")
    return not length.isdigit() or int(length) > 0


class CloseOnUnreadBodyMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _has_body(scope):
            await self.app(scope, receive, send)
            return

        body_complete = False

        async def tracking_receive() -> Message:
            nonlocal body_complete
            message = await receive()
            if message["type"] == "http.request" and not message.get("more_body", False):
                body_complete = True
            return message

        async def closing_send(message: Message) -> None:
            if message["type"] == "http.response.start" and not body_complete:
                MutableHeaders(scope=message)["Connection"] = "close"
            await send(message)

        await self.app(scope, tracking_receive, closing_send)
