"""Feil i ferien rettet i 3.72.1."""

from datetime import timedelta

from homeassistant.core import ServiceCall, SupportsResponse
from homeassistant.util import dt as dt_util

from custom_components.effektstyring.vacation import Vacation

from .conftest import set_heater
from .test_heaterlist import setup_list, step
from .test_vacation import run, setpoints  # noqa: F401 - setpoints er et testoppsett

PUMP = "climate.varmepumpe"
CAL = "calendar.familie"


async def calendar(hass, event: dict) -> dict:
    """Falsk kalender med én hendelse som kan endres."""
    await hass.config.async_set_time_zone("Europe/Oslo")

    async def events(call: ServiceCall):
        return {CAL: {"events": [event]}}

    hass.services.async_register(
        "calendar", "get_events", events, supports_response=SupportsResponse.ONLY
    )
    return event


async def test_home_early_does_not_restart_calendar_trip(
    hass,
    calls,
    setpoints,  # noqa: F811
    freezer,
):
    freezer.move_to("2026-12-11 09:58:00+01:00")
    await calendar(
        hass, {"start": "2026-12-11", "end": "2026-12-20", "summary": "Ferie"}
    )
    hass.states.async_set("person.a", "not_home")
    entry = await setup_list(
        hass,
        calls,
        data={"vacation_calendar": CAL, "vacation_persons": ["person.a"]},
    )
    vac = entry.runtime_data.vacation
    await run(hass, freezer, entry, 5)
    assert "climate.stue" in vac.applied
    freezer.tick(timedelta(days=2))
    hass.states.async_set("person.a", "home")
    await run(hass, freezer, entry, 12)
    assert not vac.applied
    # Kalenderen leses igjen: hendelsen varer fortsatt, men turen er over
    await run(hass, freezer, entry, 40)
    assert not vac.away_now(dt_util.utcnow())
    assert not vac.applied
    # Også etter omstart et par døgn senere
    freezer.tick(timedelta(days=3))
    stored = vac.as_dict()
    vac.restore(stored)
    vac._calendar_at = None
    await run(hass, freezer, entry, 3)
    assert not vac.away_now(dt_util.utcnow())


async def test_deleted_calendar_trip_stays_deleted(hass, calls, setpoints, freezer):  # noqa: F811
    freezer.move_to("2026-12-01 09:00:00+01:00")
    await calendar(
        hass, {"start": "2026-12-11", "end": "2026-12-20", "summary": "Ferie"}
    )
    entry = await setup_list(hass, calls, data={"vacation_calendar": CAL})
    vac = entry.runtime_data.vacation
    await run(hass, freezer, entry, 2)
    (trip,) = vac.upcoming(dt_util.utcnow())
    vac.delete_trip(trip.id)
    await run(hass, freezer, entry, 35)
    assert vac.upcoming(dt_util.utcnow()) == []


async def test_ongoing_calendar_trip_follows_new_end(hass, calls, setpoints, freezer):  # noqa: F811
    freezer.move_to("2026-12-11 09:58:00+01:00")
    event = await calendar(
        hass, {"start": "2026-12-11", "end": "2026-12-14", "summary": "Ferie"}
    )
    entry = await setup_list(hass, calls, data={"vacation_calendar": CAL})
    vac = entry.runtime_data.vacation
    await run(hass, freezer, entry, 5)
    assert vac.away_now(dt_util.utcnow())
    event["end"] = "2026-12-16"
    await run(hass, freezer, entry, 35)
    (trip,) = vac.trips
    assert dt_util.as_local(trip.end).isoformat().startswith("2026-12-15T12:00")


async def test_unavailable_thermostat_is_restored_later(
    hass,
    calls,
    setpoints,  # noqa: F811
    freezer,
):
    """Borte ved hjemkomst: settpunktet settes når termostaten svarer igjen."""
    freezer.move_to("2026-12-04 08:00:00+01:00")
    set_heater(hass, PUMP, "heat", current=22.0, target=22.0)
    entry = await setup_list(hass, calls, data={"vacation_extra": [PUMP]})
    vac = entry.runtime_data.vacation
    # Bare senking ved avreise
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "vacation_devices": {PUMP: {"type": "heater", "action": "lower"}},
        },
    )
    vac.start_now()
    await run(hass, freezer, entry, 2)
    assert hass.states.get(PUMP).attributes["temperature"] == 16
    low = hass.states.get(PUMP)
    hass.states.async_set(PUMP, "unavailable")
    vac.stop_now()
    await run(hass, freezer, entry, 3)
    assert not vac.away_now(dt_util.utcnow())
    hass.states.async_set(PUMP, low.state, low.attributes)
    await run(hass, freezer, entry, 2)
    assert hass.states.get(PUMP).attributes["temperature"] == 22
    assert PUMP not in vac.applied


