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

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated

from fastapi import Request, Security
from fastapi.security import APIKeyHeader
from starlette.types import ASGIApp, Receive, Send
from starlette.types import Scope as AsgiScope

from weather_api.api import state
from weather_api.api.paths import API_V1_PREFIX
from weather_api.api.problems import domain_error_response
from weather_api.errors import DomainError, ForbiddenError, RateLimitedError, UnauthorizedError
from weather_api.security.api_keys import API_KEY_HEADER, ApiKey, Scope, verify_api_key
from weather_api.security.rate_limit import RateLimiter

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


def authenticate(presented: str | None, keys: Sequence[ApiKey]) -> ApiKey:
    """Return the matching key, or raise 401 (same response for missing and invalid)."""
    key = verify_api_key(presented or "", keys)
    if key is None:
        msg = "A valid API key is required."
        raise UnauthorizedError(msg)
    return key


def check_api_key(method: str, presented: str | None, keys: Sequence[ApiKey]) -> ApiKey:
    """Return the matching key, or raise 401 (missing/invalid) or 403 (scope)."""
    key = authenticate(presented, keys)
    require_scope(key, method)
    return key


def require_scope(key: ApiKey, method: str) -> None:
    """Raise 403 unless the key has the scope this HTTP method needs."""
    required = SCOPE_BY_METHOD.get(method)
    if required is None:
        msg = f"Method {method} is not permitted for API keys."
        raise ForbiddenError(msg)
    if required not in key.scopes:
        msg = f"This API key lacks the '{required}' scope."
        raise ForbiddenError(msg)


def _is_protected(path: str) -> bool:
    return path == API_V1_PREFIX or path.startswith(API_V1_PREFIX + "/")


@dataclass(frozen=True, slots=True)
class RateLimits:
    """Requests per minute: per API key and scope, and per client IP for failed auth."""

    per_scope: Mapping[Scope, int]
    unauthenticated: int


class ApiKeyMiddleware:
    """Pure ASGI. Must sit inside RequestIdMiddleware so rejections carry a request id.

    Also enforces rate limits (ADR-0005), because this is where the caller is identified:

    - every request with a valid key spends from its (key, scope) bucket *before* the scope
      check, so a key's 403s are limited too;
    - a failed authentication spends from its client IP's bucket, so guessing or flooding
      with bad keys turns into 429s and varying the bad key doesn't help;
    - key buckets and IP buckets live in separate tables: churning through many IPs can't
      evict (and so reset) a throttled key's bucket. A valid key is never blocked by bad
      keys from the same IP.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        keys: Sequence[ApiKey],
        limits: RateLimits | None = None,
        key_limiter: RateLimiter | None = None,
        ip_limiter: RateLimiter | None = None,
    ) -> None:
        self.app = app
        self.keys = tuple(keys)
        self.limits = limits
        # Finite key space (configured keys x scopes): unbounded, never evicted.
        self.key_limiter = key_limiter if key_limiter is not None else RateLimiter(max_buckets=None)
        # Unbounded key space (client IPs): bounded LRU table.
        self.ip_limiter = ip_limiter if ip_limiter is not None else RateLimiter()

    async def __call__(self, scope: AsgiScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _is_protected(scope["path"]):
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        try:
            key = authenticate(request.headers.get(API_KEY_HEADER), self.keys)
            self._spend_key_budget(key, request.method)
            require_scope(key, request.method)
        except UnauthorizedError as exc:
            rejection = self._spend_ip_budget(scope) or exc
            await domain_error_response(request, rejection)(scope, receive, send)
            return
        except DomainError as exc:
            # Respond without calling the app: the body is never read.
            await domain_error_response(request, exc)(scope, receive, send)
            return

        scope.setdefault("state", {})[state.API_KEY_ID] = key.key_id
        await self.app(scope, receive, send)

    def _spend_key_budget(self, key: ApiKey, method: str) -> None:
        """One token from the (key, scope) bucket; raises 429 when it is empty."""
        if self.limits is None:
            return
        # Methods without a scope (403 below) are charged to the key's read budget.
        scope = SCOPE_BY_METHOD.get(method, Scope.READ)
        decision = self.key_limiter.hit(
            f"key:{key.key_id}:{scope}", per_minute=self.limits.per_scope[scope]
        )
        if not decision.allowed:
            raise RateLimitedError(decision.retry_after_s)

    def _spend_ip_budget(self, scope: AsgiScope) -> RateLimitedError | None:
        """After a failed authentication: one token from the client IP's bucket."""
        if self.limits is None:
            return None
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        decision = self.ip_limiter.hit(f"ip:{ip}", per_minute=self.limits.unauthenticated)
        return None if decision.allowed else RateLimitedError(decision.retry_after_s)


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
