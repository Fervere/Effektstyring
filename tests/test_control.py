"""Styring per ovn: senk settpunkt og ekstern temperatursensor."""

from datetime import timedelta

from homeassistant.core import ServiceCall
import pytest

from .conftest import set_heater
from .test_heaterlist import setup_list, step


@pytest.fixture
async def temps(hass):
    """Falsk set_temperature som oppdaterer tilstanden."""
    log = []

    async def handle(call: ServiceCall) -> None:
        entity_id = call.data["entity_id"]
        log.append((entity_id, call.data["temperature"]))
        old = hass.states.get(entity_id)
        hass.states.async_set(
            entity_id,
            old.state,
            {**old.attributes, "temperature": call.data["temperature"]},
        )

    hass.services.async_register("climate", "set_temperature", handle)
    return log


async def set_control(hass, entry, entity_id, **item):
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "heater_control": {entity_id: item}},
    )
    await hass.async_block_till_done()


async def test_setpoint_control_lowers_instead_of_off(hass, calls, temps, freezer):
    entry = await setup_list(hass, calls, list_budget_w=5000)
    c = entry.runtime_data
    set_heater(hass, "climate.stue", "off", current=22.0, target=21.0)
    await step(hass, freezer, entry)
    await set_control(hass, entry, "climate.stue", mode="setpoint", lower=2)
    await step(hass, freezer, entry)
    stue = c.heaters["climate.stue"]
    assert stue.control == "setpoint"
    # Av i listen = termostaten på, settpunktet senket
    assert not c.heater_list.is_on("climate.stue")
    assert hass.states.get("climate.stue").state == "heat"
    assert hass.states.get("climate.stue").attributes["temperature"] == 19.0
    assert stue.lowered
    # Blir kaldt: listen «slår på» = vanlig settpunkt tilbake
    set_heater(hass, "climate.stue", "heat", current=17.0, target=19.0)
    for _ in range(6):
        await step(hass, freezer, entry)
    assert c.heater_list.is_on("climate.stue")
    assert hass.states.get("climate.stue").attributes["temperature"] == 21.0
    assert stue.normal == 21.0
    assert stue.setpoint == 21.0  # avviket regnes mot det vanlige
    # Brannfare: helt av også med senk-styring
    set_heater(hass, "climate.stue", "heat", current=45.0, target=19.0)
    for _ in range(3):
        await step(hass, freezer, entry)
    assert hass.states.get("climate.stue").state == "off"
    # Tilbake til av og på: vanlig settpunkt tilbake
    set_heater(hass, "climate.stue", "off", current=20.0, target=21.0)
    await set_control(hass, entry, "climate.stue", mode="switch")
    await hass.async_block_till_done()
    assert hass.states.get("climate.stue").attributes["temperature"] == 21.0


async def test_external_sensor_boosts_setpoint(hass, calls, temps, freezer):
    hass.states.async_set(
        "sensor.stue_temp",
        "18.0",
        {"unit_of_measurement": "°C", "device_class": "temperature"},
    )
    entry = await setup_list(hass, calls, list_budget_w=4000)
    c = entry.runtime_data
    await set_control(hass, entry, "climate.stue", sensor="sensor.stue_temp", boost=2)
    for _ in range(6):
        await step(hass, freezer, entry)
    stue = c.heaters["climate.stue"]
    assert stue.temperature == 18.0  # fra sensoren, ikke termostaten
    assert hass.states.get("climate.stue").state == "heat"
    assert hass.states.get("climate.stue").attributes["temperature"] == 23.0  # løftet
    assert stue.setpoint == 21.0
    # Sensoren når settpunktet: av, og settpunktet tilbake til vanlig
    hass.states.async_set(
        "sensor.stue_temp",
        "21.5",
        {"unit_of_measurement": "°C", "device_class": "temperature"},
    )
    for _ in range(7):
        await step(hass, freezer, entry)
    assert hass.states.get("climate.stue").state == "off"
    assert hass.states.get("climate.stue").attributes["temperature"] == 21.0


