"""Læring av batteristørrelsen."""

from datetime import datetime, timedelta

import pytest

from custom_components.effektstyring.battery import BatteryLearner

T0 = datetime(2026, 12, 1, 22, 0)


def run(learner, rise_to, kwh, start_soc=30.0, lag=True):
    """Lading i 6 timer, så venting med batterinivået som kommer sent."""
    now = T0
    result = None
    for minute in range(360):
        soc = start_soc + (rise_to - start_soc) * minute / 360
        learner.sample(
            now,
            True,
            max(start_soc, soc - (3 if lag else 0)),
            kwh * minute / 360,
            False,
            0.9,
        )
        now += timedelta(minutes=1)
    for _ in range(12):
        result = learner.sample(now, False, rise_to, kwh, False, 0.9) or result
        now += timedelta(minutes=1)
    return result


def test_learns_battery_from_session():
    b = BatteryLearner()
    s = run(b, 80.0, 43.0)
    assert s is not None and s["used"]
    # 43 kWh for 50 % = 86 kWh per 100 %, batteri 77 kWh
    assert s["per_100"] == pytest.approx(86, abs=0.5)
    assert b.learned == pytest.approx(77.4, abs=0.5)


def test_small_session_not_used():
    b = BatteryLearner()
    s = run(b, 40.0, 9.0)
    assert s is not None and not s["used"]
    assert b.learned is None


def test_average_of_last_five():
    b = BatteryLearner()
    for kwh in (40, 42, 44, 46, 48, 50):
        run(b, 80.0, kwh)
    used = [s["battery"] for s in b.sessions][-5:]
    assert b.learned == pytest.approx(sum(used) / 5, abs=0.1)
    data = b.as_dict()
    c = BatteryLearner()
    c.restore(data)
    assert c.learned == b.learned
