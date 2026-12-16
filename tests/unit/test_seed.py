"""Seed data generator and loader (issue #17)."""

import itertools
import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from pydantic import TypeAdapter

from weather_api.api.schemas import MAX_BATCH_SIZE, ReadingBatchCreate, SensorCreate
from weather_api.domain.metrics import METRICS, MetricName
from weather_api.security.api_keys import API_KEY_HEADER
from weather_api.tools import seed

END = datetime(2026, 12, 16, 12, tzinfo=UTC)


def test_three_sensors_with_valid_registrations() -> None:
    assert len(seed.SENSORS) == 3
    for sensor in seed.SENSORS:
        SensorCreate.model_validate(sensor)


def test_thirty_days_of_hourly_readings_per_sensor() -> None:
    readings = seed.generate_readings(seed.SENSORS[0]["id"], end=END, days=30, rng_seed=7)

    assert len(readings) == 30 * 24
    times = [datetime.fromisoformat(r["recorded_at"]) for r in readings]
    assert times[0] == END - timedelta(hours=30 * 24 - 1)
    assert times[-1] == END
    assert all(b - a == timedelta(hours=1) for a, b in itertools.pairwise(times))


def test_every_value_is_within_the_metric_bounds() -> None:
    for sensor in seed.SENSORS:
        for reading in seed.generate_readings(sensor["id"], end=END, days=30, rng_seed=7):
            assert set(reading["metrics"]) == {m.value for m in MetricName}
            for name, value in reading["metrics"].items():
                spec = METRICS[MetricName(name)]
                assert spec.min <= value <= spec.max, (name, value)


def test_generation_is_deterministic_for_a_seed() -> None:
    first = seed.generate_readings("dublin-01", end=END, days=2, rng_seed=42)
    again = seed.generate_readings("dublin-01", end=END, days=2, rng_seed=42)
    other = seed.generate_readings("dublin-01", end=END, days=2, rng_seed=43)

    assert first == again
    assert first != other


def test_sensors_get_different_series() -> None:
    a = seed.generate_readings("dublin-01", end=END, days=1, rng_seed=1)
    b = seed.generate_readings("galway-01", end=END, days=1, rng_seed=1)

    assert [r["metrics"] for r in a] != [r["metrics"] for r in b]


def test_batches_pass_the_api_schema() -> None:
    readings = seed.generate_readings("dublin-01", end=END, days=30, rng_seed=7)

    batches = list(seed.batches(readings))

    assert [len(b) for b in batches] == [MAX_BATCH_SIZE, 30 * 24 - MAX_BATCH_SIZE]
    for batch in batches:
        TypeAdapter(ReadingBatchCreate).validate_python({"readings": batch})


class FakeApi:
    """Records calls; answers like the API would."""

    def __init__(self, existing: set[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.existing = existing or set()

    def __call__(self, path: str, body: dict[str, Any]) -> int:
        self.calls.append((path, body))
        if path == "/api/v1/sensors" and body["id"] in self.existing:
            return 409
        return 201


def test_seed_registers_sensors_then_uploads_batches() -> None:
    api = FakeApi()

    summary = seed.run(api, end=END, days=30, rng_seed=7)

    sensor_calls = [b["id"] for p, b in api.calls if p == "/api/v1/sensors"]
    assert sensor_calls == [s["id"] for s in seed.SENSORS]
    batch_paths = [p for p, _ in api.calls if p.endswith("/readings:batch")]
    assert len(batch_paths) == 3 * 2
    assert summary == {"sensors": 3, "readings": 3 * 30 * 24}


def test_seed_is_rerunnable_when_sensors_already_exist() -> None:
    api = FakeApi(existing={s["id"] for s in seed.SENSORS})

    summary = seed.run(api, end=END, days=1, rng_seed=7)

    assert summary == {"sensors": 3, "readings": 3 * 24}


def test_seed_stops_on_unexpected_status() -> None:
    def failing(path: str, body: dict[str, Any]) -> int:
        return 401

    with pytest.raises(seed.SeedError, match="401"):
        seed.run(failing, end=END, days=1, rng_seed=7)


def test_cli_requires_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WEATHER_SEED_API_KEY", raising=False)

    with pytest.raises(SystemExit) as excinfo:
        seed.main(["--url", "http://127.0.0.1:8000"])

    assert excinfo.value.code == 2


@pytest.mark.parametrize("url", ["ftp://example.com", "file:///etc/passwd", "localhost:8000"])
def test_cli_accepts_only_http_urls(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEATHER_SEED_API_KEY", "wxk_x")

    with pytest.raises(SystemExit):
        seed.main(["--url", url])


def test_http_poster_sends_json_and_the_key_header_and_returns_error_codes() -> None:
    received: list[tuple[str, str | None, dict[str, Any]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers.get(API_KEY_HEADER), body))
            self.send_response(409 if self.path.endswith("dup") else 201)
            self.end_headers()

        def log_message(self, *args: object) -> None:  # keep test output quiet
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        post = seed.http_poster(f"http://127.0.0.1:{server.server_port}/", "wxk_test")
        assert post("/api/v1/sensors", {"id": "s1"}) == 201
        assert post("/api/v1/dup", {"id": "s1"}) == 409  # HTTPError -> status, not exception
    finally:
        server.shutdown()
        server.server_close()

    assert received[0] == ("/api/v1/sensors", "wxk_test", {"id": "s1"})


# --- code review on #38 -------------------------------------------------------------------------


def _serve(status: int, location: str | None = None) -> tuple[HTTPServer, list[str | None]]:
    keys_seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            keys_seen.append(self.headers.get(API_KEY_HEADER))
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.end_headers()

        do_GET = do_POST  # noqa: N815  # a followed redirect would arrive as GET

        def log_message(self, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, keys_seen


def test_redirects_are_not_followed_so_the_key_stays_with_the_given_host() -> None:
    elsewhere, elsewhere_keys = _serve(201)
    redirecting, _ = _serve(302, f"http://127.0.0.1:{elsewhere.server_port}/steal")
    try:
        post = seed.http_poster(f"http://127.0.0.1:{redirecting.server_port}", "wxk_secret")

        assert post("/api/v1/sensors", {"id": "s1"}) == 302
        assert elsewhere_keys == []  # the key never reached the redirect target
    finally:
        for server in (elsewhere, redirecting):
            server.shutdown()
            server.server_close()


def test_proxy_environment_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # would refuse every connection
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    server, keys = _serve(201)
    try:
        post = seed.http_poster(f"http://127.0.0.1:{server.server_port}", "wxk_secret")

        assert post("/api/v1/sensors", {"id": "s1"}) == 201
        assert keys == ["wxk_secret"]
    finally:
        server.shutdown()
        server.server_close()
