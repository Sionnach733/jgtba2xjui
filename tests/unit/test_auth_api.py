"""API-key authentication and scope authorisation on /api/v1 (NFR4).

The database is unreachable here: every outcome below is decided before any query runs.
"""

import logging
from collections.abc import Iterator

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tests.conftest import FULL_KEY, INGEST_KEY, READ_KEY
from weather_api.api.paths import API_V1_PREFIX
from weather_api.api.v1 import router as v1_router
from weather_api.config import Settings
from weather_api.main import create_app
from weather_api.security.api_keys import API_KEY_HEADER

PROBLEM_JSON = "application/problem+json"
WRONG_KEY = "wxk_" + "A" * 43


def _key(value: str) -> dict[str, str]:
    return {API_KEY_HEADER: value}


# --- 401: missing or invalid key -------------------------------------------------------


@pytest.mark.parametrize("headers", [{}, _key(WRONG_KEY), _key(""), _key("x" * 5_000)])
def test_missing_or_invalid_key_is_401(anon_client: TestClient, headers: dict[str, str]) -> None:
    response = anon_client.get("/api/v1/sensors", headers=headers)

    assert response.status_code == 401
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.headers["www-authenticate"] == 'ApiKey header="X-API-Key"'
    body = response.json()
    assert body["type"] == "urn:weather-api:problem:unauthorized"
    assert body["detail"] == "A valid API key is required."


def test_missing_and_invalid_key_responses_are_indistinguishable(anon_client: TestClient) -> None:
    missing = anon_client.get("/api/v1/sensors").json()
    invalid = anon_client.get("/api/v1/sensors", headers=_key(WRONG_KEY)).json()

    missing.pop("instance")
    invalid.pop("instance")
    assert missing == invalid


def test_auth_runs_before_body_validation(anon_client: TestClient) -> None:
    # An unauthenticated caller learns nothing about the request schema.
    response = anon_client.post("/api/v1/sensors", json={"id": "bad id"})

    assert response.status_code == 401


def test_presented_key_is_never_logged(
    anon_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    anon_client.get("/api/v1/sensors", headers=_key(WRONG_KEY))

    assert WRONG_KEY not in caplog.text


# --- 403: valid key, wrong scope ---------------------------------------------------------


def test_read_only_key_cannot_ingest(anon_client: TestClient) -> None:
    response = anon_client.post(
        "/api/v1/sensors", json={"id": "s1", "name": "n"}, headers=_key(READ_KEY)
    )

    assert response.status_code == 403
    body = response.json()
    assert body["type"] == "urn:weather-api:problem:forbidden"
    assert body["detail"] == "This API key lacks the 'ingest' scope."


def test_ingest_only_key_cannot_read(anon_client: TestClient) -> None:
    response = anon_client.get("/api/v1/sensors", headers=_key(INGEST_KEY))

    assert response.status_code == 403
    assert response.json()["detail"] == "This API key lacks the 'read' scope."


# --- allowed: auth passes, so the request reaches validation -----------------------------


@pytest.mark.parametrize(
    ("method", "key"),
    [("GET", READ_KEY), ("GET", FULL_KEY), ("POST", INGEST_KEY), ("POST", FULL_KEY)],
)
def test_key_with_scope_reaches_validation(anon_client: TestClient, method: str, key: str) -> None:
    if method == "GET":
        response = anon_client.get("/api/v1/sensors", params={"limit": 0}, headers=_key(key))
    else:
        response = anon_client.post("/api/v1/sensors", json={"id": "bad id"}, headers=_key(key))

    assert response.status_code == 422


def test_health_endpoints_stay_open(anon_client: TestClient) -> None:
    assert anon_client.get("/healthz").status_code == 200
    assert anon_client.get("/readyz").status_code == 503  # unreachable DB, but not 401


def test_no_configured_keys_fails_closed(settings: Settings) -> None:
    no_keys = settings.model_copy(update={"api_keys": SecretStr("")})
    with TestClient(create_app(no_keys)) as c:
        assert c.get("/api/v1/sensors", headers=_key(FULL_KEY)).status_code == 401


# --- every /api/v1 route is protected ----------------------------------------------------


def test_every_api_v1_route_requires_a_key(settings: Settings) -> None:
    app = create_app(settings)
    # The OpenAPI paths are the public route list (FastAPI wraps included routers, so
    # app.routes doesn't flatten them).
    operations = [
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        if path.startswith(API_V1_PREFIX)
        for method in item
    ]
    assert len(operations) >= 3, operations

    with TestClient(app) as anon:
        for method, path in operations:
            response = anon.request(method, path.replace("{sensor_id}", "s1"))
            assert response.status_code == 401, f"{method} {path} is not protected"


# --- key_id reaches server-side logs ---------------------------------------------------------


@pytest.fixture
def crashing_client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    boom = APIRouter(dependencies=v1_router.dependencies)

    @boom.get("/api/v1/_boom")
    async def _boom() -> None:
        msg = "kaboom"
        raise RuntimeError(msg)

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_key_id_not_key_is_in_error_log(
    crashing_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = crashing_client.get("/api/v1/_boom", headers=_key(FULL_KEY))

    assert response.status_code == 500
    assert "key_id=admin" in caplog.text
    assert FULL_KEY not in caplog.text


# --- OpenAPI ----------------------------------------------------------------------------------


def test_openapi_declares_api_key_scheme_on_v1_only(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()

    schemes = spec["components"]["securitySchemes"]
    assert schemes == {"ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}}
    assert spec["paths"]["/api/v1/sensors"]["get"]["security"] == [{"ApiKey": []}]
    assert "security" not in spec["paths"]["/healthz"]["get"]
    responses = spec["paths"]["/api/v1/sensors"]["post"]["responses"]
    assert {"401", "403"} <= set(responses)


# --- enforced before routing and before the body is read (code review on #27) ---------------


def test_malformed_json_without_key_is_401_not_422(anon_client: TestClient) -> None:
    response = anon_client.post(
        "/api/v1/sensors", content=b"{bad", headers={"content-type": "application/json"}
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/metrics/stats"),  # route that doesn't exist (yet)
        ("GET", "/api/v1/nope/deeper"),
        ("DELETE", "/api/v1/sensors"),  # method that isn't allowed
        ("GET", "/api/v1"),
    ],
)
def test_unknown_paths_and_methods_without_key_are_401(
    anon_client: TestClient, method: str, path: str
) -> None:
    response = anon_client.request(method, path)

    assert response.status_code == 401
    assert "allow" not in response.headers


def test_unknown_path_with_valid_key_is_404(anon_client: TestClient) -> None:
    assert anon_client.get("/api/v1/nope", headers=_key(READ_KEY)).status_code == 404


def test_prefix_match_is_exact(anon_client: TestClient) -> None:
    # "/api/v1x" is not under /api/v1; it is simply an unknown route.
    assert anon_client.get("/api/v1x/sensors").status_code == 404


def test_rejected_request_carries_request_id(anon_client: TestClient) -> None:
    response = anon_client.get("/api/v1/sensors")

    assert response.json()["instance"] == f"urn:uuid:{response.headers['x-request-id']}"
