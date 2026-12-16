"""Reading rules shared across layers."""

from datetime import UTC, datetime, timedelta

# Sensor clocks drift; allow a small amount of "future" before treating a timestamp as bogus.
MAX_CLOCK_SKEW = timedelta(minutes=5)

# Plausibility floor. Rejects garbage and the default dates of sensors with unset clocks
# (1970-01-01, 2000-01-01 midnight is the earliest accepted). Raise it once real data starts.
MIN_RECORDED_AT = datetime(2000, 1, 1, tzinfo=UTC)
