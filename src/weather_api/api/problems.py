"""RFC 9457 problem details: one response format for every error (NFR2).

Rules enforced here:
- ``instance`` is ``urn:uuid:<request id>``: identifies this occurrence and correlates with
  logs, without echoing the (attacker-controlled) request path.
- Validation errors list ``loc`` and ``msg`` only, never the rejected input value.
- Unhandled exceptions become a generic 500; the details go to the server log only.
"""

import logging
import uuid
from http import HTTPStatus
from typing import Annotated, Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from weather_api.api import state
from weather_api.api.request_id import REQUEST_ID_HEADER
from weather_api.api.security_headers import SECURITY_HEADERS
from weather_api.errors import (
    ABOUT_BLANK,
    DomainError,
    DomainValidationError,
    FieldError,
)

logger = logging.getLogger(__name__)

PROBLEM_JSON = "application/problem+json"
MAX_LOC_SEGMENT_LEN = 64
MAX_REPORTED_ERRORS = 20
# Some Pydantic messages quote fragments of the input (e.g. UUID parsing); cap them.
MAX_MSG_LEN = 200
FALLBACK_TITLE = "Error"


class ProblemFieldError(BaseModel):
    loc: list[str | int]
    msg: str


class Problem(BaseModel):
    """OpenAPI schema for error responses."""

    type: str = Field(examples=["urn:weather-api:problem:validation"])
    title: str = Field(examples=["Unprocessable Content"])
    status: int = Field(examples=[422])
    detail: str = Field(examples=["The request is invalid."])
    instance: str = Field(examples=["urn:uuid:3f0e8c4a-6a2b-4c55-9b1e-0d2f6c1a7e90"])
    errors: Annotated[list[ProblemFieldError] | None, Field(default=None)] = None


def problem_doc(description: str) -> dict[str, Any]:
    """OpenAPI ``responses`` entry for an error documented as problem+json."""
    return {"model": Problem, "content": {PROBLEM_JSON: {}}, "description": description}


# Registered on the app so every route documents problem+json (and FastAPI skips its own
# HTTPValidationError schema for 422).
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: problem_doc("Validation error"),
    500: problem_doc("Internal error"),
}


def _request_id(request: Request) -> str:
    request_id = getattr(request.state, state.REQUEST_ID, None)
    # Always set by RequestIdMiddleware; the fallback only guards misconfiguration.
    return request_id if isinstance(request_id, str) else str(uuid.uuid4())


def problem_response(
    request: Request,
    *,
    status: int,
    title: str,
    detail: str,
    type_uri: str = ABOUT_BLANK,
    errors: tuple[FieldError, ...] = (),
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = _request_id(request)
    body: dict[str, Any] = {
        "type": type_uri,
        "title": title,
        "status": status,
        "detail": detail,
        "instance": f"urn:uuid:{request_id}",
    }
    if errors:
        body["errors"] = [{"loc": list(e.loc), "msg": e.msg} for e in errors]
    # Set explicitly: the 500 handler runs in Starlette's outermost error middleware, outside
    # our request-id and security-header middlewares' send wrappers.
    all_headers = {**SECURITY_HEADERS, **(headers or {}), REQUEST_ID_HEADER: request_id}
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=all_headers)


def _safe_loc_segment(segment: object) -> str | int:
    if isinstance(segment, int):
        return segment
    # Dict keys from the request body appear in loc; bound them so a huge key can't
    # bloat the response.
    return str(segment)[:MAX_LOC_SEGMENT_LEN]


def _field_errors(exc: RequestValidationError) -> tuple[FieldError, ...]:
    return tuple(
        FieldError(
            loc=tuple(_safe_loc_segment(s) for s in err.get("loc", ())),
            msg=str(err.get("msg", "Invalid value."))[:MAX_MSG_LEN],
        )
        for err in exc.errors()[:MAX_REPORTED_ERRORS]
    )


def domain_error_response(request: Request, exc: DomainError) -> JSONResponse:
    return problem_response(
        request,
        status=exc.status,
        title=exc.title,
        detail=exc.detail,
        type_uri=exc.type_uri(),
        errors=exc.errors,
        headers=exc.response_headers or None,
    )


async def _domain_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, DomainError):  # registered for DomainError only
        raise exc
    return domain_error_response(request, exc)


async def _request_validation_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):  # registered for this type only
        raise exc
    return problem_response(
        request,
        status=DomainValidationError.status,
        title=DomainValidationError.title,
        detail="The request is invalid. See 'errors' for details.",
        type_uri=DomainValidationError.type_uri(),
        errors=_field_errors(exc),
    )


async def _http_exception(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # registered for this type only
        raise exc
    try:
        phrase = HTTPStatus(exc.status_code).phrase
    except ValueError:  # non-standard codes such as 499 have no registered phrase
        phrase = FALLBACK_TITLE
    # Starlette's own details are just the phrase; ours would be set deliberately.
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail != phrase else ""
    return problem_response(
        request,
        status=exc.status_code,
        title=phrase,
        detail=detail or f"{phrase}.",
        headers=dict(exc.headers) if exc.headers else None,  # e.g. Allow on 405
    )


async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    request_id = _request_id(request)
    # Set by the auth dependency on /api/v1 routes: the key's id, never the key itself.
    key_id = getattr(request.state, state.API_KEY_ID, None) or "-"
    # Full traceback to the server log only; the client gets the request id to quote.
    logger.error("Unhandled exception (request_id=%s, key_id=%s)", request_id, key_id, exc_info=exc)
    return problem_response(
        request,
        status=500,
        title="Internal Server Error",
        detail=f"An unexpected error occurred. Quote request id {request_id} when reporting it.",
    )


def _move_problem_schemas(spec: dict[str, Any]) -> None:
    """FastAPI files a response ``model`` under the route's default ``application/json``.

    Error responses are sent as ``application/problem+json``, so move the schema there:
    otherwise generated clients see the errors as untyped.
    """
    for path_item in spec.get("paths", {}).values():
        for operation in path_item.values():
            for response in operation.get("responses", {}).values():
                content = response.get("content", {})
                if PROBLEM_JSON in content and "application/json" in content:
                    content[PROBLEM_JSON] = content.pop("application/json")


def install_problem_openapi(app: FastAPI) -> None:
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        spec = generate()  # also cached as app.openapi_schema (same dict, edited in place)
        _move_problem_schemas(spec)
        return spec

    # FastAPI's documented way to customise the schema is to replace app.openapi.
    app.openapi = openapi  # type: ignore[method-assign]  # documented FastAPI override


def register_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(RequestValidationError, _request_validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_exception)
    app.add_exception_handler(Exception, _unhandled)
