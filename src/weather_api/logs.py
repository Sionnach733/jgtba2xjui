"""Structured JSON logging (NFR5), standard library only.

One JSON object per line: ``timestamp`` (UTC), ``level``, ``logger``, ``message``, any
structured fields passed via ``extra=``, and ``exception`` when there is one. JSON encoding
escapes newlines and other control characters (and, with ``ensure_ascii``, Unicode line
separators), so a value can never start a forged log line.
"""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from weather_api.config import Settings

ACCESS_LOGGER = "weather_api.access"

# Attributes every LogRecord has; anything else on a record came from ``extra=``.
# uvicorn's "color_message" (the message with ANSI colour codes) is noise in JSON.
_STANDARD_ATTRS = frozenset(logging.LogRecord("", logging.INFO, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "color_message",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name, value in record.__dict__.items():
            if name not in _STANDARD_ATTRS and not name.startswith("_"):
                entry[name] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # default=str: an unserialisable extra must never break logging.
        return json.dumps(entry, default=str, ensure_ascii=True)


def configure_logging(settings: Settings) -> None:
    """JSON to stdout at ``settings.log_level``; uvicorn's own access log is turned off.

    uvicorn configures its loggers before it builds the app, so they are reset here: its
    error logger propagates to the JSON handler, and its access log is disabled in favour of
    ``AccessLogMiddleware`` (which knows the request id and key id).
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        # uvicorn's dictConfig pins these at INFO; NOTSET makes them follow the root level.
        logger.setLevel(logging.NOTSET)
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.disabled = True
