"""Tester for planleggingen av berederen."""

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util

from custom_components.effektstyring.water_plan import (
    best_block,
    cheapest_hours,
    profile,
    spot_prices,
)


def local(day, hour, minute=0):
    return dt_util.as_utc(
        datetime(2026, 12, day, hour, minute, tzinfo=dt_util.get_default_time_zone())
    )


def test_block_avoids_car_hours_and_ends_late():
    # Bilen lader 22-02 (7 kWh), roligere 02-06
    prof = {h: 7.0 for h in (22, 23, 0, 1)} | {h: 0.5 for h in (2, 3, 4, 5)}
    start, end = best_block(
        local(3, 22), local(4, 6), timedelta(hours=2, minutes=30), prof, 2.0
    )
    assert end == local(4, 6)
    assert start == local(4, 3, 30)


def test_block_prefers_quiet_hour_over_late():
    # Siste time før 06 er travel (morgen): blokken flyttes tidligere
    prof = {2: 0.5, 3: 0.5, 4: 0.5, 5: 6.0}
    start, end = best_block(local(4, 2), local(4, 6), timedelta(hours=2), prof, 2.0)
    assert end <= local(4, 5)


def test_profile_excludes_water():
    now = local(10, 12)
    hourly = {
        (now - timedelta(days=d, hours=3)).isoformat(): {"house": 4.0, "water": 2.0}
        for d in range(1, 4)
    }
    prof = profile(hourly, now)
    assert prof[dt_util.as_local(now - timedelta(hours=3)).hour] == 2.0


def test_cheapest_hours_and_spot_parsing():
    now = local(3, 12)
    attributes = {
        "raw_today": [
            {
                "start": (now + timedelta(hours=h)).isoformat(),
                "end": (now + timedelta(hours=h + 1)).isoformat(),
                "value": v,
            }
            for h, v in enumerate([1.5, 0.4, 0.9, 0.3, 1.1])
        ]
    }
    prices = spot_prices(attributes)
    assert len(prices) == 5
    chosen = cheapest_hours(prices, now, timedelta(hours=2), {}, 2.0, None)
    assert [c[0] for c in chosen] == [
        now + timedelta(hours=1),
        now + timedelta(hours=3),
    ]
    # Timen 1 ville gått over timesgrensen: velges bort
    prof = {dt_util.as_local(now + timedelta(hours=1)).hour: 9.0}
    chosen = cheapest_hours(prices, now, timedelta(hours=2), prof, 2.0, 10.0)
    assert now + timedelta(hours=1) not in [c[0] for c in chosen]