async def test_set_normal_from_panel(hass, calls, temps, freezer, hass_ws_client):
    entry = await setup_list(hass, calls, list_budget_w=5000)
    c = entry.runtime_data
    set_heater(hass, "climate.stue", "off", current=22.0, target=21.0)
    await step(hass, freezer, entry)
    client = await hass_ws_client(hass)
    base = {"type": "effektstyring/heater_control", "entry_id": entry.entry_id}
    # Av og på: settes rett på termostaten
    await client.send_json_auto_id(
        {**base, "entity_id": "climate.kjokken", "normal": 22.5}
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 22.5
    # Senket: det nye vanlige minus senk
    await set_control(hass, entry, "climate.stue", mode="setpoint", lower=2)
    await step(hass, freezer, entry)
    assert c.heaters["climate.stue"].lowered
    await client.send_json_auto_id(
        {**base, "entity_id": "climate.stue", "normal": 23.0}
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert c.heaters["climate.stue"].normal == 23.0
    assert hass.states.get("climate.stue").attributes["temperature"] == 21.0


async def test_temperature_and_settings_in_one_message(
    hass, calls, temps, freezer, hass_ws_client
):
    """Bare temperaturer lagrer ingen innstillinger; kommer det flere felt, lagres de."""
    entry = await setup_list(hass, calls, list_budget_w=5000)
    client = await hass_ws_client(hass)
    base = {
        "type": "effektstyring/heater_control",
        "entry_id": entry.entry_id,
        "entity_id": "climate.kjokken",
    }
    options = entry.options
    await client.send_json_auto_id({**base, "day": 22.0, "normal": 22.0})
    assert (await client.receive_json())["success"]
    assert entry.options is options
    await client.send_json_auto_id({**base, "normal": 22.5, "door": "log"})
    assert (await client.receive_json())["success"]
    assert entry.options["heater_control"]["climate.kjokken"]["door"] == "log"
    await hass.async_block_till_done()


async def test_setpoint_kept_when_thermostat_ignores_it_while_off(
    hass, calls, freezer, hass_ws_client
):
    """Termostater som ikke tar imot temperatur mens de er av."""
    log = []

    async def handle(call: ServiceCall) -> None:
        entity_id = call.data["entity_id"]
        log.append((entity_id, call.data["temperature"]))
        old = hass.states.get(entity_id)
        if old.state == "off":
            return  # ignoreres
        hass.states.async_set(
            entity_id,
            old.state,
            {**old.attributes, "temperature": call.data["temperature"]},
        )

    entry = await setup_list(hass, calls, list_budget_w=5000)
    hass.services.async_register("climate", "set_temperature", handle)
    c = entry.runtime_data
    set_heater(hass, "climate.kjokken", "off", current=15.0, target=15.0)
    await step(hass, freezer, entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "effektstyring/heater_control",
            "entry_id": entry.entry_id,
            "entity_id": "climate.kjokken",
            "normal": 18.0,
        }
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    kjokken = c.heaters["climate.kjokken"]
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 15.0
    # Termostaten melder fortsatt 15: 18 gjelder likevel
    set_heater(hass, "climate.kjokken", "off", current=15.1, target=15.0)
    c.refresh()
    assert kjokken.normal == 18.0
    assert kjokken.setpoint == 18.0
    assert kjokken.pending == 18.0
    # Listen slår den på (kald): 18 sendes, og termostaten tar imot
    for _ in range(3):
        await step(hass, freezer, entry)
    assert hass.states.get("climate.kjokken").state == "heat"
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 18.0
    assert kjokken.pending is None
    assert kjokken.normal == 18.0


async def test_pending_setpoint_gives_up_when_never_taken(
    hass, calls, freezer, hass_ws_client
):
    """Tar termostaten aldri imot, gjelder dens egen verdi etter noen forsøk."""

    async def handle(call: ServiceCall) -> None:
        return  # tar aldri imot

    entry = await setup_list(hass, calls, list_budget_w=5000)
    hass.services.async_register("climate", "set_temperature", handle)
    c = entry.runtime_data
    set_heater(hass, "climate.kjokken", "heat", current=15.0, target=15.0)
    await step(hass, freezer, entry)
    await c.async_set_normal("climate.kjokken", 18.0)
    kjokken = c.heaters["climate.kjokken"]
    for _ in range(10):
        set_heater(hass, "climate.kjokken", "heat", current=15.0, target=15.0)
        await step(hass, freezer, entry)
        freezer.tick(60)
    assert kjokken.pending is None
    assert kjokken.normal == 15.0


def test_night_window_pure():
    from datetime import time

    from custom_components.effektstyring.night_temp import in_window, wanted_phase

    assert in_window(time(23), time(22), time(6))
    assert in_window(time(5, 59), time(22), time(6))
    assert not in_window(time(6), time(22), time(6))
    assert in_window(time(13), time(12), time(14))
    assert not in_window(time(12), time(12), time(12))
    assert wanted_phase({}, time(23)) is None
    assert wanted_phase({"night": 18, "night_from": "22:00"}, time(23)) is None
    item = {"night": 18, "night_from": "22:00", "night_to": "06:00"}
    assert wanted_phase(item, time(23)) == "night"
    assert wanted_phase(item, time(12)) == "day"


async def test_night_temperature_per_heater(
    hass, calls, temps, freezer, hass_ws_client
):
    from homeassistant.util import dt as dt_util

    entry = await setup_list(hass, calls, list_budget_w=5000)
    c = entry.runtime_data
    set_heater(hass, "climate.kjokken", "heat", current=20.0, target=21.0)
    await step(hass, freezer, entry)
    local = dt_util.as_local(dt_util.utcnow())
    start = (local - timedelta(minutes=5)).strftime("%H:%M")
    end = (local + timedelta(hours=2)).strftime("%H:%M")
    client = await hass_ws_client(hass)
    base = {
        "type": "effektstyring/heater_control",
        "entry_id": entry.entry_id,
        "entity_id": "climate.kjokken",
    }
    # Ugyldig klokkeslett avvises
    await client.send_json_auto_id({**base, "night_from": "25:99x"})
    assert not (await client.receive_json())["success"]
    await client.send_json_auto_id(
        {**base, "night": 18, "night_from": start, "night_to": end}
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    await step(hass, freezer, entry)
    # Natten har startet: natt-temperatur, komfort huskes
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 18
    assert c.night_comfort["climate.kjokken"] == 21.0
    assert c.night_info("climate.kjokken")["night_now"]
    # Ny natt-temperatur midt på natten: gjelder med en gang
    item = {"night": 17, "night_from": start, "night_to": end}
    await set_control(hass, entry, "climate.kjokken", **item)
    await step(hass, freezer, entry)
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 17
    assert c.night_comfort["climate.kjokken"] == 21.0
    # Dagtemperaturen endret om natten: gjelder fra morgenen, ikke nå
    await c.async_set_day("climate.kjokken", 22)
    await hass.async_block_till_done()
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 17
    assert c.night_info("climate.kjokken")["day"] == 22
    # Temp endret i panelet om natten: gjelder til morgenen
    await c.async_set_normal("climate.kjokken", 19.5)
    await step(hass, freezer, entry)
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 19.5
    # Natten er over: komforttemperaturen tilbake
    freezer.tick(timedelta(hours=2))
    await step(hass, freezer, entry)
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 22
    assert "climate.kjokken" not in c.night_comfort
    assert c.night_info("climate.kjokken")["day"] == 22
    # Neste natt, og så fjernes natt-temperaturen midt på natten: komfort tilbake
    freezer.tick(timedelta(hours=22))
    await step(hass, freezer, entry)
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 17
    await set_control(hass, entry, "climate.kjokken")
    await step(hass, freezer, entry)
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 22


async def test_day_temperature_from_panel(hass, calls, temps, freezer, hass_ws_client):
    entry = await setup_list(hass, calls, list_budget_w=5000)
    set_heater(hass, "climate.kjokken", "heat", current=20.0, target=21.0)
    await step(hass, freezer, entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "effektstyring/heater_control",
            "entry_id": entry.entry_id,
            "entity_id": "climate.kjokken",
            "day": 22.5,
        }
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    # Ingen natt nå: dagtemperaturen gjelder med en gang
    assert hass.states.get("climate.kjokken").attributes["temperature"] == 22.5
    assert entry.runtime_data.night_info("climate.kjokken")["day"] == 22.5
