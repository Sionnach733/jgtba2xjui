"""Row ordering for the readings upsert (no database needed)."""

from datetime import UTC, datetime, timedelta

from weather_api.domain.metrics import MetricName
from weather_api.repositories.readings import rows_in_lock_order

T0 = datetime(2026, 12, 1, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)


def test_rows_are_ordered_by_metric_then_instant_regardless_of_input_order() -> None:
    # Two overlapping batches listing the same rows in opposite orders must lock rows in
    # the same order, or concurrent upserts can deadlock (code review on #29).
    forward = {
        (MetricName.TEMPERATURE, T0): 1.0,
        (MetricName.TEMPERATURE, T1): 2.0,
        (MetricName.HUMIDITY, T1): 3.0,
    }
    backward = dict(reversed(list(forward.items())))

    rows_a = rows_in_lock_order("s1", forward)
    rows_b = rows_in_lock_order("s1", backward)

    assert rows_a == rows_b
    assert [(r["metric"], r["recorded_at"]) for r in rows_a] == [
        ("humidity", T1),
        ("temperature", T0),
        ("temperature", T1),
    ]


def test_rows_carry_sensor_and_value() -> None:
    (row,) = rows_in_lock_order("s1", {(MetricName.PRESSURE, T0): 1013.0})

    assert row == {"sensor_id": "s1", "metric": "pressure", "value": 1013.0, "recorded_at": T0}
