"""Tester for analysen og læringsloggen."""

from datetime import datetime

from homeassistant.util import dt as dt_util

from custom_components.effektstyring.analysis import (
    Inputs,
    analyse,
    charging,
    evening_overlap,
    expensive_hours,
    heaters,
    meter,
    peak_drivers,
    tier_margin,
)
from custom_components.effektstyring.learning import LearnLog
from custom_components.effektstyring.tariff import TariffStatus

TIERS = [2, 5, 10, 15, 20]
PRICES = [140, 210, 330, 460, 590, 920]


def local(day, hour):
    return dt_util.as_utc(
        datetime(2026, 12, day, hour, tzinfo=dt_util.get_default_time_zone())
    )


def hourly_for(days, fn):
    """Timelogg for døgn 1..days med fn(døgn, time) -> verdier."""
    out = {}
    for d in range(1, days + 1):
        for h in range(24):
            out[local(d, h).isoformat()] = fn(d, h)
    return out


def inputs(hourly, **kw):
    base = {
        "now": local(15, 12),
        "hourly": hourly,
        "names": {
            "water": "Bereder",
            "charger": "Billader",
            "climate.bad": "Bad",
            "sensor.vask": "Vaskemaskin",
        },
        "flexible": ["water", "charger", "sensor.vask"],
        "heaters": {},
        "daily_peaks": {},
        "tiers": TIERS,
        "prices": PRICES,
        "status": None,
        "is_cheap": lambda t: (
            dt_util.as_local(t).hour >= 22 or dt_util.as_local(t).hour < 6
        ),
        "meter": True,
    }
    base.update(kw)
    return Inputs(**base)


def test_peak_drivers_names_flexible_load_and_saving():
    def fn(d, h):
        if d == 10 and h == 18:
            return {"house": 11.0, "water": 2.0, "charger": 3.5, "price": 1.0}
        if h == 18:
            return {"house": 9.0, "price": 1.0}
        return {"house": 2.0, "price": 1.0}

    hourly = hourly_for(14, fn)
    peaks = {f"2026-12-{d:02d}": (11.0 if d == 10 else 9.0) for d in range(1, 15)}
    tips = peak_drivers(inputs(hourly, daily_peaks=peaks))
    assert len(tips) == 1
    text = tips[0]["text"]
    assert "Toppen 10.12 kl. 18 var 11,0 kWh" in text
    assert "billader 3,5 kWh" in text
    # 11, 9, 9 -> 9,67 (trinn 5-10); uten bil og bereder: 9, 9, 9 -> fortsatt 5-10
    assert tips[0]["level"] == "info"


def test_peak_drivers_saving_when_tier_drops():
    tops = {3: 11.0, 4: 10.5}

    def fn(d, h):
        if d == 3 and h == 18:
            return {"house": 11.0, "water": 2.0}
        if h == 18:
            return {"house": tops.get(d, 9.0)}
        return {"house": 2.0}

    hourly = hourly_for(14, fn)
    peaks = {f"2026-12-{d:02d}": tops.get(d, 9.0) for d in range(1, 15)}
    tips = peak_drivers(inputs(hourly, daily_peaks=peaks))
    # 11 + 10,5 + 9 = snitt 10,17 (10-15, 460 kr); uten bereder: 10,5 + 9 + 9 = 9,5 (330 kr)
    assert tips[0]["level"] == "tip"
    assert tips[0]["value"] == 130
    assert "130 kr mindre per måned" in tips[0]["text"]


def test_expensive_hours_with_varying_price():
    def fn(d, h):
        price = 0.6 if h < 6 or h >= 22 else 1.2
        return {"house": 3.0, "sensor.vask": 1.0 if h == 12 else 0.0, "price": price}

    tips = expensive_hours(inputs(hourly_for(14, fn)))
    vask = [t for t in tips if "Vaskemaskin" in t["title"]]
    assert vask
    assert "100 %" in vask[0]["text"]
    assert vask[0]["value"] == round(14 * 1 * 0.6 * 30 / 14)


def test_expensive_hours_with_flat_price_uses_cheap_period():
    def fn(d, h):
        return {"house": 3.0, "charger": 3.0 if 17 <= h < 20 else 0.0, "price": 0.5}

    tips = expensive_hours(inputs(hourly_for(14, fn)))
    assert any("utenfor billig periode" in t["title"] for t in tips)


def test_evening_overlap_and_charging_share():
    def fn(d, h):
        if h == 18:
            return {"house": 8.0, "water": 2.0, "charger": 3.0}
        return {"house": 2.0}

    hourly = hourly_for(14, fn)
    tips = evening_overlap(inputs(hourly, water_mode="auto", charge_mode="on"))
    titles = [t["title"] for t in tips]
    assert "Bereder i kveldstoppen" in titles
    assert any("Smart for berederen" in t["text"] for t in tips)
    share = charging(inputs(hourly, charge_mode="on"))
    assert share and share[0]["level"] == "tip"