async def test_not_lowered_again_when_warm_before_return(
    hass,
    calls,
    setpoints,  # noqa: F811
    freezer,
):
    freezer.move_to("2026-12-04 08:00:00+01:00")
    entry = await setup_list(hass, calls)
    vac = entry.runtime_data.vacation
    start = dt_util.utcnow()
    vac.add_trip("Hytta", start, start + timedelta(days=1))
    await run(hass, freezer, entry, 2)
    set_heater(hass, "climate.stue", "off", current=16.0, target=16.0)
    freezer.move_to("2026-12-05 05:30:00+01:00")
    await run(hass, freezer, entry, 2)
    assert "climate.stue" not in vac.applied
    # Varmt alt en time senere: skal ikke senkes igjen før hjemkomst
    set_heater(hass, "climate.stue", "heat", current=21.0, target=21.0)
    await run(hass, freezer, entry, 5)
    assert "climate.stue" not in vac.applied


async def test_turning_back_forgets_arrival(hass, calls, setpoints, freezer):  # noqa: F811
    """Kjørte mot hjemmet en stund, men snudde: ferien skal ikke ta slutt."""
    freezer.move_to("2026-12-04 08:00:00+01:00")
    far = {"unit_of_measurement": "km"}
    hass.states.async_set("sensor.hjem_a_distance", "100", far)
    hass.states.async_set("sensor.hjem_a_direction_of_travel", "stationary")
    entry = await setup_list(
        hass, calls, data={"vacation_proximity": ["sensor.hjem_a_distance"]}
    )
    vac = entry.runtime_data.vacation
    now = dt_util.utcnow()
    vac.add_trip("Hytta", now, now + timedelta(days=5))
    await run(hass, freezer, entry, 2)
    hass.states.async_set("sensor.hjem_a_direction_of_travel", "towards")
    await run(hass, freezer, entry, 12)
    assert vac.eta is not None
    # En kort stopp på veien glemmer ikke ankomsten
    hass.states.async_set("sensor.hjem_a_direction_of_travel", "stationary")
    await run(hass, freezer, entry, 10)
    assert vac.eta is not None
    assert "climate.stue" not in vac.applied  # varmer opp
    set_heater(hass, "climate.stue", "off", current=20.9, target=21.0)
    await run(hass, freezer, entry, 25)
    assert vac.eta is None
    assert vac.away_now(dt_util.utcnow())
    assert "climate.stue" in vac.applied  # senket igjen til planlagt hjemkomst


async def test_old_legionella_time_does_not_fill_at_departure(
    hass,
    calls,
    setpoints,  # noqa: F811
    freezer,
):
    freezer.move_to("2026-12-04 08:00:00+01:00")
    entry = await setup_list(hass, calls, vacation_water="off")
    vac: Vacation = entry.runtime_data.vacation
    vac.water["last_full"] = "2026-07-20T10:00:00+00:00"
    vac.start_now()
    assert vac.water_hold(dt_util.utcnow()) == "hold"
    assert vac.water_hold(dt_util.utcnow() + timedelta(days=7, minutes=1)) == "boost"


async def pump_entry(hass, calls, **options):
    set_heater(hass, PUMP, "heat", current=22.0, target=22.0)
    entry = await setup_list(
        hass,
        calls,
        data={
            "vacation_extra": [PUMP],
            "comfort_entity": PUMP,
            "setback_entities": [PUMP],
        },
        comfort_enabled=True,
        comfort_1_time="05:00",
        comfort_1_temp=23.0,
        vacation_devices={PUMP: {"type": "heater", "action": "lower"}},
        **options,
    )
    return entry, entry.runtime_data.vacation, entry.runtime_data.load.comfort


async def test_comfort_plan_waits_during_vacation(hass, calls, setpoints, freezer):  # noqa: F811
    freezer.move_to("2026-12-04 08:00:00+01:00")
    entry, vac, comfort = await pump_entry(hass, calls)
    vac.start_now()
    await run(hass, freezer, entry, 2)
    assert hass.states.get(PUMP).attributes["temperature"] == 16
    await comfort._apply_point(0)
    assert hass.states.get(PUMP).attributes["temperature"] == 16
    vac.stop_now()
    await step(hass, freezer, entry)
    # Hjemme: temperaturen planen sier
    assert hass.states.get(PUMP).attributes["temperature"] == 23


async def test_night_setback_and_vacation(hass, calls, setpoints, freezer):  # noqa: F811
    freezer.move_to("2026-12-04 23:00:00+01:00")
    await hass.config.async_set_time_zone("Europe/Oslo")
    entry, vac, comfort = await pump_entry(hass, calls, setback_enabled=True)
    now = dt_util.utcnow()
    # Senket av nattsenk først, så ferie: det vanlige huskes, ikke det senkede
    await comfort._begin(now)
    assert hass.states.get(PUMP).attributes["temperature"] == 20
    vac.start_now()
    await run(hass, freezer, entry, 2)
    assert vac.applied[PUMP]["setpoint"] == 22
    await comfort._end("time")
    assert hass.states.get(PUMP).attributes["temperature"] == 16
    # Bilen lader i ferien: ingen ny senking
    await comfort._begin(now)
    assert hass.states.get(PUMP).attributes["temperature"] == 16
    vac.stop_now()
    await step(hass, freezer, entry)
    assert hass.states.get(PUMP).attributes["temperature"] == 22
