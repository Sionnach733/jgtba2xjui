"""In-process token-bucket rate limiter (NFR4). See docs/adr/0005-rate-limiting.md.

Each bucket holds up to ``per_minute`` tokens (the burst) and refills continuously at
``per_minute / 60`` tokens per second; a request spends one token. Refused requests spend
nothing, so a client that backs off recovers at the full rate.

Memory is bounded: a bucket that has refilled to capacity is indistinguishable from a new
one, so it is dropped first; beyond that the least recently used bucket is evicted.

Single event loop, no awaits inside ``hit``: no locking needed. Per process only; with
several instances each enforces its own limit (see the ADR).
"""

import math
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

DEFAULT_MAX_BUCKETS = 10_000


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    retry_after_s: int = 0  # whole seconds until one token is available (when refused)


@dataclass(slots=True)
class _Bucket:
    tokens: float
    updated_at: float
    per_minute: int

    def refill(self, now: float) -> None:
        elapsed = max(0.0, now - self.updated_at)
        self.tokens = min(float(self.per_minute), self.tokens + elapsed * self.per_minute / 60)
        self.updated_at = now


class RateLimiter:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_buckets: int = DEFAULT_MAX_BUCKETS,
    ) -> None:
        self._clock = clock
        self._max_buckets = max_buckets
        self._buckets: OrderedDict[str, _Bucket] = OrderedDict()

    def __len__(self) -> int:
        return len(self._buckets)

    def hit(self, key: str, *, per_minute: int) -> Decision:
        now = self._clock()
        bucket = self._buckets.get(key)
        if bucket is None:
            self._make_room(now)
            bucket = _Bucket(tokens=float(per_minute), updated_at=now, per_minute=per_minute)
            self._buckets[key] = bucket
        else:
            bucket.per_minute = per_minute
            bucket.refill(now)
            self._buckets.move_to_end(key)

        if bucket.tokens >= 1:
            bucket.tokens -= 1
            return Decision(allowed=True)
        # Seconds until the deficit refills; computed as (deficit * 60) / rate to stay exact.
        wait = (1 - bucket.tokens) * 60 / per_minute
        return Decision(allowed=False, retry_after_s=max(1, math.ceil(wait)))

    def _make_room(self, now: float) -> None:
        if len(self._buckets) < self._max_buckets:
            return
        for key in [k for k, b in self._buckets.items() if self._is_full(b, now)]:
            del self._buckets[key]
        while len(self._buckets) >= self._max_buckets:
            self._buckets.popitem(last=False)  # least recently used

    @staticmethod
    def _is_full(bucket: _Bucket, now: float) -> bool:
        elapsed = max(0.0, now - bucket.updated_at)
        return bucket.tokens + elapsed * bucket.per_minute / 60 >= bucket.per_minute
