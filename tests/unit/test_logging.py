"""Structured JSON logging (NFR5): formatter, access log, configuration."""

import json
import logging
import sys
from collections.abc import Iterator

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from tests.conftest import FULL_KEY, READ_KEY
from weather_api.api.access_log import MAX_LOGGED_PATH
from weather_api.config import Settings
from weather_api.db.engine import build_engine
from weather_api.logs import ACCESS_LOGGER, JsonFormatter, configure_logging
from weather_api.main import create_app
from weather_api.security.api_keys import API_KEY_HEADER

# --- formatter --------------------------------------------------------------------------------


def _record(msg: str = "hello", **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("weather_api.test", logging.INFO, __file__, 1, msg, None, None)
    for name, value in extra.items():
        setattr(record, name, value)
    return record


def test_formats_one_json_object_per_line() -> None:
    line = JsonFormatter().format(_record(request_id="abc", status=200))

    assert "\n" not in line
    entry = json.loads(line)
    assert entry["level"] == "INFO"
    assert entry["logger"] == "weather_api.test"
    assert entry["message"] == "hello"
    assert entry["request_id"] == "abc"
    assert entry["status"] == 200
    assert entry["timestamp"].endswith("Z")


def test_control_characters_cannot_forge_log_lines() -> None:
    line = JsonFormatter().format(_record("evil\nINFO fake entry", path="/x\r\ny"))

    assert "\n" not in line
    assert json.loads(line)["message"] == "evil\nINFO fake entry"


def test_exceptions_are_included_as_one_field() -> None:
    try:
        msg = "boom"
        raise ValueError(msg)
    except ValueError:
        record = _record("failed")
        record.exc_info = sys.exc_info()

    entry = json.loads(JsonFormatter().format(record))

    assert "ValueError: boom" in entry["exception"]


def test_uvicorn_colour_codes_are_dropped() -> None:
    entry = json.loads(JsonFormatter().format(_record(color_message="\x1b[36mhi\x1b[0m")))

    assert "color_message" not in entry


def test_unserialisable_extras_do_not_break_logging() -> None:
    entry = json.loads(JsonFormatter().format(_record(thing=object())))

    assert entry["thing"].startswith("<object object")


# --- access log -------------------------------------------------------------------------------


def _access(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == ACCESS_LOGGER]


@pytest.fixture
def capture(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def test_access_log_has_the_required_fields(
    client: TestClient, capture: pytest.LogCaptureFixture
) -> None:
    response = client.get("/api/v1/sensors", params={"limit": 0})

    (record,) = _access(capture)
    assert record.levelno == logging.INFO
    assert record.__dict__["request_id"] == response.headers["x-request-id"]
    assert record.__dict__["key_id"] == "admin"
    assert record.__dict__["method"] == "GET"
    assert record.__dict__["path"] == "/api/v1/sensors"
    assert record.__dict__["status"] == 422
    assert isinstance(record.__dict__["duration_ms"], float)
    assert record.__dict__["duration_ms"] >= 0


def test_access_log_has_no_key_id_when_unauthenticated(
    anon_client: TestClient, capture: pytest.LogCaptureFixture
) -> None:
    anon_client.get("/api/v1/sensors")

    (record,) = _access(capture)
    assert record.__dict__["status"] == 401
    assert record.__dict__["key_id"] is None


def test_never_logs_bodies_query_values_or_keys(
    client: TestClient, capture: pytest.LogCaptureFixture
) -> None:
    secret_query = "q-value-marker"
    secret_body = "body-value-marker"
    client.get("/api/v1/sensors", params={"limit": 0, "x": secret_query})
    # Invalid id: rejected at validation, so no database is needed; the body still arrives.
    client.post("/api/v1/sensors", json={"id": "bad id", "name": secret_body})
    client.get("/api/v1/sensors", params={"limit": 0}, headers={API_KEY_HEADER: READ_KEY})

    # Only the server's loggers: the test client (httpx2) logs its own request URLs.
    server = [r for r in capture.records if r.name.startswith(("weather_api", "uvicorn"))]
    assert server, "expected server log records"
    formatted = "\n".join(JsonFormatter().format(r) for r in server)
    for leak in (secret_query, secret_body, FULL_KEY, READ_KEY, "limit=0"):
        assert leak not in formatted


def test_unhandled_errors_are_logged_with_status_500(
    settings: Settings, capture: pytest.LogCaptureFixture
) -> None:
    app = create_app(settings)
    boom = APIRouter()

    @boom.get("/_boom")
    async def _boom() -> None:
        msg = "kaboom"
        raise RuntimeError(msg)

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as c:
        c.get("/_boom")

    (record,) = _access(capture)
    assert record.__dict__["status"] == 500


def test_health_probes_log_at_debug(client: TestClient, capture: pytest.LogCaptureFixture) -> None:
    client.get("/healthz")

    (record,) = _access(capture)
    assert record.levelno == logging.DEBUG


# --- configuration ------------------------------------------------------------------------------


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    uvicorn = {n: logging.getLogger(n) for n in ("uvicorn", "uvicorn.error", "uvicorn.access")}
    saved_uv = {n: (lg.handlers[:], lg.propagate, lg.disabled) for n, lg in uvicorn.items()}
    yield
    root.handlers[:], root.level = saved[0], saved[1]
    for name, (handlers, propagate, disabled) in saved_uv.items():
        uvicorn[name].handlers[:] = handlers
        uvicorn[name].propagate = propagate
        uvicorn[name].disabled = disabled


@pytest.mark.usefixtures("restore_logging")
def test_configure_logging_installs_json_at_the_configured_level(settings: Settings) -> None:
    configure_logging(settings.model_copy(update={"log_level": "WARNING"}))

    root = logging.getLogger()
    assert root.level == logging.WARNING
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0].formatter, JsonFormatter)


