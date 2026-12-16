"""Load demo data through the API: 3 sensors x ~30 days of hourly readings (issue #17).

    WEATHER_SEED_API_KEY=wxk_... python -m weather_api.tools.seed [--url http://127.0.0.1:8000]

Goes through the public API (not the database), so validation, auth and upserts are
exercised exactly as for a real client. Standard library only. Values are deterministic for
a given ``--seed``; timestamps end at the current hour, so "latest" queries show fresh data.
Safe to re-run: existing sensors (409) are kept and readings upsert.

The key is read from the environment, not a flag, to keep it out of shell history and ps.
"""

import argparse
import json
import math
import os
import random
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from weather_api.api.schemas import MAX_BATCH_SIZE
from weather_api.domain.metrics import METRICS, MetricName
from weather_api.security.api_keys import API_KEY_HEADER

KEY_ENV = "WEATHER_SEED_API_KEY"
DEFAULT_URL = "http://127.0.0.1:8000"
HTTP_TIMEOUT_S = 15
SHOWER_PROBABILITY = 0.15
MAX_DAYS = 366
CREATED = 201
CONFLICT = 409

SENSORS: tuple[dict[str, Any], ...] = (
    {"id": "dublin-01", "name": "Dublin Port", "latitude": 53.3498, "longitude": -6.2603},
    {"id": "galway-01", "name": "Galway Bay", "latitude": 53.2707, "longitude": -9.0568},
    {"id": "cork-01", "name": "Cork Harbour", "latitude": 51.8985, "longitude": -8.4756},
)

# (path, JSON body) -> HTTP status
Post = Callable[[str, dict[str, Any]], int]


class SeedError(RuntimeError):
    pass


def _clamp(metric: MetricName, value: float, digits: int = 2) -> float:
    spec = METRICS[metric]
    return round(min(spec.max, max(spec.min, value)), digits)


def generate_readings(
    sensor_id: str, *, end: datetime, days: int, rng_seed: int
) -> list[dict[str, Any]]:
    """Hourly readings ending at ``end``: plausible, bounded, deterministic per sensor."""
    rng = random.Random(f"{rng_seed}:{sensor_id}")  # noqa: S311  # demo data, not security
    hours = days * 24
    base_temperature = 6 + rng.uniform(-1.5, 1.5)
    pressure = 1013 + rng.uniform(-5, 5)
    readings = []
    for i in range(hours):
        at = end - timedelta(hours=hours - 1 - i)
        daily = math.sin((at.hour - 9) / 24 * 2 * math.pi)  # warmest mid-afternoon
        pressure += rng.gauss(0, 0.6)  # slow random walk
        showers = rng.random() < SHOWER_PROBABILITY
        readings.append(
            {
                "recorded_at": at.isoformat(),
                "metrics": {
                    "temperature": _clamp(
                        MetricName.TEMPERATURE, base_temperature + 4 * daily + rng.gauss(0, 0.8)
                    ),
                    "humidity": _clamp(MetricName.HUMIDITY, 80 - 10 * daily + rng.gauss(0, 4)),
                    "wind_speed": _clamp(MetricName.WIND_SPEED, abs(rng.gauss(6, 3))),
                    "pressure": _clamp(MetricName.PRESSURE, pressure, digits=1),
                    "precipitation": _clamp(
                        MetricName.PRECIPITATION,
                        rng.expovariate(1 / 1.5) if showers else 0.0,
                        digits=1,
                    ),
                },
            }
        )
    return readings


def batches(readings: Sequence[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(readings), MAX_BATCH_SIZE):
        yield list(readings[start : start + MAX_BATCH_SIZE])


def run(post: Post, *, end: datetime, days: int, rng_seed: int) -> dict[str, int]:
    for sensor in SENSORS:
        status = post("/api/v1/sensors", sensor)
        if status not in {CREATED, CONFLICT}:  # 409: already registered on an earlier run
            msg = f"registering {sensor['id']} failed with HTTP {status}"
            raise SeedError(msg)
    total = 0
    for sensor in SENSORS:
        readings = generate_readings(sensor["id"], end=end, days=days, rng_seed=rng_seed)
        for batch in batches(readings):
            status = post(f"/api/v1/sensors/{sensor['id']}/readings:batch", {"readings": batch})
            if status != CREATED:
                msg = f"uploading readings for {sensor['id']} failed with HTTP {status}"
                raise SeedError(msg)
        total += len(readings)
    return {"sensors": len(SENSORS), "readings": total}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return 3xx as a status instead of following it: urllib would re-send the API key
    header to wherever the server points."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# No proxies (an http_proxy setting would otherwise receive the key in plaintext, even for
# 127.0.0.1) and no redirects (see above). The key only ever goes to the --url host.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def http_poster(base_url: str, api_key: str) -> Post:
    def post(path: str, body: dict[str, Any]) -> int:
        request = urllib.request.Request(  # noqa: S310  # scheme checked in main(): http(s) only
            base_url.rstrip("/") + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", API_KEY_HEADER: api_key},
            method="POST",
        )
        try:
            with _OPENER.open(request, timeout=HTTP_TIMEOUT_S) as response:
                status: int = response.status
                return status
        except urllib.error.HTTPError as exc:
            with exc:  # an HTTPError holds the open response: close it
                return exc.code

    return post


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Load demo data through the API.")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"API base URL (default {DEFAULT_URL})")
    parser.add_argument("--days", type=int, default=30, help="days of hourly data (default 30)")
    parser.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    args = parser.parse_args(argv)

    url = urlparse(args.url)
    if url.scheme not in {"http", "https"} or not url.netloc:
        parser.error("--url must be an http(s) URL, e.g. http://127.0.0.1:8000")
    api_key = os.environ.get(KEY_ENV, "")
    if not api_key:
        parser.error(f"set {KEY_ENV} to an API key with the ingest scope (make api-key)")
    if not 1 <= args.days <= MAX_DAYS:
        parser.error(f"--days must be between 1 and {MAX_DAYS}")

    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    try:
        summary = run(http_poster(args.url, api_key), end=end, days=args.days, rng_seed=args.seed)
    except (SeedError, OSError) as exc:
        sys.stderr.write(f"seed failed: {exc}\n")
        raise SystemExit(1) from None
    sys.stdout.write(
        f"Seeded {summary['sensors']} sensors with {summary['readings']} hourly readings "
        f"ending {end.isoformat()}.\n"
    )


if __name__ == "__main__":  # pragma: no cover
    main()
