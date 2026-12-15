"""X-Request-ID: accept a well-formed UUID from the caller, otherwise generate one."""

import uuid

import pytest
from fastapi.testclient import TestClient

HEADER = "X-Request-ID"


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def test_generates_request_id_when_absent(client: TestClient) -> None:
    response = client.get("/healthz")

    assert _is_uuid(response.headers[HEADER])


def test_generated_ids_are_unique(client: TestClient) -> None:
    ids = {client.get("/healthz").headers[HEADER] for _ in range(5)}

    assert len(ids) == 5


def test_echoes_well_formed_request_id(client: TestClient) -> None:
    request_id = str(uuid.uuid4())

    response = client.get("/healthz", headers={HEADER: request_id})

    assert response.headers[HEADER] == request_id


def test_normalises_uppercase_uuid(client: TestClient) -> None:
    request_id = str(uuid.uuid4())

    response = client.get("/healthz", headers={HEADER: request_id.upper()})

    assert response.headers[HEADER] == request_id


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-uuid",
        "1234",
        "x" * 200,
        "<script>alert(1)</script>",
        "00000000-0000-0000-0000-000000000000; rm -rf /",
        "{12345678-1234-5678-1234-567812345678}",  # braces are accepted by uuid.UUID
        "urn:uuid:12345678-1234-5678-1234-567812345678",
    ],
)
def test_replaces_malformed_request_id(client: TestClient, bad: str) -> None:
    response = client.get("/healthz", headers={HEADER: bad})

    returned = response.headers[HEADER]
    assert returned != bad
    assert _is_uuid(returned)


def test_request_id_on_error_responses(client: TestClient) -> None:
    request_id = str(uuid.uuid4())

    response = client.get("/nope", headers={HEADER: request_id})

    assert response.status_code == 404
    assert response.headers[HEADER] == request_id
    assert response.json()["instance"] == f"urn:uuid:{request_id}"
