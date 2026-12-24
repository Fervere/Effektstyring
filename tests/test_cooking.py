"""Lager mat: bil, bereder og ovner på pause i den valgte tiden."""

from datetime import timedelta

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import set_heater
from .test_extras import full_entry, tick  # noqa: F401 - fikstur
from .test_groups import turn
from .test_load import amps, load_entry, state, wait  # noqa: F401 - fikstur

P = "effektstyring"
SWITCH = f"switch.{P}_lager_mat"
MINUTES = f"number.{P}_lager_mat_tid"


async def set_minutes(hass, value):
    await hass.services.async_call(
        "number", "set_value", {"entity_id": MINUTES, "value": value}, blocking=True
    )
    await hass.async_block_till_done()


async def run(hass, freezer, minutes, base=3000, car=0):
    """La tiden gå med målinger hvert 30. sekund."""
    for _ in range(int(minutes * 2)):
        await tick(hass, freezer, 30, base, car)


def until(hass):
    return hass.states.get(SWITCH).attributes["until"]


async def test_pauses_car_water_and_heaters(hass, full_entry, easee, freezer):  # noqa: F811
    assert state(hass, SWITCH) == "off"
    assert state(hass, MINUTES) == "60.0"
    assert amps(easee) > 0
    # Berederen varmer nå: den skal av med en gang, ikke vente på termostaten
    assert state(hass, "input_boolean.bereder") == "on"
    hass.states.async_set("sensor.bereder_w", "1950", {"unit_of_measurement": "W"})
    await turn(hass, SWITCH, True)
    await tick(hass, freezer, 10)
    assert state(hass, SWITCH) == "on"
    assert set(hass.states.get(SWITCH).attributes["groups"]) == {
        "charger",
        "water",
        "heaters",
    }
    assert amps(easee) == 0
    assert state(hass, f"sensor.{P}_ladestatus") == "cooking"
    assert state(hass, "input_boolean.bereder") == "off"
    assert state(hass, f"sensor.{P}_bereder_status") == "cooking"
    for entity_id in ("climate.stue", "climate.kjokken", "climate.gang"):
        assert state(hass, entity_id) == "off"
    # Litt kalde rom og et tomt hus: fortsatt pause
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    set_heater(hass, "climate.stue", "off", current=20.2)
    await run(hass, freezer, 30)
    assert state(hass, "climate.stue") == "off"
    assert state(hass, "input_boolean.bereder") == "off"
    assert amps(easee) == 0


async def test_everything_comes_back_by_itself(hass, full_entry, easee, freezer):  # noqa: F811
    await set_minutes(hass, 15)
    set_heater(hass, "climate.stue", "heat", current=20.2)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 14)
    assert state(hass, SWITCH) == "on"
    assert state(hass, "climate.stue") == "off"
    await run(hass, freezer, 8)
    assert state(hass, SWITCH) == "off"
    assert until(hass) is None
    assert amps(easee) > 0
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, "climate.stue") == "heat"


async def test_can_be_ended_early(hass, full_entry, easee, freezer):  # noqa: F811
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 6)
    assert amps(easee) == 0
    await turn(hass, SWITCH, False)
    assert state(hass, SWITCH) == "off"
    await run(hass, freezer, 7)
    assert amps(easee) > 0
    assert state(hass, "input_boolean.bereder") == "on"


async def test_time_can_be_changed_while_running(hass, full_entry, freezer):  # noqa: F811
    start = dt_util.utcnow()
    await turn(hass, SWITCH, True)
    assert until(hass) == start + timedelta(minutes=60)
    await run(hass, freezer, 20)
    await set_minutes(hass, 90)
    assert until(hass) == start + timedelta(minutes=90)
    await run(hass, freezer, 45)
    assert state(hass, SWITCH) == "on"
    # Kortere enn det som alt er gått: ferdig nå
    await set_minutes(hass, 30)
    assert state(hass, SWITCH) == "off"
    # Andre innstillinger rører ikke pausen
    await turn(hass, SWITCH, True)
    end = until(hass)
    await turn(hass, f"switch.{P}_komfortplan", False)
    assert until(hass) == end


