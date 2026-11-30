"""Tester for Norgespris mot spotpris."""

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.effektstyring.const import DEFAULTS, DOMAIN
from custom_components.effektstyring.cost import CostTracker

from .conftest import set_heater, set_power


def at(day: int, hour: int = 12) -> datetime:
    return dt_util.as_utc(
        datetime(2026, 11, day, hour, tzinfo=dt_util.DEFAULT_TIME_ZONE)
    )


def test_saved_against_spot():
    c = CostTracker()
    # 10 kWh til 1,20 kr spot mot 0,50 Norgespris: spart 7 kr
    c.add(at(3), 10, 1.20, 0.50, 5000, False)
    s = c.summary(at(3))
    assert s["today"] == {"kwh": 10.0, "norges": 5.0, "spot": 12.0, "saved": 7.0}
    assert s["month"]["saved"] == 7.0
    # Billig spot gir tap
    c.add(at(4), 10, 0.20, 0.50, 5000, False)
    assert c.summary(at(4))["today"]["saved"] == -3.0
    assert c.summary(at(4))["month"]["saved"] == 4.0
    assert list(c.summary(at(4))["days"]) == ["2026-11-03", "2026-11-04"]


def test_vat_and_cap():
    c = CostTracker()
    # Mva legges på spot: 1,00 blir 1,25
    c.add(at(1), 4, 1.00, 0.50, 5, True)
    assert c.summary(at(1))["today"]["spot"] == 5.0
    assert c.summary(at(1))["today"]["norges"] == 2.0
    # Taket er 5 kWh: 1 kWh med Norgespris, 3 kWh med spot
    c.add(at(1), 4, 1.00, 0.50, 5, True)
    today = c.summary(at(1))["today"]
    assert today["norges"] == 2.0 + 0.5 + 3 * 1.25
    assert today["spot"] == 10.0


def test_months_and_restore():
    c = CostTracker()
    c.add(at(30), 2, 1.0, 0.5, 5000, False)
    december = dt_util.as_utc(
        datetime(2026, 12, 2, 12, tzinfo=dt_util.DEFAULT_TIME_ZONE)
    )
    c.add(december, 2, 1.0, 0.5, 5000, False)
    s = c.summary(december)
    assert s["last_month"]["saved"] == 1.0
    assert s["month"]["saved"] == 1.0
    assert list(s["days"]) == ["2026-12-02"]
    d = CostTracker()
    d.restore(c.as_dict())
    assert d.summary(december) == s


async def test_cost_from_house_meter(hass, calls, freezer):
    set_heater(hass, "climate.stue", "off")
    set_power(hass, "sensor.hus", 6000)
    hass.states.async_set("sensor.spot", "150", {"unit_of_measurement": "øre/kWh"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        data={
            "heaters": ["climate.stue"],
            "house_power": "sensor.hus",
            "spot_sensor": "sensor.spot",
        },
        options={**DEFAULTS, "norgespris": 0.5},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    assert c.spot_price == 1.5
    for i in range(30):
        freezer.tick(timedelta(seconds=60))
        set_power(hass, "sensor.hus", 6000 + i % 2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    today = c.cost.summary(dt_util.utcnow())["today"]
    # Minst 3 kWh på 30 minutter med 6 kW (timen før start er estimert)
    assert today["kwh"] > 2.9
    assert abs(today["saved"] - today["kwh"] * 1.0) < 0.05
