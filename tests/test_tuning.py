"""Tester for automatisk justering av bufferne."""

from datetime import UTC, datetime, timedelta

from custom_components.effektstyring.tuning import AutoTuner

START = datetime(2026, 12, 2, 9, tzinfo=UTC)
AUTO = {"stable": True, "buffer": True, "step": True}


def adj(n, size=1):
    return [{"from": 20, "to": 20 - size} for _ in range(n)]


def close(t, n=0, energy=7.0, limit=8.0, size=1, charge=3600, disturbed=False, **kw):
    values = {"stable": 1.0, "buffer": 0.5, "step": 1, **kw}
    return t.close_hour(
        START,
        energy=energy,
        limit=limit,
        adjustments=adj(n, size),
        charge_seconds=charge,
        disturbed=disturbed,
        target=6,
        auto=AUTO,
        **values,
    )


def test_many_small_adjustments_raise_band_and_step():
    t = AutoTuner()
    changes = close(t, n=12)
    assert t.stable == 1.2 and t.step == 2 and t.buffer == 0.5
    assert any("Stabiliseringsbuffer 1 → 1,2" in c for c in changes)
    assert t.summary()["log"][0]["kind"] in ("stable", "step")


def test_calm_hour_with_room_lowers_band_and_step():
    t = AutoTuner()
    close(t, n=1, energy=5.5, stable=1.5, step=3)
    assert t.stable == 1.4 and t.step == 2


def test_hour_over_limit_raises_buffer_and_day_ok_lowers_it():
    t = AutoTuner()
    close(t, n=3, energy=8.3)
    assert t.buffer == 0.7
    for _ in range(24):
        close(t, n=3, energy=6.5, buffer=t.buffer)
    assert t.buffer == 0.65
    assert t.summary()["hours_over"] == 1


def test_hours_without_charging_or_with_trouble_are_not_counted():
    t = AutoTuner()
    assert close(t, n=20, charge=600) == []
    assert close(t, n=20, disturbed=True) == []
    assert close(t, n=20, limit=None) == []
    assert t.stable is None and t.summary()["hours_counted"] == 0


def test_store_roundtrip():
    t = AutoTuner()
    close(t, n=12)
    u = AutoTuner()
    u.restore(t.as_store())
    assert u.stable == t.stable and len(u.log) == len(t.log)
    assert START + timedelta(hours=1) > START
