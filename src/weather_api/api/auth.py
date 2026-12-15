"""API-key authentication and scope authorisation for /api/v1 (NFR4).

Two layers, one rule (``check_api_key``):

1. ``ApiKeyMiddleware`` checks every request whose path is under /api/v1 **before routing
   and before the body is read**. Anonymous callers therefore get 401 for everything: they
   can't map routes (no 404/405) or learn the schema (no 422), and they can't make the
   server read a large body.
2. The ``authorize`` dependency on the /api/v1 router repeats the check (defence in depth,
   if the middleware were ever removed) and declares the scheme in OpenAPI.

The required scope comes from the HTTP method: reads need ``read``, writes need ``ingest``,
and any other method is refused.
"""

from collections.abc import Sequence
from types import MappingProxyType
from typing import Annotated

from fastapi import Request, Security
from fastapi.security import APIKeyHeader
from starlette.types import ASGIApp, Receive, Send
from starlette.types import Scope as AsgiScope

from weather_api.api import state
from weather_api.api.paths import API_V1_PREFIX
from weather_api.api.problems import domain_error_response
from weather_api.errors import DomainError, ForbiddenError, UnauthorizedError
from weather_api.security.api_keys import API_KEY_HEADER, ApiKey, Scope, verify_api_key

API_KEYS_STATE_KEY = "api_keys"

SCOPE_BY_METHOD = MappingProxyType(
    {
        "GET": Scope.READ,
        "HEAD": Scope.READ,
        "POST": Scope.INGEST,
        "PUT": Scope.INGEST,
        "PATCH": Scope.INGEST,
        "DELETE": Scope.INGEST,
    }
)


def check_api_key(method: str, presented: str | None, keys: Sequence[ApiKey]) -> ApiKey:
    """Return the matching key, or raise 401 (missing/invalid) or 403 (scope)."""
    key = verify_api_key(presented or "", keys)
    if key is None:
        msg = "A valid API key is required."
        raise UnauthorizedError(msg)
    required = SCOPE_BY_METHOD.get(method)
    if required is None:
        msg = f"Method {method} is not permitted for API keys."
        raise ForbiddenError(msg)
    if required not in key.scopes:
        msg = f"This API key lacks the '{required}' scope."
        raise ForbiddenError(msg)
    return key


def _is_protected(path: str) -> bool:
    return path == API_V1_PREFIX or path.startswith(API_V1_PREFIX + "/")


class ApiKeyMiddleware:
    """Pure ASGI. Must sit inside RequestIdMiddleware so rejections carry a request id."""

    def __init__(self, app: ASGIApp, *, keys: Sequence[ApiKey]) -> None:
        self.app = app
        self.keys = tuple(keys)

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _is_protected(scope["path"]):
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        try:
            key = check_api_key(request.method, request.headers.get(API_KEY_HEADER), self.keys)
        except DomainError as exc:
            # Respond without calling the app: the body is never read.
            await domain_error_response(request, exc)(scope, receive, send)
            return

        scope.setdefault("state", {})[state.API_KEY_ID] = key.key_id
        await self.app(scope, receive, send)


# auto_error=False: we raise our own 401 (problem+json, same body for missing and invalid).
# Declaring it via Security() also publishes the scheme in OpenAPI.
_api_key_header = APIKeyHeader(name=API_KEY_HEADER, scheme_name="ApiKey", auto_error=False)


async def authorize(
    request: Request, presented: Annotated[str | None, Security(_api_key_header)]
) -> ApiKey:
    configured: tuple[ApiKey, ...] = getattr(request.app.state, API_KEYS_STATE_KEY, ())
    key = check_api_key(request.method, presented, configured)
    setattr(request.state, state.API_KEY_ID, key.key_id)
    return key