@pytest.mark.usefixtures("restore_logging")
def test_configure_logging_replaces_uvicorn_access_log(settings: Settings) -> None:
    configure_logging(settings)

    assert logging.getLogger("uvicorn.access").disabled
    error_logger = logging.getLogger("uvicorn.error")
    assert error_logger.handlers == []
    assert error_logger.propagate  # server errors go through the JSON handler too


def test_app_factory_leaves_logging_alone_in_tests(settings: Settings) -> None:
    before = logging.getLogger().handlers[:]

    create_app(settings)

    assert logging.getLogger().handlers == before


# --- code review on #36 -------------------------------------------------------------------------


@pytest.mark.usefixtures("restore_logging")
@pytest.mark.parametrize("level", ["WARNING", "DEBUG"])
def test_uvicorn_loggers_follow_the_configured_level(settings: Settings, level: str) -> None:
    logging.getLogger("uvicorn.error").setLevel(logging.INFO)  # what uvicorn's dictConfig does

    configure_logging(settings.model_copy(update={"log_level": level}))

    for name in ("uvicorn", "uvicorn.error"):
        assert logging.getLogger(name).getEffectiveLevel() == logging.getLevelName(level)


def test_long_paths_are_truncated_in_the_access_log(
    client: TestClient, capture: pytest.LogCaptureFixture
) -> None:
    client.get("/" + "a" * 10_000)

    (record,) = _access(capture)
    assert len(record.__dict__["path"]) == MAX_LOGGED_PATH
    assert record.__dict__["path_truncated"] is True


def test_normal_paths_are_not_marked_truncated(
    client: TestClient, capture: pytest.LogCaptureFixture
) -> None:
    client.get("/healthz")

    (record,) = _access(capture)
    assert record.__dict__["path_truncated"] is False


def test_database_errors_hide_bound_parameters(settings: Settings) -> None:
    # SQLAlchemy puts statement parameters (request values) into error messages, which
    # reach tracebacks in the logs; the engine must hide them.
    assert build_engine(settings).sync_engine.hide_parameters is True
