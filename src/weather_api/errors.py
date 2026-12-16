"""Domain exceptions.

Services raise these; ``weather_api.api.problems`` turns them into RFC 9457
``application/problem+json`` responses. Nothing here knows about HTTP frameworks, but each
class carries the status and problem type it maps to, so the mapping lives in one place.

``detail`` is shown to clients: it must be written for them and never include internals.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import ClassVar

PROBLEM_TYPE_PREFIX = "urn:weather-api:problem:"
ABOUT_BLANK = "about:blank"


@dataclass(frozen=True, slots=True)
class FieldError:
    """One invalid input: where it is and what's wrong. Never the rejected value itself."""

    loc: tuple[str | int, ...]
    msg: str


class DomainError(Exception):
    status: ClassVar[int] = 500
    title: ClassVar[str] = "Internal Server Error"
    # None -> "about:blank": the HTTP status says it all (RFC 9457 §4.2.1).
    type_slug: ClassVar[str | None] = None
    # Extra response headers this error requires (e.g. WWW-Authenticate on 401).
    headers: ClassVar[MappingProxyType[str, str]] = MappingProxyType({})

    def __init__(
        self,
        detail: str,
        *,
        errors: Sequence[FieldError] = (),
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.errors = tuple(errors)
        # The class's fixed headers plus any this occurrence needs (e.g. Retry-After).
        self.response_headers = {**type(self).headers, **(headers or {})}

    @classmethod
    def type_uri(cls) -> str:
        return PROBLEM_TYPE_PREFIX + cls.type_slug if cls.type_slug else ABOUT_BLANK


class NotFoundError(DomainError):
    status = 404
    title = "Not Found"
    type_slug = "not-found"


class UnauthorizedError(DomainError):
    """Missing or invalid credentials. One message for both, so callers can't probe keys."""

    status = 401
    title = "Unauthorized"
    type_slug = "unauthorized"
    # RFC 9110 §15.5.2: a 401 must say how to authenticate.
    headers = MappingProxyType({"WWW-Authenticate": 'ApiKey header="X-API-Key"'})


class ForbiddenError(DomainError):
    """Valid credentials without the required permission."""

    status = 403
    title = "Forbidden"
    type_slug = "forbidden"


class RateLimitedError(DomainError):
    status = 429
    title = "Too Many Requests"
    type_slug = "rate-limited"

    def __init__(self, retry_after_s: int) -> None:
        super().__init__(
            f"Rate limit exceeded; retry after {retry_after_s} s.",
            headers={"Retry-After": str(retry_after_s)},
        )


class ConflictError(DomainError):
    status = 409
    title = "Conflict"
    type_slug = "conflict"


class DomainValidationError(DomainError):
    """Input that is well-formed but violates a business rule (e.g. an invalid date range).

    Shares its problem type with request-schema validation errors, so clients handle every
    422 the same way.
    """

    status = 422
    title = "Unprocessable Content"
    type_slug = "validation"


class ServiceUnavailableError(DomainError):
    status = 503
    title = "Service Unavailable"
