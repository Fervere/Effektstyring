"""Tester for Norgespris mot spotpris."""

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util
import pytest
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
    c.add(at(3), 10, 1.20, 0.50, 5000)
    s = c.summary(at(3))
    assert s["today"] == {
        "kwh": 10.0,
        "norges": 5.0,
        "actual": 5.0,
        "spot": 12.0,
        "saved": 7.0,
        "raw": None,
        "saved_raw": None,
        "support": None,
        "raw_kwh": 0.0,
        "raw_partial": False,
    }
    assert s["month"]["saved"] == 7.0
    # Billig spot gir tap
    c.add(at(4), 10, 0.20, 0.50, 5000)
    assert c.summary(at(4))["today"]["saved"] == -3.0
    assert c.summary(at(4))["month"]["saved"] == 4.0
    assert list(c.summary(at(4))["days"]) == ["2026-11-03", "2026-11-04"]


def test_vat_and_cap():
    c = CostTracker()
    # Mva legges på spot: 1,00 blir 1,25
    c.add(at(1), 4, 1.25, 0.50, 5)
    assert c.summary(at(1))["today"]["spot"] == 5.0
    assert c.summary(at(1))["today"]["norges"] == 2.0
    # Taket er 5 kWh: 1 kWh med Norgespris, 3 kWh med spot
    c.add(at(1), 4, 1.25, 0.50, 5)
    today = c.summary(at(1))["today"]
    assert today["norges"] == 2.0 + 0.5 + 3 * 1.25
    assert today["spot"] == 10.0


def test_months_and_restore():
    c = CostTracker()
    c.add(at(30), 2, 1.0, 0.5, 5000)
    december = dt_util.as_utc(
        datetime(2026, 12, 2, 12, tzinfo=dt_util.DEFAULT_TIME_ZONE)
    )
    c.add(december, 2, 1.0, 0.5, 5000)
    s = c.summary(december)
    assert s["last_month"]["saved"] == 1.0
    assert s["month"]["saved"] == 1.0
    assert list(s["days"]) == ["2026-12-02"]
    d = CostTracker()
    d.restore(c.as_dict())
    assert d.summary(december) == s


