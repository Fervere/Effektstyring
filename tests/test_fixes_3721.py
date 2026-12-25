"""Feil rettet i 3.72.1: effekttopp, laderstatus, fridager og flimring."""

from datetime import date, datetime, timedelta

from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.effektstyring.const import OPT_HOUR_LIMIT, OPT_HOUR_MODE

from .test_load import (  # noqa: F401 - load_entry er et testoppsett
    P,
    load_entry,
    meter,
    state,
    wait,
)

RISK = f"binary_sensor.{P}_effekttopp_fare"


async def set_options(hass, entry, **values) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, **values})
    await hass.async_block_till_done()


async def at(hass, freezer, when: str, base: float) -> None:
    """Gå til tidspunktet i små steg, så timesmåleren henger med."""
    target = dt_util.parse_datetime(when)
    while dt_util.utcnow() < target:
        freezer.tick(min(timedelta(seconds=30), target - dt_util.utcnow()))
        async_fire_time_changed(hass)
        await meter(hass, base)


async def test_peak_risk_ignores_short_and_early_peaks(hass, load_entry, freezer):  # noqa: F811
    await set_options(
        hass,
        load_entry,
        **{OPT_HOUR_MODE: "fixed", OPT_HOUR_LIMIT: 5, "charge_mode": "off"},
    )
    await at(hass, freezer, "2026-12-02 12:05:00+00:00", 1000)
    # 8 kW fem minutter ut i timen: for tidlig til å si noe
    await wait(hass, freezer, 120, 8000)
    assert load_entry.runtime_data.hour_projected > 5
    assert state(hass, RISK) == "off"
    await at(hass, freezer, "2026-12-02 12:25:00+00:00", 1000)
    # En kort topp etter 20 minutter
    await wait(hass, freezer, 30, 12000)
    assert load_entry.runtime_data.hour_projected > 5
    assert state(hass, RISK) == "off"
    await wait(hass, freezer, 60, 1000)
    # Varer det, går varselet på, og slår ikke av på et kort dykk
    await wait(hass, freezer, 130, 12000)
    assert state(hass, RISK) == "on"
    await wait(hass, freezer, 60, 500)
    assert state(hass, RISK) == "on"
    await wait(hass, freezer, 130, 500)
    assert state(hass, RISK) == "off"


async def test_peak_risk_when_limit_is_passed_and_new_hour(hass, load_entry, freezer):  # noqa: F811
    await set_options(
        hass,
        load_entry,
        **{OPT_HOUR_MODE: "fixed", OPT_HOUR_LIMIT: 1, "charge_mode": "off"},
    )
    # Grensen er passert i kWh: gjelder også tidlig i timen
    await at(hass, freezer, "2026-12-02 12:12:00+00:00", 9000)
    assert load_entry.runtime_data.hour.energy > 1
    assert state(hass, RISK) == "on"
    await at(hass, freezer, "2026-12-02 13:00:30+00:00", 500)
    assert state(hass, RISK) == "off"


async def test_peak_risk_uses_the_limit_that_is_controlled(hass, load_entry, freezer):  # noqa: F811
    """Fast grense 5, men det styres etter trinnet (10): 6 kWh er ikke en fare."""
    load = load_entry.runtime_data.load
    load.daily_peaks = {"2026-12-01": 6.0, "2026-11-30": 6.0}
    await set_options(
        hass,
        load_entry,
        **{
            OPT_HOUR_MODE: "tier",
            OPT_HOUR_LIMIT: 5,
            "max_tier": "2",
            "charge_mode": "off",
        },
    )
    await at(hass, freezer, "2026-12-02 12:30:00+00:00", 6000)
    assert load.hour_limit_used == 10
    assert load_entry.runtime_data.hour_projected > 5
    assert hass.states.get(RISK).attributes["limit_kwh"] == 10
    assert state(hass, RISK) == "off"


async def test_limited_does_not_flicker(hass, load_entry, easee, freezer):  # noqa: F811
    load = load_entry.runtime_data.load
    await set_options(hass, load_entry, car_max_amps=31)
    now = dt_util.utcnow()

    def target(base: float, seconds: float) -> str:
        load._car_target(base, 10350, 230, 0, now + timedelta(seconds=seconds))
        return load.reason

    load.instant_allowed = 10350
    assert target(3500, 0) == "limited"
    assert target(3000, 5) == "limited"  # nok plass i fem sekunder
    assert target(3500, 10) == "limited"
    assert target(3000, 60) == "limited"
    assert target(3000, 71) == "charging"
    assert target(3500, 75) == "limited"  # mindre plass vises straks


def timeline(entry) -> list[str]:
    return [i["text"] for i in entry.runtime_data.load.timeline.as_list()]


async def test_restart_of_charger_is_not_a_disconnect(hass, load_entry):  # noqa: F811
    async def status(*values):
        for value in values:
            hass.states.async_set("sensor.lader_status", value)
            await hass.async_block_till_done()

    load = load_entry.runtime_data.load
    await status("disconnected")
    before = timeline(load_entry)
    await status("unavailable", "unknown", "unknown 0")
    assert load.car_connected is None
    await status("disconnected")
    assert timeline(load_entry) == before
    await status("unknown 0", "awaiting_start")
    assert "Bilen koblet til" in timeline(load_entry)[0]


@pytest.mark.parametrize(
    ("today", "when", "calendar", "cheap"),
    [
        ("off", "2026-12-06 12:00", {}, True),  # søndag, i dag
        ("off", "2026-12-07 12:00", {}, False),  # mandag, sett fra søndag
        ("off", "2026-12-07 23:00", {}, True),
        ("off", "2026-12-04 12:00", {}, False),  # fredag, i analysen
        ("off", "2026-12-07 12:00", {date(2026, 12, 7): False}, True),  # helligdag
        ("on", "2026-12-06 12:00", {}, False),  # sensoren bestemmer i dag
    ],
)
async def test_day_off_is_only_today(
    hass,
    load_entry,  # noqa: F811
    freezer,
    today,
    when,
    calendar,
    cheap,
):
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-12-06 10:00:00+01:00")
    hass.states.async_set("binary_sensor.arbeidsdag", today)
    load_entry.runtime_data.workdays = calendar
    moment = datetime.fromisoformat(when).replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
    assert load_entry.runtime_data.load.is_cheap_hour(moment) is cheap


async def test_ready_by_departure_uses_what_the_car_draws(hass, load_entry):  # noqa: F811
    load = load_entry.runtime_data.load
    await set_options(hass, load_entry, charge_mode="plan")
    hass.states.async_set("sensor.soc", "60")
    left = load.charge_kwh_left
    load.plan = {"hours": left / (16 * 230 / 1000) * 1.1, "amps": 16}
    load.car_ratio = 1.0
    assert load.ready_by_departure is True
    load.car_ratio = 0.5  # bilen trekker bare halvparten av grensen
    assert load.ready_by_departure is False
