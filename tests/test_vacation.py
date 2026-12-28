"""Ferie: senk før avreise, varm opp før hjemkomst."""

from datetime import timedelta

from homeassistant.core import ServiceCall, SupportsResponse
from homeassistant.util import dt as dt_util
import pytest

from .conftest import set_heater
from .test_heaterlist import setup_list, step

FLOOR = "climate.bad_gulv"


@pytest.fixture
async def setpoints(hass):
    """Falske set_temperature og set_hvac_mode som oppdaterer tilstanden."""
    log = []

    async def temp(call: ServiceCall) -> None:
        entity_id = call.data["entity_id"]
        log.append(("temp", entity_id, call.data["temperature"]))
        old = hass.states.get(entity_id)
        hass.states.async_set(
            entity_id,
            old.state,
            {**old.attributes, "temperature": call.data["temperature"]},
        )

    async def mode(call: ServiceCall) -> None:
        entity_id = call.data["entity_id"]
        log.append(("mode", entity_id, call.data["hvac_mode"]))
        old = hass.states.get(entity_id)
        hass.states.async_set(entity_id, call.data["hvac_mode"], old.attributes)

    hass.services.async_register("climate", "set_temperature", temp)
    hass.services.async_register("climate", "set_hvac_mode", mode)
    return log


async def run(hass, freezer, entry, minutes):
    for _ in range(minutes):
        await step(hass, freezer, entry, seconds=60)


async def test_floor_off_before_and_warm_before_return(hass, calls, setpoints, freezer):
    freezer.move_to("2026-12-04 08:00:00+01:00")
    set_heater(hass, FLOOR, "heat", current=23.0, target=23.0)
    entry = await setup_list(hass, calls, data={"vacation_extra": [FLOOR]})
    c = entry.runtime_data
    vac = c.vacation
    assert vac.device(FLOOR)["type"] == "floor"
    assert vac.device("climate.stue")["temp"] == 16
    start = dt_util.parse_datetime("2026-12-04 18:00:00+01:00")
    end = dt_util.parse_datetime("2026-12-06 12:00:00+01:00")
    vac.add_trip("Hytta", start, end)
    # Gulvvarmen slås av 8 timer før (ikke lært ennå): kl. 10
    await run(hass, freezer, entry, 60)
    assert FLOOR not in vac.applied
    await run(hass, freezer, entry, 70)
    assert vac.applied[FLOOR]["setpoint"] == 23.0
    assert ("temp", FLOOR, 20.0) in setpoints
    assert "climate.stue" not in vac.applied  # ovnene først ved avreise
    freezer.move_to("2026-12-04 18:01:00+01:00")
    await run(hass, freezer, entry, 2)
    assert ("temp", "climate.stue", 16.0) in setpoints
    assert vac.away_now(dt_util.utcnow())
    # Siden får vite hva ferien holder, og hva som er vanlig
    held = vac.held("climate.stue", dt_util.utcnow())
    assert (held["action"], held["normal"], held["target"]) == ("lower", 21.0, 16.0)
    assert dt_util.parse_datetime(held["up"]) < end
    # Rommene har kjølt ned
    set_heater(hass, FLOOR, "heat", current=20.0, target=20.0)
    set_heater(hass, "climate.stue", "off", current=16.0, target=16.0)
    # Gulvvarmen: 20 -> 23 på 12 t (standard) + en halv time: lørdag 23:30
    freezer.move_to("2026-12-05 23:00:00+01:00")
    await run(hass, freezer, entry, 2)
    assert FLOOR in vac.applied
    freezer.move_to("2026-12-05 23:35:00+01:00")
    await run(hass, freezer, entry, 2)
    assert FLOOR not in vac.applied
    assert ("temp", FLOOR, 23.0) in setpoints
    assert "climate.stue" in vac.applied  # ovnen venter
    freezer.move_to("2026-12-06 09:00:00+01:00")
    await run(hass, freezer, entry, 2)
    assert "climate.stue" not in vac.applied
    assert ("temp", "climate.stue", 21.0) in setpoints
    assert vac.held("climate.stue", dt_util.utcnow()) is None
    # Gulvvarmen når 23: oppvarmingen læres
    set_heater(hass, FLOOR, "heat", current=22.9, target=23.0)
    await run(hass, freezer, entry, 1)
    assert vac.learned[FLOOR]["heat"] > 0
    freezer.move_to("2026-12-06 12:01:00+01:00")
    await run(hass, freezer, entry, 2)
    assert not vac.upcoming(dt_util.utcnow())
    assert vac.history[-1]["name"] == "Hytta"


async def test_home_early_ends_vacation(hass, calls, setpoints, freezer):
    freezer.move_to("2026-12-04 08:00:00+01:00")
    hass.states.async_set("person.a", "not_home")
    entry = await setup_list(hass, calls, data={"vacation_persons": ["person.a"]})
    vac = entry.runtime_data.vacation
    vac.start_now()
    await run(hass, freezer, entry, 2)
    assert "climate.stue" in vac.applied
    freezer.tick(timedelta(hours=2))
    hass.states.async_set("person.a", "home")
    await run(hass, freezer, entry, 12)
    assert not vac.applied
    assert not vac.away_now(dt_util.utcnow())


