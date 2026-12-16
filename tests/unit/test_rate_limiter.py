"""Token-bucket rate limiter, driven by a fake clock (no sleeping)."""

import pytest

from weather_api.security.rate_limit import RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def test_allows_a_burst_up_to_the_per_minute_limit_then_refuses(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock)

    decisions = [limiter.hit("k", per_minute=5).allowed for _ in range(6)]

    assert decisions == [True, True, True, True, True, False]


def test_retry_after_is_the_time_until_one_token_refills(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock)
    for _ in range(60):
        limiter.hit("k", per_minute=60)

    refused = limiter.hit("k", per_minute=60)

    assert not refused.allowed
    assert refused.retry_after_s == 1  # 60/min -> one token per second


def test_retry_after_is_rounded_up_to_whole_seconds(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock)
    limiter.hit("k", per_minute=1)

    refused = limiter.hit("k", per_minute=1)

    assert refused.retry_after_s == 60


def test_tokens_refill_continuously(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock)
    for _ in range(60):
        limiter.hit("k", per_minute=60)
    assert not limiter.hit("k", per_minute=60).allowed

    clock.advance(1.0)

    assert limiter.hit("k", per_minute=60).allowed
    assert not limiter.hit("k", per_minute=60).allowed


def test_refill_never_exceeds_the_burst_size(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock)
    limiter.hit("k", per_minute=3)

    clock.advance(3600)

    assert [limiter.hit("k", per_minute=3).allowed for _ in range(4)] == [True, True, True, False]


def test_refused_hits_do_not_consume_tokens(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock)
    limiter.hit("k", per_minute=1)
    for _ in range(100):
        limiter.hit("k", per_minute=1)

    clock.advance(60)

    assert limiter.hit("k", per_minute=1).allowed


def test_buckets_are_independent(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock)
    limiter.hit("a", per_minute=1)

    assert not limiter.hit("a", per_minute=1).allowed
    assert limiter.hit("b", per_minute=1).allowed


def test_empty_limiter_is_still_truthy_when_injected(clock: FakeClock) -> None:
    # Regression: __len__ made a fresh limiter falsy, so "limiter or RateLimiter()" dropped it.
    assert RateLimiter(clock=clock)


def test_memory_is_bounded(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock, max_buckets=100)

    for i in range(10_000):
        limiter.hit(f"ip-{i}", per_minute=10)

    assert len(limiter) <= 100


def test_unbounded_limiter_never_evicts(clock: FakeClock) -> None:
    # Key buckets are finite (configured keys x scopes) and must never be evicted: eviction
    # would hand a throttled key a fresh burst (code review on #35).
    limiter = RateLimiter(clock=clock, max_buckets=None)
    limiter.hit("key", per_minute=1)

    for i in range(20_000):
        limiter.hit(f"other-{i}", per_minute=1)

    assert not limiter.hit("key", per_minute=1).allowed


def test_eviction_prefers_least_recently_used(clock: FakeClock) -> None:
    limiter = RateLimiter(clock=clock, max_buckets=2)
    limiter.hit("a", per_minute=1)  # a: empty
    limiter.hit("b", per_minute=1)  # b: empty
    limiter.hit("a", per_minute=1)  # a used again (refused), so b is least recent

    limiter.hit("c", per_minute=1)  # forces an eviction

    assert not limiter.hit("a", per_minute=1).allowed  # a's state survived
