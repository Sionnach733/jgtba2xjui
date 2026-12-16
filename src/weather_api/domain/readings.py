"""Reading rules shared across layers."""

from datetime import timedelta

# Sensor clocks drift; allow a small amount of "future" before treating a timestamp as bogus.
MAX_CLOCK_SKEW = timedelta(minutes=5)
