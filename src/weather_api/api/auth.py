"""API-key authentication and scope authorisation for /api/v1 (NFR4).

Applied once, as a dependency of the /api/v1 parent router, so a new route can't be added
without it. The required scope comes from the HTTP method: reads need ``read``, writes need
``ingest``, and any other method is refused.
"""

from types import MappingProxyType
from typing import Annotated

from fastapi import Request, Security
from fastapi.security import APIKeyHeader

from weather_api.errors import ForbiddenError, UnauthorizedError
from weather_api.security.api_keys import API_KEY_HEADER, ApiKey, Scope, verify_api_key

API_KEY_ID_STATE_KEY = "api_key_id"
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

# auto_error=False: we raise our own 401 (problem+json, same body for missing and invalid).
# Declaring it via Security() also publishes the scheme in OpenAPI.
_api_key_header = APIKeyHeader(name=API_KEY_HEADER, scheme_name="ApiKey", auto_error=False)


async def authorize(
    request: Request, presented: Annotated[str | None, Security(_api_key_header)]
) -> ApiKey:
    configured: tuple[ApiKey, ...] = getattr(request.app.state, API_KEYS_STATE_KEY, ())
    key = verify_api_key(presented or "", configured)
    if key is None:
        msg = "A valid API key is required."
        raise UnauthorizedError(msg)

    # The key id (never the key) is available to logging from here on.
    setattr(request.state, API_KEY_ID_STATE_KEY, key.key_id)

    required = SCOPE_BY_METHOD.get(request.method)
    if required is None:
        msg = f"Method {request.method} is not permitted for API keys."
        raise ForbiddenError(msg)
    if required not in key.scopes:
        msg = f"This API key lacks the '{required}' scope."
        raise ForbiddenError(msg)
    return key
