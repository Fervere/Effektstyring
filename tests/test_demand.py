"""Tester for behovsstyring av ovnene."""

from datetime import timedelta

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.effektstyring.const import DEFAULTS, DOMAIN

from .conftest import A, B, set_heater

P = "effektstyring"
POWER = {"climate.stue": "sensor.stue_w", "climate.kjokken": "sensor.kjokken_w"}


def watt(hass, heater: str, value: float) -> None:
    sensor = POWER.get(heater, "sensor.gang_effekt")
    hass.states.async_set(sensor, str(value), {"unit_of_measurement": "W"})


async def tick(hass, freezer, seconds: float = 61) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


@pytest.fixture
async def demand_entry(hass, calls, freezer):
    """Gruppe A: stue + kjøkken, B: gang. Gangens sensor finnes via enheten."""
    freezer.move_to("2026-12-02 12:02:00+00:00")
    device_owner = MockConfigEntry(domain="test")
    device_owner.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=device_owner.entry_id, identifiers={("test", "gang")}
    )
    registry = er.async_get(hass)
    old = hass.states.get("climate.gang")
    hass.states.async_remove("climate.gang")
    registry.async_get_or_create(
        "climate", "test", "gang", suggested_object_id="gang", device_id=device.id
    )
    hass.states.async_set("climate.gang", old.state, old.attributes)
    registry.async_get_or_create(
        "sensor",
        "test",
        "gang_w",
        suggested_object_id="gang_effekt",
        device_id=device.id,
        original_device_class="power",
    )
    # Merkeeffekt læres: hver ovn har trukket 1000 W en gang
    for heater in (*A, *B):
        watt(hass, heater, 1000)
    config = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        data={"group_a": A, "group_b": B, "heater_power": POWER},
        options={**DEFAULTS, "pause": 0, "interval": "60"},
    )
    config.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    watt(hass, "climate.gang", 0)
    await hass.async_block_till_done()
    return config


def state(hass, entity_id):
    found = hass.states.get(entity_id)
    assert found is not None, f"mangler {entity_id}"
    return found.state


async def test_power_sensor_found_on_device_and_budget(hass, demand_entry):
    c = demand_entry.runtime_data
    assert c.heaters["climate.gang"].power_source == "sensor.gang_effekt"
    assert c.demand.budget == 2000  # største gruppe: 2 x 1000 W
    assert float(state(hass, f"sensor.{P}_ovnsbudsjett")) == 2000
    assert state(hass, f"switch.{P}_behovsstyring") == "on"


async def test_adds_coldest_resting_heater_when_room(
    hass, demand_entry, calls, freezer
):
    set_heater(hass, "climate.stue", current=20, target=21)  # varmer
    set_heater(hass, "climate.kjokken", current=21, target=21)  # termostaten av
    watt(hass, "climate.stue", 1000)
    watt(hass, "climate.kjokken", 0)
    set_heater(hass, "climate.gang", "off", current=19, target=21)
    calls.clear()
    await tick(hass, freezer)
    assert calls == [("turn_on", "climate.gang")]
    assert state(hass, f"sensor.{P}_ekstra_ovner") == "1"
    # Kontrollen etter et minutt regner ekstra ovner som riktige
    await tick(hass, freezer)
    assert not demand_entry.runtime_data.command_failures


async def test_no_room_no_extra(hass, demand_entry, calls, freezer):
    set_heater(hass, "climate.stue", current=20, target=21)
    set_heater(hass, "climate.kjokken", current=20, target=21)
    watt(hass, "climate.stue", 1000)
    watt(hass, "climate.kjokken", 800)
    set_heater(hass, "climate.gang", "off", current=18, target=21)
    calls.clear()
    await tick(hass, freezer)
    assert not calls


async def test_extra_removed_over_budget_and_when_warm(
    hass, demand_entry, calls, freezer
):
    set_heater(hass, "climate.stue", current=20, target=21)
    set_heater(hass, "climate.kjokken", current=21, target=21)
    watt(hass, "climate.stue", 1000)
    watt(hass, "climate.kjokken", 0)
    set_heater(hass, "climate.gang", "off", current=19, target=21)
    await tick(hass, freezer)
    assert demand_entry.runtime_data.extras == {"climate.gang"}
    # Kjøkkenet slår seg på igjen: 3000 W > 2000 W budsjett
    watt(hass, "climate.gang", 1000)
    watt(hass, "climate.kjokken", 1000)
    calls.clear()
    await tick(hass, freezer)
    assert calls == [("turn_off", "climate.gang")]
    assert not demand_entry.runtime_data.extras


async def test_warm_extra_is_removed(hass, demand_entry, calls, freezer):
    set_heater(hass, "climate.stue", current=20, target=21)
    set_heater(hass, "climate.kjokken", current=21, target=21)
    watt(hass, "climate.stue", 1000)
    watt(hass, "climate.kjokken", 0)
    set_heater(hass, "climate.gang", "off", current=19, target=21)
    await tick(hass, freezer)
    set_heater(hass, "climate.gang", "heat", current=21.6, target=21)
    calls.clear()
    await tick(hass, freezer)
    assert calls == [("turn_off", "climate.gang")]


async def test_switches_group_when_active_is_warm(hass, demand_entry, calls, freezer):
    set_heater(hass, "climate.stue", current=21.2, target=21)
    set_heater(hass, "climate.kjokken", current=21, target=21)
    watt(hass, "climate.stue", 0)
    watt(hass, "climate.kjokken", 0)
    set_heater(hass, "climate.gang", "off", current=19, target=21)
    calls.clear()
    await tick(hass, freezer)
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "b"
    assert ("turn_on", "climate.gang") in calls
    # Ikke tilbake med en gang selv om A blir kald (minst 5 min)
    set_heater(hass, "climate.stue", "off", current=19, target=21)
    set_heater(hass, "climate.gang", current=21.5, target=21)
    watt(hass, "climate.gang", 0)
    await tick(hass, freezer)
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "b"


async def test_nothing_happens_when_all_warm(hass, demand_entry, calls, freezer):
    for heater in (*A, *B):
        set_heater(hass, heater, current=21.5, target=21)
        watt(hass, heater, 0)
    calls.clear()
    await tick(hass, freezer)
    assert not calls


async def test_turning_off_demand_removes_extras(hass, demand_entry, calls, freezer):
    set_heater(hass, "climate.stue", current=20, target=21)
    set_heater(hass, "climate.kjokken", current=21, target=21)
    watt(hass, "climate.stue", 1000)
    watt(hass, "climate.kjokken", 0)
    set_heater(hass, "climate.gang", "off", current=19, target=21)
    await tick(hass, freezer)
    calls.clear()
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": f"switch.{P}_behovsstyring"}, blocking=True
    )
    await hass.async_block_till_done()
    assert calls == [("turn_off", "climate.gang")]
    calls.clear()
    await tick(hass, freezer, 180)
    assert not calls


async def test_learned_power_survives_reload(hass, demand_entry):
    assert await hass.config_entries.async_reload(demand_entry.entry_id)
    await hass.async_block_till_done()
    for heater in (*A, *B):
        watt(hass, heater, 0)
    await hass.async_block_till_done()
    assert demand_entry.runtime_data.demand.budget == 2000


async def test_without_power_sensors_no_demand(hass, entry):
    assert not entry.runtime_data.demand.possible
    assert hass.states.get(f"switch.{P}_behovsstyring") is None
