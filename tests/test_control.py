"""Styring per ovn: senk settpunkt og ekstern temperatursensor."""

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
