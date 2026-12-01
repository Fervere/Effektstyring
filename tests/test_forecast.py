"""Prognosene."""

from datetime import date, datetime, timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.effektstyring.forecast import (
    day_peaks,
    day_totals,
    hour_profile,
    month_energy,
    rest_of_day,
    tier_forecast,
)

TIERS = [2, 5, 10, 15, 20]
PRICES = [170, 290, 465, 715, 965, 1215]


@pytest.fixture(autouse=True)
def oslo():
    old = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Oslo"))
    yield
    dt_util.set_default_time_zone(old)


def hourly_log(days: int, end: date, evening: float = 4.0, base: float = 1.0):
    """Jevnt forbruk med kveldstopp kl. 17, pris 1 kr (natt 0,8)."""
    log = {}
    tz = dt_util.get_default_time_zone()
    for n in range(days, 0, -1):
        day = end - timedelta(days=n)
        for h in range(24):
            start = datetime(day.year, day.month, day.day, h, tzinfo=tz)
            kwh = evening if h == 17 else base
            log[dt_util.as_utc(start).isoformat()] = {
                "house": kwh,
                "price": 0.8 if h < 6 or h >= 22 else 1.0,
            }
    return log


def test_day_peaks_and_profile():
    today = date(2026, 12, 15)
    log = hourly_log(14, today)
    peaks = day_peaks(log, today)
    assert len(peaks) == 14 and set(peaks.values()) == {4.0}
    assert set(day_totals(log, today).values()) == {27.0}
    prof = hour_profile(log, today)
    assert prof[True][17][0] == pytest.approx(4.0)
    assert prof[False][3][1] == pytest.approx(0.8)


def test_rest_of_day_finds_evening_peak():
    today = date(2026, 12, 15)
    prof = hour_profile(hourly_log(14, today), today)
    now = dt_util.as_utc(
        datetime(2026, 12, 15, 9, 30, tzinfo=dt_util.get_default_time_zone())
    )
    day = rest_of_day(prof, now)
    assert day.peak_hour == 17 and day.peak == pytest.approx(4.0)
    assert min(day.hours) == 10


def test_tier_forecast_stable_household():
    today = date(2026, 12, 2)
    log = hourly_log(20, today)
    now = dt_util.as_utc(
        datetime(2026, 12, 2, 8, tzinfo=dt_util.get_default_time_zone())
    )
    f = tier_forecast(
        {"2026-12-01": 4.0}, 1.0, now, day_peaks(log, today), TIERS, PRICES, 4.0
    )
    assert f is not None
    assert f.label == "2–5 kWh"  # snitt 4 kWh hele måneden
    assert f.probabilities[1] == pytest.approx(1.0)
    assert f.expected_cost == pytest.approx(290)


def test_tier_forecast_mixed_peaks_gives_probabilities():
    history = {
        date(2026, 11, 1) + timedelta(days=n): (6.0 if n % 5 == 0 else 3.0)
        for n in range(30)
    }
    now = dt_util.as_utc(
        datetime(2026, 12, 20, 8, tzinfo=dt_util.get_default_time_zone())
    )
    f = tier_forecast({"2026-12-01": 3.0}, 0.0, now, history, TIERS, PRICES, 3.0)
    assert f is not None
    assert sum(f.probabilities.values()) == pytest.approx(1.0)
    assert len(f.probabilities) >= 2  # usikkert om tre toppdøgn blir 6 kWh


def test_tier_forecast_needs_history():
    now = dt_util.utcnow()
    assert tier_forecast({}, 0.0, now, {}, TIERS, PRICES) is None


def test_month_energy():
    today = date(2026, 12, 16)
    log = hourly_log(14, today)
    tz = dt_util.get_default_time_zone()
    now = dt_util.as_utc(datetime(2026, 12, 16, 0, 0, tzinfo=tz))
    f = month_energy(
        hour_profile(log, today), now, 405.0, 400.0, day_totals(log, today), 1.0
    )
    assert f is not None
    # 16 døgn igjen à 27 kWh
    assert f.kwh == pytest.approx(405 + 16 * 27, abs=1)
    assert f.cost == pytest.approx(
        400 + 16 * (8 * 0.8 + 13 * 1.0 + 4.0 + 2 * 1.0), abs=2
    )
    assert f.kwh_low == f.kwh_high == f.kwh  # ingen variasjon i historikken
