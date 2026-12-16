"""Security headers on every response (NFR4).

The API serves JSON to machines, so the policy is "nothing": no scripts, no framing, no
caching, no MIME sniffing, no referrer. The one exception is the Swagger UI page when docs
are enabled (never in production): it loads its script and stylesheet from a CDN and runs an
inline bootstrap script, so it gets a policy listing exactly those sources.

There is deliberately no CORS middleware. Clients are servers and sensors, not browsers on
other origins, so browsers keep their default same-origin protection.
"""

from types import MappingProxyType

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

STRICT_CSP = "default-src 'none'; frame-ancestors 'none'"

# Exactly what FastAPI's Swagger page loads (tests assert each source appears in the page).
DOCS_CSP = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'",
        "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'",
        "img-src 'self' https://fastapi.tiangolo.com data:",
        "connect-src 'self'",
        "frame-ancestors 'none'",
    ]
)

SECURITY_HEADERS = MappingProxyType(
    {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": STRICT_CSP,
    }
)


class SecurityHeadersMiddleware:
    """Pure ASGI; outermost of our middlewares so every response passes through it."""

    def __init__(self, app: ASGIApp, *, docs_url: str | None) -> None:
        self.app = app
        # Swagger UI's own paths: the page and its OAuth2 redirect helper.
        self.docs_paths = frozenset({docs_url, f"{docs_url}/oauth2-redirect"} if docs_url else ())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        csp = DOCS_CSP if scope["path"] in self.docs_paths else STRICT_CSP

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
                headers["Content-Security-Policy"] = csp
            await send(message)

        await self.app(scope, receive, send_with_headers)
