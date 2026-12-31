# ruff: noqa: F811
"""Billaderen: start uten at ovnene betaler for det, og ovner som gir plass."""

from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .test_load import P, V, amps, load_entry, meter, state, wait  # noqa: F401


async def _stop_car(hass, freezer, load, easee, base=3000):
    """Bilen frakoblet og koblet til igjen, så neste kommando er en start."""
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 20, base)
    assert amps(easee) == 0
    easee.clear()
    load._stop_capacity_at = None


async def test_start_needs_margin(hass, load_entry, easee, freezer):
    load = load_entry.runtime_data.load
    await _stop_car(hass, freezer, load, easee, 8800)
    hass.states.async_set("sensor.lader_status", "awaiting_start")
    # (10350 - 8800) / 230 = 6,7 A: nok til 6 A, men ikke 6 A + 500 W
    await wait(hass, freezer, 60, 8800)
    assert easee == []
    assert state(hass, f"sensor.{P}_ladestatus") == "no_capacity"
    await wait(hass, freezer, 20, 8000)
    assert amps(easee) >= 6


async def test_start_is_not_counted_as_house_load(hass, load_entry, easee, freezer):
    load = load_entry.runtime_data.load
    await _stop_car(hass, freezer, load, easee, 7000)
    hass.states.async_set("sensor.lader_status", "awaiting_start")
    await wait(hass, freezer, 65, 7000)
    started = amps(easee)
    assert started >= 6
    # Måleren viser bilen med en gang, laderens egen måling kommer 15 s senere
    for _ in range(3):
        hass.states.async_set("sensor.lader_effekt", "0", {"unit_of_measurement": "W"})
        total = 7000 + started * V
        hass.states.async_set("sensor.hus", str(total), {"unit_of_measurement": "W"})
        hass.states.async_set(
            "sensor.l1", str(round(total / V, 2)), {"unit_of_measurement": "A"}
        )
        freezer.tick(5)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert load.settling
        assert load.base == pytest.approx(7000, abs=300)
    assert all(c["current_p1"] > 0 for c in easee)
    await wait(hass, freezer, 30, 7000, started)
    assert not load.settling
    assert load.car_ramp_n == 1
    assert load.car_ramp_s < 60  # lært: raskere enn utgangspunktet


async def test_car_waits_while_loads_are_shed(hass, load_entry, easee, freezer):
    load = load_entry.runtime_data.load
    hass.states.async_set("binary_sensor.arbeidsdag", "off")  # billig hele dagen
    hass.states.async_set("sensor.lader_status", "awaiting_start")
    hass.config_entries.async_update_entry(
        load_entry, options={**load_entry.options, "charge_mode": "smart"}
    )
    await hass.async_block_till_done()
    load = load_entry.runtime_data.load
    load.charger_amps = 0
    load.level = 1
    # Plass nok, men en last er utkoblet: bilen venter
    assert load._car_target(3000, 10350, V, 500) == 0
    assert load.adjust_cause == "shed"
    # «Lad nå»: starter likevel
    hass.config_entries.async_update_entry(
        load_entry, options={**load_entry.options, "charge_mode": "on"}
    )
    await hass.async_block_till_done()
    load = load_entry.runtime_data.load
    load.charger_amps = 0
    load.level = 1
    assert load._car_target(3000, 10350, V, 500) >= 6


async def test_heaters_yield_to_charge_now(hass, load_entry, easee, freezer):
    c = load_entry.runtime_data
    hass.config_entries.async_update_entry(
        load_entry, options={**load_entry.options, "list_budget_car_w": 1000}
    )
    await hass.async_block_till_done()
    c = load_entry.runtime_data
    lst = c.heater_list
    normal = lst.budget
    # «Lad nå» og bilen får mindre enn den vil ha (31 av 32 A er for lite å telle)
    await wait(hass, freezer, 30, 6000, 15)
    assert not c.load.heat_yield
    await wait(hass, freezer, 130, 6000, 15)  # etter at målingene har satt seg
    assert c.load.heat_yield
    assert lst.budget == 1000
    # Kalde ovner slipper inn likevel
    cold = c.heaters["climate.gang"]
    cold.deviation = -5.0
    assert lst.is_cold(cold)
    assert lst.fits([cold], [])
    # Bilen får nok: plassen tilbake etter fem minutter
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 20, 3000)
    assert not c.load.heat_yield
    assert lst.budget == normal


async def test_no_raise_in_last_minutes_of_hour(hass, load_entry, easee, freezer):
    """Siste fem minutter: bilen økes ikke, men tas ned hvis timen går over."""
    from datetime import datetime

    hass.config_entries.async_update_entry(
        load_entry,
        options={**load_entry.options, "hour_mode": "fixed", "hour_limit": 8.0},
    )
    load = load_entry.runtime_data.load
    await wait(hass, freezer, 20, 1000, amps(easee))
    hour = load.rotation.hour
    load.hour_limit_used = 8.0
    load.base_avg_w = 1000.0
    load.charger_amps = 10

    def at(minute: int, used: float) -> int:
        now = dt_util.as_utc(
            datetime(2026, 12, 2, 10, minute, 0, tzinfo=dt_util.get_default_time_zone())
        )
        hour.hour_start = now.replace(minute=0, second=0, microsecond=0)
        hour.energy = used
        return load._hour_amps(now, 1000.0, V, 0.0)

    assert at(50, 2.0) > 10  # god plass: øker
    assert at(56, 2.0) == 10  # for sent: holder
    assert at(56, 7.9) < 10  # timen går over: ned likevel
    load.charger_amps = 0
    assert at(57, 2.0) == 0  # starter ikke


async def test_hour_uses_what_the_car_draws(hass, load_entry, easee, freezer):
    """Trekker bilen 80 % av grensen, tåler timen høyere ladestrøm."""
    load = load_entry.runtime_data.load
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    hour = load.rotation.hour
    hour.hour_start, hour.energy = now, 0.0
    load.hour_limit_used, load.base_avg_w = 5.0, 1000.0
    load.charger_amps, load.settling = 10, False
    load.car_w = 0.8 * 10 * V

    def amps_now() -> int:
        return load._hour_amps(now, 1000.0, V, 0.0)

    load.car_ratio, load.car_ratio_n = 0.8, 4
    plain = amps_now()  # for få målinger: regner med full strøm
    assert load.hour_estimate == round(1.0 + 10 * V / 1000, 2)
    load.car_ratio_n = 5
    assert load._hour_amps(now, 1000.0, V, 0.0) > plain
    assert load.hour_estimate == round(1.0 + 8 * V / 1000, 2)
    # Trekker den mer enn lært akkurat nå, gjelder målingen
    load.car_w = 10 * V
    assert amps_now() == plain
    # Etter en endring er målingen ikke til å stole på ennå
    load.settling = True
    assert amps_now() > plain


async def test_possible_shown_without_plan(hass, load_entry, easee, freezer):
    """«Mulig nå» viser plassen selv når planen ikke vil lade."""
    load = load_entry.runtime_data.load
    hass.states.async_set("binary_sensor.arbeidsdag", "on")
    hass.config_entries.async_update_entry(
        load_entry, options={**load_entry.options, "charge_mode": "off"}
    )
    await hass.async_block_till_done()
    load = load_entry.runtime_data.load
    await wait(hass, freezer, 20, 6000)
    # (10350 - 6000) / 230 = 18,9 A
    assert load.charger_possible == 18
    assert state(hass, f"sensor.{P}_ladestrom") is not None
