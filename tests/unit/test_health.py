from fastapi.testclient import TestClient

from weather_api.config import Settings
from weather_api.main import create_app


def test_healthz_returns_ok(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_docs_can_be_disabled() -> None:
    with TestClient(create_app(Settings(environment="test", docs_enabled=False))) as c:
        assert c.get("/docs").status_code == 404
        assert c.get("/openapi.json").status_code == 404
