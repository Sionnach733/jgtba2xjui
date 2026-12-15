"""RFC 9457 problem+json responses for every error path (NFR2)."""

import uuid
from collections.abc import Iterator
from typing import Annotated

import pytest
from fastapi import APIRouter, HTTPException, Query
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field, field_validator

from weather_api.config import Settings
from weather_api.errors import (
    ConflictError,
    DomainValidationError,
    FieldError,
    NotFoundError,
    ServiceUnavailableError,
)
from weather_api.main import create_app

PROBLEM_JSON = "application/problem+json"
INTERNAL_MARKER = "internal-only-detail-marker"


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: Annotated[float, Field(le=60)]


class Chatty(BaseModel):
    note: str

    @field_validator("note")
    @classmethod
    def _always_fails(cls, value: str) -> str:
        msg = "x" * 1_000
        raise ValueError(msg)


boom = APIRouter(prefix="/_test")


@boom.get("/nonstandard-status")
async def nonstandard_status() -> None:
    raise HTTPException(status_code=499, detail="Client closed request.")


@boom.post("/chatty")
async def chatty(payload: Chatty) -> Chatty:
    return payload


@boom.get("/not-found")
async def raise_not_found() -> None:
    raise NotFoundError("Sensor 'x' does not exist.")


@boom.get("/conflict")
async def raise_conflict() -> None:
    raise ConflictError("Sensor 'x' already exists.")


@boom.get("/domain-validation")
async def raise_domain_validation() -> None:
    raise DomainValidationError(
        "Date range is invalid.",
        errors=[FieldError(loc=("query", "to"), msg="Must be after from.")],
    )


@boom.get("/unavailable")
async def raise_unavailable() -> None:
    raise ServiceUnavailableError("Database is not reachable.")


@boom.get("/crash")
async def crash() -> None:
    msg = f"connection failed: {INTERNAL_MARKER} at /srv/app/db.py"
    raise RuntimeError(msg)


@boom.post("/body")
async def accept_body(payload: Payload) -> Payload:
    return payload


@boom.get("/query")
async def accept_query(limit: Annotated[int, Query(ge=1, le=100)]) -> int:
    return limit


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    app.include_router(boom)
    # raise_server_exceptions=False: assert on the 500 response a real client would get.
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _assert_problem(response_json: dict[str, object], status: int) -> None:
    assert response_json["status"] == status
    assert isinstance(response_json["type"], str)
    assert isinstance(response_json["title"], str)
    assert isinstance(response_json["detail"], str)
    instance = response_json["instance"]
    assert isinstance(instance, str)
    assert instance.startswith("urn:uuid:")


DOMAIN_CASES = {
    "/_test/not-found": (
        404,
        "urn:weather-api:problem:not-found",
        "Not Found",
        "Sensor 'x' does not exist.",
    ),
    "/_test/conflict": (
        409,
        "urn:weather-api:problem:conflict",
        "Conflict",
        "Sensor 'x' already exists.",
    ),
    "/_test/unavailable": (
        503,
        "about:blank",
        "Service Unavailable",
        "Database is not reachable.",
    ),
}


@pytest.mark.parametrize("path", DOMAIN_CASES)
def test_domain_errors_map_to_problem_json(client: TestClient, path: str) -> None:
    status, type_, title, detail = DOMAIN_CASES[path]

    response = client.get(path)

    assert response.status_code == status
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    _assert_problem(body, status)
    assert (body["type"], body["title"], body["detail"]) == (type_, title, detail)
    assert "errors" not in body


def test_domain_validation_error_lists_field_errors(client: TestClient) -> None:
    response = client.get("/_test/domain-validation")

    assert response.status_code == 422
    body = response.json()
    _assert_problem(body, 422)
    assert body["type"] == "urn:weather-api:problem:validation"
    assert body["errors"] == [{"loc": ["query", "to"], "msg": "Must be after from."}]


