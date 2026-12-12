"""Ventilasjon: lavere trinn når alle er ute."""

from datetime import timedelta

from homeassistant.core import ServiceCall
from homeassistant.util import dt as dt_util

from .test_heaterlist import setup_list, step

FAN = "select.ahu_viftevalg"
OPTIONS = ["Trinn 1", "Trinn 2", "Trinn 3"]


async def setup(hass, calls, freezer):
    freezer.move_to("2026-12-06 08:00:00+01:00")
    hass.states.async_set(FAN, "Trinn 2", {"options": OPTIONS})
    hass.states.async_set("person.a", "home")
    hass.states.async_set("person.b", "home")
    hass.states.async_set("sensor.ahu_varmer_kapasitet", "0")
    hass.states.async_set("input_boolean.barnevakt", "off")
    hass.states.async_set("switch.baby_sover", "off")
    log = []

    async def select(call: ServiceCall) -> None:
        log.append(call.data["option"])
        hass.states.async_set(FAN, call.data["option"], {"options": OPTIONS})

    entry = await setup_list(
        hass,
        calls,
        data={
            "vent_fan": FAN,
            "vent_persons": ["person.a", "person.b"],
            "vent_home_option": "Trinn 2",
            "vent_away_option": "Trinn 1",
            "vent_heater": "sensor.ahu_varmer_kapasitet",
            "vent_home_entities": ["input_boolean.barnevakt", "switch.baby_sover"],
        },
    )
    # Etter oppsettet: select-komponenten registrerer sin egen tjeneste
    hass.services.async_register("select", "select_option", select)
    return entry, log


async def run(hass, freezer, entry, minutes):
    for _ in range(minutes):
        await step(hass, freezer, entry, seconds=60)


async def test_away_after_delay_and_back(hass, calls, freezer):
    entry, log = await setup(hass, calls, freezer)
    vent = entry.runtime_data.ventilation
    hass.states.async_set("person.a", "not_home")
    await run(hass, freezer, entry, 20)
    assert log == []  # én er hjemme
    hass.states.async_set("person.b", "not_home")
    await run(hass, freezer, entry, 10)
    assert log == []  # under 15 min
    await run(hass, freezer, entry, 7)
    assert log == ["Trinn 1"]
    assert vent.applied
    hass.states.async_set("person.b", "home")
    await run(hass, freezer, entry, 1)
    assert log == ["Trinn 1", "Trinn 2"]
    assert not vent.applied


async def test_boost_is_left_alone(hass, calls, freezer):
    entry, log = await setup(hass, calls, freezer)
    hass.states.async_set(FAN, "Trinn 3", {"options": OPTIONS})  # dusj
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("person.b", "not_home")
    await run(hass, freezer, entry, 20)
    assert log == []
    # Boosten er ferdig mens alle er ute: nå kan den settes ned
    hass.states.async_set(FAN, "Trinn 2", {"options": OPTIONS})
    await run(hass, freezer, entry, 1)
    assert log == ["Trinn 1"]


async def test_changed_by_someone_else_is_released(hass, calls, freezer):
    entry, log = await setup(hass, calls, freezer)
    vent = entry.runtime_data.ventilation
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("person.b", "not_home")
    await run(hass, freezer, entry, 16)
    assert vent.applied
    hass.states.async_set(FAN, "Trinn 3", {"options": OPTIONS})  # satt for hånd
    await run(hass, freezer, entry, 1)
    assert not vent.applied
    hass.states.async_set("person.a", "home")
    await run(hass, freezer, entry, 1)
    assert log == ["Trinn 1"]  # Trinn 3 får stå


async def test_unknown_person_counts_as_home_and_heater_time(hass, calls, freezer):
    entry, log = await setup(hass, calls, freezer)
    vent = entry.runtime_data.ventilation
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("person.b", "unknown")
    hass.states.async_set("sensor.ahu_varmer_kapasitet", "12")
    await run(hass, freezer, entry, 30)
    assert log == []
    assert vent.heater_seconds_today >= 28 * 60
    info = vent.info()
    assert info["heater_on"] and info["option"] == "Trinn 2"
    # Lagres
    data = vent.as_dict()
    vent.heater_seconds_today = 0
    vent.restore(data)
    assert vent.heater_seconds_today >= 28 * 60
    assert dt_util.utcnow() > dt_util.utcnow() - timedelta(seconds=1)


async def test_home_signal_keeps_fan_up(hass, calls, freezer):
    """Barnevakt eller Baby sover teller som at noen er hjemme."""
    entry, log = await setup(hass, calls, freezer)
    vent = entry.runtime_data.ventilation
    hass.states.async_set("input_boolean.barnevakt", "on")
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("person.b", "not_home")
    await run(hass, freezer, entry, 30)
    assert log == []
    assert not vent.everyone_away()
    assert vent.info()["home_signals"] == ["input_boolean.barnevakt"]
    # Barnevakten går, men babyen sover fortsatt
    hass.states.async_set("switch.baby_sover", "on")
    hass.states.async_set("input_boolean.barnevakt", "off")
    await run(hass, freezer, entry, 30)
    assert log == []
    # Ingen tegn igjen: ned etter forsinkelsen
    hass.states.async_set("switch.baby_sover", "off")
    await run(hass, freezer, entry, 16)
    assert log == ["Trinn 1"]
    # Barnevakten kommer: opp igjen
    hass.states.async_set("input_boolean.barnevakt", "on")
    await run(hass, freezer, entry, 1)
    assert log == ["Trinn 1", "Trinn 2"]


async def test_home_option_set_by_hand_is_kept(hass, calls, freezer):
    """Settes hjemme-trinnet for hånd mens alle er ute, får det stå."""
    entry, log = await setup(hass, calls, freezer)
    vent = entry.runtime_data.ventilation
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("person.b", "not_home")
    await run(hass, freezer, entry, 16)
    assert log == ["Trinn 1"]
    hass.states.async_set(FAN, "Trinn 2", {"options": OPTIONS})  # satt for hånd
    await run(hass, freezer, entry, 30)
    assert log == ["Trinn 1"]
    assert vent.released
    # Noen kommer hjem og går igjen: da kan den senkes på nytt
    hass.states.async_set("person.a", "home")
    await run(hass, freezer, entry, 1)
    assert not vent.released
    hass.states.async_set("person.a", "not_home")
    await run(hass, freezer, entry, 16)
    assert log == ["Trinn 1", "Trinn 1"]
