import pytest
from fastapi.testclient import TestClient

from weather_api.config import Settings
from weather_api.main import create_app

pytestmark = [pytest.mark.integration]


def test_readyz_returns_ready_when_database_reachable(migrated_db: Settings) -> None:
    with TestClient(create_app(migrated_db)) as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