def test_heater_duty_and_switching():
    def fn(d, h):
        return {"house": 3.0, "climate.bad": 0.6}

    tips = heaters(
        inputs(
            hourly_for(14, fn),
            heaters={"climate.bad": {"rated": 600, "deviation": -1.2, "on_today": 18}},
        )
    )
    titles = [t["title"] for t in tips]
    assert "Bad får ikke nok varme" in titles
    assert "Bad slås av og på mye" in titles


def test_tier_margin_and_meter():
    status = TariffStatus(9.7, 2, "5–10 kWh", 330, 1.2, 0.3, 460, "", 14)
    tips = tier_margin(inputs({}, status=status))
    assert tips and tips[0]["level"] == "warn" and tips[0]["value"] == 130
    assert meter(inputs({}, meter=False))[0]["title"] == "Bruk målerens teller"
    assert meter(inputs({}, meter_deviation=-4.2))[0]["level"] == "warn"
    assert meter(inputs({}, meter_deviation=-1.0)) == []


def test_analyse_with_little_data_says_so():
    tips = analyse(inputs({local(14, 1).isoformat(): {"house": 1.0}}))
    assert any(t["title"] == "Samler data" for t in tips)


def test_learn_log_track_and_snapshots():
    log = LearnLog()
    log.track("heaters", "heater:x", "Stue", 980, "W", "høyeste")
    log.track(
        "heaters", "heater:x", "Stue", 1000, "W", "høyeste"
    )  # under 5 %: ikke logget
    log.track("heaters", "heater:x", "Stue", 1100, "W", "høyeste")
    assert [(e["from"], e["to"]) for e in log.events] == [(None, 980), (980, 1100)]
    assert log.snapshot(local(1, 12), {"a": 1}) is True
    assert log.snapshot(local(1, 13), {"a": 2}) is False
    assert log.days["2026-12-01"]["a"] == 2
    for d in range(1, 8):
        log.meter_day(f"2026-12-0{d}", 9.5, 10.0)
    assert log.meter_deviation() == -5.0
    restored = LearnLog()
    restored.restore(log.as_dict())
    assert restored.noted["heater:x"] == 1100
    assert len(restored.events) == 2


def test_heater_losing_heat_fast():
    from custom_components.effektstyring.analysis import heaters

    info = {
        f"climate.r{i}": {
            "rated": 1000,
            "deviation": 0,
            "on_today": 4,
            "cool_rate": 0.4,
            "cool_n": 8,
        }
        for i in range(4)
    }
    info["climate.gang"] = {
        "rated": 1000,
        "deviation": 0,
        "on_today": 18,
        "cool_rate": 1.1,
        "cool_n": 8,
    }
    tips = heaters(inputs({}, heaters=info, names={"climate.gang": "Gang"}))
    titles = [t["title"] for t in tips]
    assert "Gang mister varmen fort" in titles
    assert "Gang slås av og på mye" not in titles  # årsaken er nedkjølingen


def test_heater_too_small_with_outdoor():
    def fn(d, h):
        return {"house": 3.0, "climate.bad": 0.6}

    cool = {"cool_n": 8}
    tips = heaters(
        inputs(
            hourly_for(14, fn),
            heaters={
                "climate.bad": {
                    "rated": 600,
                    "deviation": -1.2,
                    "cool_rate": 1.0,
                    **cool,
                },
                "climate.a": {"rated": 0, "cool_rate": 1.0, **cool},
                "climate.b": {"rated": 0, "cool_rate": 1.2, **cool},
            },
            outdoor=-4.0,
        )
    )
    small = [t for t in tips if "ovnen er trolig for liten" in t["title"]]
    assert small and "med −4,0 °C ute" in small[0]["text"].replace("-", "−")
    # Mister rommet varmen dobbelt så fort, er det trolig ikke ovnen
    tips = heaters(
        inputs(
            hourly_for(14, fn),
            heaters={
                "climate.bad": {
                    "rated": 600,
                    "deviation": -1.2,
                    "cool_rate": 3.0,
                    **cool,
                },
                "climate.a": {"rated": 0, "cool_rate": 1.0, **cool},
                "climate.b": {"rated": 0, "cool_rate": 1.2, **cool},
            },
        )
    )
    titles = [t["title"] for t in tips]
    assert "Bad får ikke nok varme" in titles
    assert not any("for liten" in t for t in titles)
