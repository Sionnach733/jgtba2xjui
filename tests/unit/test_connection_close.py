"""Early responses close the connection (code review on #31).

If a response is sent before the request body has been read (401, 405, 404, 413...), the
server would otherwise keep the connection and silently drain the rest of the upload, which
for a never-ending chunked body means forever. ``Connection: close`` makes it hang up instead.
"""

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message

from tests.conftest import FULL_KEY
from weather_api.config import Settings
from weather_api.main import create_app
from weather_api.security.api_keys import API_KEY_HEADER

BIG = b"{" + b" " * 300_000 + b"}"
JSON = {"content-type": "application/json"}


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("POST", "/api/v1/sensors", 401),  # anonymous: rejected before the body is read
        ("POST", "/healthz", 405),  # wrong method on an open route
        ("POST", "/nope", 404),
    ],
)
def test_early_rejection_with_unread_body_closes_connection(
    anon_client: TestClient, method: str, path: str, status: int
) -> None:
    response = anon_client.request(method, path, content=b'{"a": 1}', headers=JSON)

    assert response.status_code == status
    assert response.headers["connection"] == "close"


def test_413_on_declared_length_closes_connection(client: TestClient) -> None:
    response = client.post("/api/v1/sensors", content=BIG, headers=JSON)

    assert response.status_code == 413
    assert response.headers["connection"] == "close"


@pytest.mark.anyio
async def test_413_on_streamed_body_closes_connection(settings: Settings) -> None:
    # TestClient buffers generator bodies into one message, so drive the ASGI app directly
    # with chunks the way uvicorn delivers a chunked upload (more_body=True until the end).
    app = create_app(settings)
    chunks = [b"{" + b" " * 16_383] * 40  # 640 KiB in 16 KiB chunks, never "finished"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/sensors",
        "raw_path": b"/api/v1/sensors",
        "root_path": "",
        "query_string": b"",
        "server": ("test", 80),
        "client": ("127.0.0.1", 1234),
        "headers": [
            (b"host", b"test"),
            (b"content-type", b"application/json"),
            (b"transfer-encoding", b"chunked"),
            (API_KEY_HEADER.lower().encode(), FULL_KEY.encode()),
        ],
    }
    pending = iter(chunks)
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": next(pending), "more_body": True}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)

    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    assert start["status"] == 413
    assert headers["connection"] == "close"


def test_fully_read_body_keeps_connection(client: TestClient) -> None:
    # The body was consumed (then failed validation): keep-alive is safe.
    response = client.post("/api/v1/sensors", json={"id": "bad id"})

    assert response.status_code == 422
    assert "connection" not in response.headers


def test_bodyless_requests_keep_connection(anon_client: TestClient) -> None:
    assert "connection" not in anon_client.get("/api/v1/sensors").headers