def test_request_body_validation_is_problem_json_without_input_echo(client: TestClient) -> None:
    rejected = 987654.25
    response = client.post("/_test/body", json={"value": rejected, "extra_field": "sneaky"})

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    _assert_problem(body, 422)
    assert body["type"] == "urn:weather-api:problem:validation"
    locs = sorted(tuple(e["loc"]) for e in body["errors"])
    assert locs == [("body", "extra_field"), ("body", "value")]
    assert all(set(e) == {"loc", "msg"} for e in body["errors"])
    assert str(rejected) not in response.text
    assert "sneaky" not in response.text


def test_malformed_json_body_is_problem_json(client: TestClient) -> None:
    response = client.post(
        "/_test/body", content=b'{"value": ', headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    _assert_problem(response.json(), 422)


def test_query_validation_is_problem_json(client: TestClient) -> None:
    response = client.get("/_test/query", params={"limit": "0"})

    assert response.status_code == 422
    body = response.json()
    assert body["errors"][0]["loc"] == ["query", "limit"]


def test_very_long_loc_segments_are_truncated(client: TestClient) -> None:
    long_key = "k" * 5_000
    response = client.post("/_test/body", json={"value": 1, long_key: 1})

    assert response.status_code == 422
    assert long_key not in response.text
    assert len(response.text) < 1_000


def test_unhandled_exception_is_generic_500(client: TestClient) -> None:
    response = client.get("/_test/crash", headers={"X-Request-ID": str(uuid.uuid4())})

    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    _assert_problem(body, 500)
    assert body["type"] == "about:blank"
    assert body["title"] == "Internal Server Error"
    for leak in (INTERNAL_MARKER, "RuntimeError", "Traceback", "/srv/app", ".py"):
        assert leak not in response.text


def test_unhandled_exception_carries_request_id_and_is_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    request_id = str(uuid.uuid4())

    response = client.get("/_test/crash", headers={"X-Request-ID": request_id})

    assert response.headers["x-request-id"] == request_id
    assert response.json()["instance"] == f"urn:uuid:{request_id}"
    assert request_id in response.json()["detail"]
    logged = [r for r in caplog.records if r.levelname == "ERROR"]
    assert logged, "unhandled exception must be logged server-side"
    assert logged[-1].exc_info is not None
    assert request_id in logged[-1].getMessage()


def test_unknown_route_is_problem_json(client: TestClient) -> None:
    response = client.get("/definitely/not/here")

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    _assert_problem(body, 404)
    assert body["type"] == "about:blank"
    assert "/definitely/not/here" not in response.text


def test_wrong_method_is_problem_json_with_allow_header(client: TestClient) -> None:
    response = client.delete("/healthz")

    assert response.status_code == 405
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.headers["allow"] == "GET"
    _assert_problem(response.json(), 405)


PROBLEM_CONTENT = {PROBLEM_JSON: {"schema": {"$ref": "#/components/schemas/Problem"}}}


@pytest.mark.parametrize(
    ("path", "method", "status"),
    [("/_test/body", "post", "422"), ("/_test/body", "post", "500"), ("/readyz", "get", "503")],
)
def test_openapi_documents_problem_schema_under_problem_json(
    client: TestClient, path: str, method: str, status: str
) -> None:
    spec = client.get("/openapi.json").json()

    # The schema must sit under the media type actually sent, and only there.
    assert spec["paths"][path][method]["responses"][status]["content"] == PROBLEM_CONTENT
    assert "Problem" in spec["components"]["schemas"]
    assert "HTTPValidationError" not in spec["components"]["schemas"]


def test_success_responses_stay_application_json(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()

    assert "application/json" in spec["paths"]["/healthz"]["get"]["responses"]["200"]["content"]


def test_nonstandard_http_status_keeps_status_and_detail(client: TestClient) -> None:
    response = client.get("/_test/nonstandard-status")

    assert response.status_code == 499
    body = response.json()
    _assert_problem(body, 499)
    assert body["title"] == "Error"
    assert body["detail"] == "Client closed request."


def test_validation_messages_are_length_capped(client: TestClient) -> None:
    response = client.post("/_test/chatty", json={"note": "hi"})

    assert response.status_code == 422
    (error,) = response.json()["errors"]
    assert len(error["msg"]) <= 200