async def test_cost_from_house_meter(hass, calls, freezer):
    freezer.move_to("2026-12-02 12:02:00+00:00")  # tidlig i timen
    set_heater(hass, "climate.stue", "off")
    set_power(hass, "sensor.hus", 6000)
    hass.states.async_set("sensor.spot", "150", {"unit_of_measurement": "øre/kWh"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=3,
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
    p = c.prices()
    per_kwh = p.spot.total - p.norgespris.total
    assert abs(today["saved"] - today["kwh"] * per_kwh) < 0.05
    # Sensorene for i dag: med spotpris og spart med Norgespris
    spot = float(hass.states.get("sensor.effektstyring_stromkostnad_spot_i_dag").state)
    saved = float(hass.states.get("sensor.effektstyring_spart_norgespris_i_dag").state)
    assert spot == pytest.approx(today["spot"], abs=0.02)
    assert saved == pytest.approx(today["saved"], abs=0.02)


def test_without_spot_and_consumers():
    c = CostTracker()
    # Uten spotpris: bare Norgespris, ingen «spart»
    c.add(at(5), 2, None, 0.5, 5000, {"water": 0.5, "climate.stue": 1.0})
    s = c.summary(at(5))
    assert s["today"]["norges"] == 1.0
    assert s["today"]["saved"] is None
    uses = s["uses"]["today"]
    assert uses["water"] == {"kwh": 0.5, "kr": 0.25}
    assert uses["climate.stue"]["kr"] == 0.5
    assert uses["rest"]["kwh"] == 0.5
    # Forbrukere over huset skaleres ned, resten blir 0
    c.add(at(5), 1, 1.0, 0.5, 5000, {"water": 2.0})
    uses = c.summary(at(5))["uses"]["today"]
    assert uses["water"]["kwh"] == 1.5
    assert uses["rest"]["kwh"] == 0.5
    # Spart regnes bare for minuttene med spotpris
    assert c.summary(at(5))["today"]["saved"] == 0.5
    assert c.total(at(5), "month", "norges") == 1.5


def test_restore_old_format():
    c = CostTracker()
    c.restore(
        {
            "days": {"2026-11-05": {"kwh": 10, "norges": 5, "spot": 12}},
            "months": {"2026-11": {"kwh": 10, "norges": 5, "spot": 12}},
        }
    )
    assert c.summary(at(5))["month"]["saved"] == 7.0


async def test_consumers_and_sensors(hass, calls, freezer):
    freezer.move_to("2026-12-02 12:02:00+00:00")  # tidlig i timen
    set_heater(hass, "climate.stue", "off")
    set_power(hass, "sensor.hus", 3000)
    hass.states.async_set(
        "sensor.vask", "1000", {"unit_of_measurement": "W", "device_class": "power"}
    )
    hass.states.async_set("sensor.np", "1.20", {"unit_of_measurement": "NOK/kWh"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=3,
        data={
            "heaters": ["climate.stue"],
            "house_power": "sensor.hus",
            "norgespris_sensor": "sensor.np",
            "consumers": ["sensor.vask"],
        },
        options={**DEFAULTS, "grid_fixed_fee": 300},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    assert c.norgespris == 1.2
    for i in range(20):
        freezer.tick(timedelta(seconds=60))
        set_power(hass, "sensor.hus", 3000 + i % 2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    uses = c.cost.uses(dt_util.utcnow(), "today")
    # Vaskemaskinen: 1 kW i ca. 19 minutter
    assert 0.28 < uses["sensor.vask"]["kwh"] < 0.34
    assert abs(uses["sensor.vask"]["kr"] - uses["sensor.vask"]["kwh"] * 1.2) < 0.01
    assert uses["rest"]["kwh"] > uses["sensor.vask"]["kwh"]
    state = hass.states.get("sensor.effektstyring_stromkostnad_i_dag")
    assert float(state.state) > 0
    assert "sensor.vask" in state.attributes or "Resten av huset" in state.attributes
    assert hass.states.get("sensor.effektstyring_spart_norgespris_maned") is None


@pytest.mark.freeze_time("2026-12-01 12:00:00+01:00")  # satsene for 2026
async def test_migrates_prices_to_ore(hass, calls):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=1,
        data={"heaters": ["climate.stue"], "house_power": "sensor.hus"},
        options={**DEFAULTS, "grid_day": 0.32, "supplier_markup": 0.059},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 5
    assert entry.options["grid_day"] == pytest.approx(32)
    assert entry.options["supplier_markup"] == pytest.approx(5.9)
    s = entry.runtime_data.price_settings()
    assert s.grid_day == pytest.approx(0.32 / 1.25)


def test_spot_without_support():
    c = CostTracker()
    # 10 kWh: spot med støtte 1,00, uten støtte 2,00, Norgespris 0,50
    c.add(at(3), 10, 1.00, 0.50, 5000, over_cap=2.00)
    today = c.summary(at(3))["today"]
    assert today["raw"] == 20.0
    assert today["support"] == 10.0
    assert today["saved"] == 5.0
    assert today["saved_raw"] == 15.0
    assert not today["raw_partial"]
    # Uten tallet for spot uten støtte: bare delvis
    c.add(at(3), 10, 1.00, 0.50, 5000)
    assert c.summary(at(3))["today"]["raw_partial"]
    # Overlever lagring, også gamle data uten feltene
    d = c.as_dict()
    for bucket in d["days"].values():
        bucket.pop("raw")
    c2 = CostTracker()
    c2.restore(d)
    assert c2.summary(at(3))["today"]["raw"] is None


def test_days_kept_thirteen_months_and_months_five_years():
    c = CostTracker()
    for months_back in reversed(range(0, 30)):
        when = dt_util.as_utc(
            datetime(2027, 12, 15, 12, tzinfo=dt_util.DEFAULT_TIME_ZONE)
        ) - timedelta(days=30 * months_back)
        c.add(when, 1.0, 1.0, 0.5, 5000)
    days = sorted({d[:7] for d in c.days})
    assert len(days) == 13
    assert len(c.months) == 30
