from fastapi.testclient import TestClient

from weather_api.config import Settings
from weather_api.main import create_app


def test_healthz_returns_ok(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_healthz_does_not_need_the_database(client: TestClient) -> None:
    # The fixture's database is unreachable; liveness must not depend on it.
    assert client.get("/healthz").status_code == 200


def test_readyz_returns_503_problem_when_database_unreachable(client: TestClient) -> None:
    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body == {
        "type": "about:blank",
        "title": "Service Unavailable",
        "status": 503,
        "detail": "Database is not reachable.",
        "instance": f"urn:uuid:{response.headers['x-request-id']}",
    }


def test_readyz_503_does_not_leak_connection_details(client: TestClient) -> None:
    text = client.get("/readyz").text

    for leak in ("127.0.0.1", "nobody", "asyncpg", "Traceback", "Error"):
        assert leak not in text


def test_docs_can_be_disabled(settings: Settings) -> None:
    no_docs = settings.model_copy(update={"docs_enabled": False})
    with TestClient(create_app(no_docs)) as c:
        assert c.get("/docs").status_code == 404
        assert c.get("/openapi.json").status_code == 404