async def test_spare_phone_at_home_does_not_end_vacation(
    hass, calls, setpoints, freezer
):
    """Etter en omstart kan personen stå som hjemme på grunn av reservetelefonen."""
    freezer.move_to("2026-12-04 08:00:00+01:00")
    trackers = {"device_trackers": ["device_tracker.mobil", "device_tracker.reserve"]}
    hass.states.async_set("device_tracker.mobil", "not_home")
    hass.states.async_set("device_tracker.reserve", "home")
    hass.states.async_set("person.a", "not_home", trackers)
    entry = await setup_list(hass, calls, data={"vacation_persons": ["person.a"]})
    vac = entry.runtime_data.vacation
    vac.start_now()
    freezer.tick(timedelta(hours=2))
    hass.states.async_set("person.a", "home", trackers)
    await run(hass, freezer, entry, 15)
    assert vac.away_now(dt_util.utcnow())

    # Mobilen kommer hjem
    hass.states.async_set("device_tracker.mobil", "home")
    await run(hass, freezer, entry, 12)
    assert not vac.away_now(dt_util.utcnow())


async def test_calendar_events_become_trips(hass, calls, setpoints, freezer):
    freezer.move_to("2026-12-01 08:00:00+01:00")

    async def events(call: ServiceCall):
        return {
            "calendar.familie": {
                "events": [
                    {
                        "start": "2026-12-11",
                        "end": "2026-12-14",
                        "summary": "Ferie hytta",
                    },
                    {
                        "start": "2026-12-12T10:00:00+01:00",
                        "end": "2026-12-12T11:00:00+01:00",
                        "summary": "Tannlege",
                    },
                ]
            }
        }

    hass.services.async_register(
        "calendar", "get_events", events, supports_response=SupportsResponse.ONLY
    )
    entry = await setup_list(
        hass, calls, data={"vacation_calendar": "calendar.familie"}
    )
    vac = entry.runtime_data.vacation
    await run(hass, freezer, entry, 2)
    assert len(vac.trips) == 1
    trip = vac.trips[0]
    assert trip.source == "calendar"
    assert dt_util.as_local(trip.start).isoformat().startswith("2026-12-11T10:00")
    assert dt_util.as_local(trip.end).isoformat().startswith("2026-12-13T12:00")


async def test_list_heater_off_on_vacation(hass, calls, setpoints, freezer):
    freezer.move_to("2026-12-04 08:00:00+01:00")
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "vacation_devices": {
                "climate.gang": {"type": "heater", "action": "off", "temp": 16}
            },
        },
    )
    await hass.async_block_till_done()
    for _ in range(3):
        await step(hass, freezer, entry)
    assert "climate.gang" in [h for h in c.heaters if hass.states.get(h).state != "off"]
    c.vacation.start_now()
    for _ in range(4):
        await step(hass, freezer, entry)
    assert c.heaters["climate.gang"].vacation_off
    assert hass.states.get("climate.gang").state == "off"
    c.vacation.stop_now()
    for _ in range(8):
        await step(hass, freezer, entry)
    assert not c.heaters["climate.gang"].vacation_off


async def test_change_type_gets_floor_default_temp(hass, calls, hass_ws_client):
    entry = await setup_list(hass, calls)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "effektstyring/vacation",
            "entry_id": entry.entry_id,
            "action": "device",
            "entity_id": "climate.bad",
            "device_type": "floor",
        }
    )
    msg = await client.receive_json()
    assert msg["success"], msg
    assert entry.runtime_data.vacation.device("climate.bad")["temp"] == 20


async def test_add_and_delete_trip_over_websocket(hass, calls, hass_ws_client):
    entry = await setup_list(hass, calls)
    client = await hass_ws_client(hass)
    base = {"type": "effektstyring/vacation", "entry_id": entry.entry_id}
    await client.send_json_auto_id(
        {
            **base,
            "action": "add",
            "name": "Hytta",
            "start": "2027-01-08T10:00:00",
            "end": "2027-01-10T12:00:00",
        }
    )
    assert (await client.receive_json())["success"]
    vac = entry.runtime_data.vacation
    assert [t.name for t in vac.trips] == ["Hytta"]
    await client.send_json_auto_id(
        {**base, "action": "delete", "trip_id": vac.trips[0].id}
    )
    assert (await client.receive_json())["success"]
    assert vac.trips == []


async def test_floor_heating_is_shown_and_counted(hass, calls, setpoints, freezer):
    from custom_components.effektstyring.panel import _entry_info

    freezer.move_to("2026-12-04 08:00:00+01:00")
    set_heater(hass, FLOOR, "heat", current=22.0, target=23.0)
    hass.states.async_set(
        FLOOR, "heat", {**hass.states.get(FLOOR).attributes, "hvac_action": "heating"}
    )
    hass.states.async_set(
        "sensor.bad_gulv_effekt",
        "800",
        {"unit_of_measurement": "W", "device_class": "power"},
    )
    entry = await setup_list(
        hass,
        calls,
        data={
            "vacation_extra": [FLOOR],
            "heater_power": {FLOOR: "sensor.bad_gulv_effekt"},
        },
    )
    c = entry.runtime_data
    assert c.floors == {FLOOR: "sensor.bad_gulv_effekt"}
    assert FLOOR not in c.heaters
    assert c.consumers()[FLOOR][0] == "sensor.bad_gulv_effekt"
    info = _entry_info(hass, entry)
    floor = info["floors"][0]
    assert floor["entity_id"] == FLOOR
    assert floor["action"] == "heating"
    assert floor["temperature"] == 22.0
    assert not floor["vacation"]
    assert info["floor_alt"]["peak_enabled"]
    # Timesgrensen i bruk: gulvet får timen og grensen til effekttopp
    assert c._floor_peak(dt_util.utcnow()) is None  # ingen timesgrense ennå
    c.load.hour_limit_used = 5.0
    c.hour.update(dt_util.utcnow(), 6000.0)
    peak = c._floor_peak(dt_util.utcnow())
    assert peak is not None and peak.limit == 5.0
    await c._floor_step(dt_util.utcnow(), True, set())  # kjører uten feil
