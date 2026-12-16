"""Security headers on every response, and no CORS (NFR4)."""

from collections.abc import Iterator

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from httpx2 import Response

from weather_api.config import Settings
from weather_api.main import create_app

STRICT_CSP = "default-src 'none'; frame-ancestors 'none'"
COMMON = {
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
}


def _assert_security_headers(response: Response, csp: str = STRICT_CSP) -> None:
    for name, value in COMMON.items():
        assert response.headers.get(name) == value, name
    assert response.headers.get("content-security-policy") == csp


@pytest.fixture
def crashing_client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    boom = APIRouter()

    @boom.get("/_boom")
    async def _boom() -> None:
        msg = "kaboom"
        raise RuntimeError(msg)

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/healthz", 200),
        ("GET", "/readyz", 503),
        ("GET", "/openapi.json", 200),
        ("GET", "/nope", 404),
        ("DELETE", "/healthz", 405),
        ("GET", "/api/v1/sensors?limit=0", 422),
    ],
)
def test_headers_on_every_kind_of_response(
    client: TestClient, method: str, path: str, status: int
) -> None:
    response = client.request(method, path)

    assert response.status_code == status
    _assert_security_headers(response)


def test_headers_on_401(anon_client: TestClient) -> None:
    response = anon_client.get("/api/v1/sensors")

    assert response.status_code == 401
    _assert_security_headers(response)


def test_headers_on_413(client: TestClient) -> None:
    response = client.post("/api/v1/sensors", content=b"{" + b" " * 300_000 + b"}")

    assert response.status_code == 413
    _assert_security_headers(response)


def test_headers_on_unhandled_500(crashing_client: TestClient) -> None:
    # 500s are sent by Starlette's outermost error middleware, outside ours.
    response = crashing_client.get("/_boom")

    assert response.status_code == 500
    _assert_security_headers(response)


def test_docs_get_a_relaxed_csp_that_still_forbids_framing(client: TestClient) -> None:
    response = client.get("/docs")

    assert response.status_code == 200
    csp = response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'" in csp
    assert "connect-src 'self'" in csp
    # Every external resource the Swagger page loads is allowed by the policy.
    for url in ("https://cdn.jsdelivr.net/", "https://fastapi.tiangolo.com/"):
        assert url in response.text
        assert url.rstrip("/") in csp


def test_docs_csp_does_not_leak_to_other_paths(client: TestClient) -> None:
    for path in ("/docsx", "/api/v1/docs", "/openapi.json"):
        assert client.get(path).headers["content-security-policy"] == STRICT_CSP


def test_docs_path_is_strict_when_docs_are_disabled(settings: Settings) -> None:
    no_docs = settings.model_copy(update={"docs_enabled": False})
    with TestClient(create_app(no_docs)) as c:
        response = c.get("/docs")

    assert response.status_code == 404
    _assert_security_headers(response)


def test_no_cors_headers_for_cross_origin_requests(client: TestClient) -> None:
    origin = {"Origin": "https://evil.example"}

    simple = client.get("/healthz", headers=origin)
    preflight = client.options(
        "/api/v1/sensors",
        headers={**origin, "Access-Control-Request-Method": "POST"},
    )

    for response in (simple, preflight):
        assert not any(h.startswith("access-control-") for h in response.headers)
