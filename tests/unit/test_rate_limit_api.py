"""Rate limiting on /api/v1 (NFR4): per key and scope, per IP for failed auth."""

from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from tests.conftest import FULL_KEY, READ_KEY, UNREACHABLE_DATABASE_URL
from weather_api.api.auth import ApiKeyMiddleware, RateLimits
from weather_api.config import Settings
from weather_api.db.engine import get_session
from weather_api.main import create_app
from weather_api.security.api_keys import API_KEY_HEADER, Scope
from weather_api.security.rate_limit import RateLimiter

# Requests that pass auth and then fail validation: no database is needed.
READ_URL = "/api/v1/sensors?limit=0"
INGEST_URL = "/api/v1/sensors"


def _key(value: str) -> dict[str, str]:
    return {API_KEY_HEADER: value}


@pytest.fixture
def tight(settings: Settings) -> Iterator[TestClient]:
    limits = {
        "rate_limit_read_per_minute": 3,
        "rate_limit_ingest_per_minute": 2,
        "rate_limit_unauthenticated_per_minute": 2,
    }
    with TestClient(create_app(settings.model_copy(update=limits))) as c:
        yield c


def test_defaults(settings: Settings) -> None:
    assert settings.rate_limit_enabled is True
    assert settings.rate_limit_read_per_minute == 600
    assert settings.rate_limit_ingest_per_minute == 300
    assert settings.rate_limit_unauthenticated_per_minute == 60


@pytest.mark.parametrize("value", [0, 100_001])
def test_limits_are_bounded(value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(database_url=SecretStr(UNREACHABLE_DATABASE_URL), rate_limit_read_per_minute=value)


def test_exceeding_the_read_limit_is_429_problem_with_retry_after(tight: TestClient) -> None:
    statuses = [tight.get(READ_URL, headers=_key(READ_KEY)).status_code for _ in range(3)]
    response = tight.get(READ_URL, headers=_key(READ_KEY))

    assert statuses == [422, 422, 422]
    assert response.status_code == 429
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["retry-after"] == "20"  # 3/min -> one token per 20 s
    body = response.json()
    assert body["type"] == "urn:weather-api:problem:rate-limited"
    assert body["title"] == "Too Many Requests"
    assert body["instance"] == f"urn:uuid:{response.headers['x-request-id']}"


def test_scopes_have_separate_budgets(tight: TestClient) -> None:
    for _ in range(3):
        tight.get(READ_URL, headers=_key(FULL_KEY))
    assert tight.get(READ_URL, headers=_key(FULL_KEY)).status_code == 429

    # The same key can still ingest: reads and writes are limited separately.
    assert tight.post(INGEST_URL, json={}, headers=_key(FULL_KEY)).status_code == 422


def test_keys_have_separate_budgets(tight: TestClient) -> None:
    for _ in range(4):
        tight.get(READ_URL, headers=_key(READ_KEY))

    assert tight.get(READ_URL, headers=_key(FULL_KEY)).status_code == 422


def test_failed_authentication_is_limited_per_client_ip(tight: TestClient) -> None:
    statuses = [tight.get(READ_URL, headers=_key("wxk_wrong")).status_code for _ in range(3)]

    assert statuses == [401, 401, 429]


def test_invalid_keys_cannot_bypass_the_ip_limit_by_varying(tight: TestClient) -> None:
    statuses = [tight.get(READ_URL, headers=_key(f"wxk_guess_{i}")).status_code for i in range(3)]

    assert statuses == [401, 401, 429]


def test_valid_key_is_not_blocked_by_others_failing_from_the_same_ip(tight: TestClient) -> None:
    for _ in range(5):
        tight.get(READ_URL)

    assert tight.get(READ_URL, headers=_key(READ_KEY)).status_code == 422


def test_health_endpoints_are_never_limited(tight: TestClient) -> None:
    assert all(tight.get("/healthz").status_code == 200 for _ in range(20))


def test_limiting_can_be_disabled(settings: Settings) -> None:
    off = settings.model_copy(update={"rate_limit_enabled": False, "rate_limit_read_per_minute": 1})
    with TestClient(create_app(off)) as c:
        assert all(c.get(READ_URL, headers=_key(READ_KEY)).status_code == 422 for _ in range(5))


def test_429_is_documented_in_openapi(client: TestClient) -> None:
    operation = client.get("/openapi.json").json()["paths"]["/api/v1/sensors"]["get"]

    assert "429" in operation["responses"]


# --- code review on #35 -------------------------------------------------------------------------


def test_forbidden_requests_spend_the_keys_budget(tight: TestClient) -> None:
    # A read-only key POSTing gets 403s; they must still be limited.
    statuses = [
        tight.post(INGEST_URL, json={}, headers=_key(READ_KEY)).status_code for _ in range(4)
    ]

    assert statuses == [403, 403, 429, 429]  # ingest budget is 2/min in the fixture


def test_injected_limiter_is_used() -> None:
    clock_calls: list[int] = []

    def clock() -> float:
        clock_calls.append(1)
        return 0.0

    async def app(scope: object, receive: object, send: object) -> None:  # pragma: no cover
        return None

    limiter = RateLimiter(clock=clock)
    middleware = ApiKeyMiddleware(
        app,
        keys=(),
        limits=RateLimits(per_scope={Scope.READ: 1, Scope.INGEST: 1}, unauthenticated=1),
        ip_limiter=limiter,
    )

    assert middleware.ip_limiter is limiter
    assert middleware.key_limiter is not limiter  # separate tables: IP churn can't evict keys


def test_readiness_probe_hits_the_database_at_most_once_per_second(settings: Settings) -> None:
    executes: list[int] = []

    class CountingSession:
        async def execute(self, *_: object) -> None:
            executes.append(1)

    async def counting_session() -> AsyncIterator[CountingSession]:
        yield CountingSession()

    app = create_app(settings)
    app.dependency_overrides[get_session] = counting_session
    with TestClient(app) as c:
        statuses = {c.get("/readyz").status_code for _ in range(50)}

    assert statuses == {200}
    assert len(executes) == 1
