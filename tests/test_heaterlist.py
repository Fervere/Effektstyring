"""Tester for ovnene i én liste etter avvik."""

from datetime import timedelta

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.effektstyring.const import DEFAULTS, DOMAIN

from .conftest import set_heater, set_power

H = ["climate.stue", "climate.kjokken", "climate.gang", "climate.bad"]


async def setup_list(hass, calls, **options):
    """Fire ovner à 1000 W i én liste, grense 2000 W."""
    temps = {
        "climate.stue": 19.0,
        "climate.kjokken": 20.5,
        "climate.gang": 18.0,
        "climate.bad": 21.5,
    }
    for entity_id, current in temps.items():
        set_heater(hass, entity_id, "off", current=current, target=21.0)
        set_power(hass, f"sensor.{entity_id.split('.')[1]}_w", 0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        data={
            "group_a": H,
            "group_b": [],
            "heater_power": {h: f"sensor.{h.split('.')[1]}_w" for h in H},
        },
        options={**DEFAULTS, "pause": 0, "list_budget_w": 2000, **options},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    heaters = entry.runtime_data.heaters
    for h in heaters.values():
        h.max_power = 1000
    return entry


def on(hass):
    return sorted(h for h in H if hass.states.get(h).state != "off")


async def step(hass, freezer, entry, seconds=61):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()  # minutt-tikket kjører listen


async def test_coldest_first_up_to_budget(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    assert c.list_mode and c.next_rotation is None
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang"]  # -3°, én om gangen
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang", "climate.stue"]  # -2°
    await step(hass, freezer, entry)
    # Grensen 2000 W er nådd: kjøkkenet (-0,5°) må vente
    assert on(hass) == ["climate.gang", "climate.stue"]
    # Gangen når settpunktet: av etter minste tid, kjøkkenet får plassen
    set_heater(hass, "climate.gang", "heat", current=21.3, target=21.0)
    await step(hass, freezer, entry, seconds=300)
    assert on(hass) == ["climate.stue"]
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.kjokken", "climate.stue"]
    # Badet er over settpunktet og slås aldri på
    assert "climate.bad" not in on(hass)


async def test_over_budget_turns_off_warmest(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    # Noen har slått på alle
    for h in H:
        hass.states.async_set(h, "heat", hass.states.get(h).attributes)
    await step(hass, freezer, entry)
    # De to varmeste av, de to kaldeste står
    assert on(hass) == ["climate.gang", "climate.stue"]


async def test_swap_on_deviation(hass, calls, freezer):
    entry = await setup_list(hass, calls, list_swap="deviation", list_swap_diff=1.0)
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang", "climate.stue"]
    # Kjøkkenet blir mye kaldere enn stua
    set_heater(hass, "climate.kjokken", "off", current=17.0, target=21.0)
    set_heater(hass, "climate.stue", "heat", current=20.6, target=21.0)
    await step(hass, freezer, entry, seconds=300)
    assert on(hass) == ["climate.gang"]  # stua ut
    await step(hass, freezer, entry, seconds=61)
    assert on(hass) == ["climate.gang", "climate.kjokken"]


async def test_setpoint_mode_does_not_swap(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    set_heater(hass, "climate.kjokken", "off", current=17.0, target=21.0)
    set_heater(hass, "climate.stue", "heat", current=20.6, target=21.0)
    await step(hass, freezer, entry, seconds=300)
    assert on(hass) == ["climate.gang", "climate.stue"]


async def test_mode_option_switches_between_groups_and_list(
    hass, entry, calls, freezer
):
    c = entry.runtime_data
    assert not c.list_mode and c.next_rotation is not None
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "heater_mode": "list"}
    )
    await hass.async_block_till_done()
    assert c.list_mode and c.next_rotation is None
    # «Bytt nå» bytter ingen grupper i listemodus
    assert await c.async_switch_to("b") is False
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "heater_mode": "groups"}
    )
    await hass.async_block_till_done()
    assert not c.list_mode and c.next_rotation is not None