async def test_cold_room_is_heated_and_stays_on(hass, full_entry, freezer):  # noqa: F811
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 6)
    set_heater(hass, "climate.stue", "off", current=18.8)  # 2,2° under
    await run(hass, freezer, 3)
    assert state(hass, "climate.stue") == "heat"
    # Litt varmere: ikke av og på mens pausen går
    set_heater(hass, "climate.stue", "heat", current=19.5)
    await run(hass, freezer, 10)
    assert state(hass, "climate.stue") == "heat"
    assert state(hass, "climate.kjokken") == "off"


async def test_sleeping_room_is_left_alone(hass, full_entry, freezer):  # noqa: F811
    hass.states.async_set("switch.baby_sover", "on")
    hass.config_entries.async_update_entry(
        full_entry,
        options={
            **full_entry.options,
            "sleep_heaters": ["climate.stue"],
            "sleep_entities": ["switch.baby_sover"],
        },
    )
    await hass.async_block_till_done()
    set_heater(hass, "climate.stue", "heat", current=20.5)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 5)
    assert state(hass, "climate.stue") == "heat"
    assert state(hass, "climate.kjokken") == "off"


async def test_always_on_heater_pauses_and_returns(hass, full_entry, freezer):  # noqa: F811
    c = full_entry.runtime_data
    await c.async_set_mode("climate.stue", "on")
    await set_minutes(hass, 15)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 2)
    assert state(hass, "climate.stue") == "off"
    # Valgt på nytt under pausen: venter til den er over
    await c.async_set_mode("climate.kjokken", "on")
    assert state(hass, "climate.kjokken") == "off"
    await c.async_all_on()
    assert state(hass, "climate.stue") == "off"
    await run(hass, freezer, 15)
    assert state(hass, "climate.stue") == "heat"
    assert state(hass, "climate.kjokken") == "heat"


async def test_survives_restart(hass, full_entry, easee, freezer):  # noqa: F811
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 5)
    end = until(hass)
    assert await hass.config_entries.async_reload(full_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, SWITCH) == "on"
    assert until(hass) == end
    await run(hass, freezer, 5)
    assert state(hass, "input_boolean.bereder") == "off"
    # Gikk ut mens Home Assistant var nede: ikke på igjen
    assert await hass.config_entries.async_unload(full_entry.entry_id)
    freezer.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    assert await hass.config_entries.async_setup(full_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, SWITCH) == "off"


async def test_group_without_automation_is_not_touched(
    hass, full_entry, easee, freezer
):  # noqa: F811
    await turn(hass, f"switch.{P}_automatikk_billader", False)
    await run(hass, freezer, 1, car=20)
    assert amps(easee) == 32
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 5, car=20)
    assert "charger" not in hass.states.get(SWITCH).attributes["groups"]
    assert amps(easee) == 32
    assert state(hass, "input_boolean.bereder") == "off"


async def test_load_shedding_does_not_turn_paused_heaters_on(
    hass,
    load_entry,  # noqa: F811
    calls,
    freezer,
):
    hass.states.async_set("sensor.lader_status", "disconnected")
    set_heater(hass, "climate.stue", "heat", current=20.0)
    await wait(hass, freezer, 20, 11000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    assert state(hass, "climate.stue") == "off"
    await turn(hass, SWITCH, True)
    calls.clear()
    # God plass igjen: laststyringen slipper trinnet, men pausen gjelder
    await wait(hass, freezer, 15 * 60, 1000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    assert state(hass, "climate.stue") == "off"
    # Ikke på et øyeblikk heller
    assert ("turn_on", "climate.stue") not in calls
    await turn(hass, SWITCH, False)
    await wait(hass, freezer, 180, 1000)
    assert state(hass, "climate.stue") == "heat"


async def test_not_during_fire(hass, full_entry):  # noqa: F811
    full_entry.runtime_data.fire = True
    with pytest.raises(HomeAssistantError):
        await turn(hass, SWITCH, True)
    full_entry.runtime_data.fire = False
