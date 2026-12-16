"""Request body size limit (NFR1): 413 problem+json before the body is parsed."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from tests.conftest import FULL_KEY, UNREACHABLE_DATABASE_URL
from weather_api.api.schemas import MAX_BATCH_SIZE
from weather_api.config import Settings
from weather_api.domain.metrics import METRICS
from weather_api.main import create_app
from weather_api.security.api_keys import API_KEY_HEADER

LIMIT = 256 * 1024
URL = "/api/v1/sensors"
JSON = {"content-type": "application/json"}


def _padded_json(size: int) -> bytes:
    """A syntactically valid JSON body of exactly `size` bytes (padded with whitespace)."""
    core = b'{"id": "x"}'
    return core[:-1] + b" " * (size - len(core)) + b"}"


def _chunks(body: bytes, chunk: int = 16 * 1024) -> Iterator[bytes]:
    # A generator body makes httpx send Transfer-Encoding: chunked (no Content-Length).
    for i in range(0, len(body), chunk):
        yield body[i : i + chunk]


def test_default_limit_is_256_kib(settings: Settings) -> None:
    assert settings.max_request_body_bytes == LIMIT


@pytest.mark.parametrize("value", [0, 1023, 10 * 1024 * 1024 + 1])
def test_limit_setting_is_bounded(value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(database_url=SecretStr(UNREACHABLE_DATABASE_URL), max_request_body_bytes=value)


def test_content_length_over_limit_is_413_problem(client: TestClient) -> None:
    response = client.post(URL, content=_padded_json(LIMIT + 1), headers=JSON)

    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["title"] == "Content Too Large"
    assert body["detail"] == f"Request body exceeds {LIMIT} bytes."
    assert body["instance"] == f"urn:uuid:{response.headers['x-request-id']}"


def test_body_at_limit_is_accepted_for_parsing(client: TestClient) -> None:
    response = client.post(URL, content=_padded_json(LIMIT), headers=JSON)

    # Parsed and validated (missing "name"): the size check let it through.
    assert response.status_code == 422


def test_streamed_body_over_limit_is_413(client: TestClient) -> None:
    response = client.post(URL, content=_chunks(_padded_json(LIMIT + 1)), headers=JSON)

    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"


def test_streamed_body_under_limit_is_parsed(client: TestClient) -> None:
    response = client.post(URL, content=_chunks(_padded_json(LIMIT // 2)), headers=JSON)

    assert response.status_code == 422


def test_anonymous_oversized_request_still_gets_401(anon_client: TestClient) -> None:
    # Authentication comes first: anonymous callers learn nothing, not even the size limit.
    response = anon_client.post(URL, content=_padded_json(LIMIT + 1), headers=JSON)

    assert response.status_code == 401


def test_limit_is_configurable(settings: Settings) -> None:
    small = settings.model_copy(update={"max_request_body_bytes": 2048})
    with TestClient(create_app(small), headers={API_KEY_HEADER: FULL_KEY}) as c:
        assert c.post(URL, content=_padded_json(2049), headers=JSON).status_code == 413
        assert c.post(URL, content=_padded_json(2048), headers=JSON).status_code == 422


def test_worst_case_batch_fits_the_limit() -> None:
    # Largest legitimate batch: 500 items, every metric, long values, pretty-printed.
    now = datetime.now(UTC)
    item = {
        "recorded_at": (now - timedelta(days=30)).isoformat(timespec="microseconds"),
        "metrics": {m.value: -123.456789 if s.min < 0 else 1099.123456 for m, s in METRICS.items()},
    }
    body = json.dumps({"readings": [item] * MAX_BATCH_SIZE}, indent=2).encode()

    assert len(body) < LIMIT, f"{len(body)} bytes"
