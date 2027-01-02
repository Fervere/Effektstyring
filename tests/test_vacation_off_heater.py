"""Ferie med ovner som ikke tar imot settpunkt mens de er av (rettet i 3.72.2)."""

from datetime import timedelta

from homeassistant.core import ServiceCall
from homeassistant.util import dt as dt_util
import pytest

from .conftest import set_heater
from .test_heaterlist import setup_list, step
from .test_vacation import run

START = "2026-12-04 08:00:00+01:00"


@pytest.fixture
async def deaf_when_off(hass):
    """Som Zigbee-termostatene: set_temperature har ingen virkning når de er av."""
    log = []

    async def temp(call: ServiceCall) -> None:
        entity_id = call.data["entity_id"]
        value = call.data["temperature"]
        log.append((entity_id, value))
        old = hass.states.get(entity_id)
        if old.state != "off":
            hass.states.async_set(
                entity_id, old.state, {**old.attributes, "temperature": value}
            )

    hass.services.async_register("climate", "set_temperature", temp)
    return log


def target(hass, entity_id):
    return hass.states.get(entity_id).attributes["temperature"]


async def test_off_heater_follows_away_temperature(hass, calls, deaf_when_off, freezer):
    """Listen lar rommet kjøle ned, og senker termostaten når den slås på."""
    freezer.move_to(START)
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    set_heater(hass, "climate.bad", "off", current=20.0, target=21.0)
    c.vacation.start_now()
    await run(hass, freezer, entry, 5)
    # Termostaten melder fortsatt 21, men 20° er varmt nok når det skal være 16
    assert target(hass, "climate.bad") == 21.0
    assert hass.states.get("climate.bad").state == "off"
    assert c.heaters["climate.bad"].setpoint == 16.0
    assert c.heaters["climate.bad"].normal == 21.0
    # Rommet er kaldt: ovnen slås på og får bortetemperaturen
    set_heater(hass, "climate.bad", "off", current=14.0, target=21.0)
    await run(hass, freezer, entry, 5)
    assert hass.states.get("climate.bad").state != "off"
    assert target(hass, "climate.bad") == 16.0
    assert c.vacation.applied["climate.bad"]["accepted"]


async def test_off_heater_gets_normal_temperature_back(
    hass, calls, deaf_when_off, freezer
):
    """Av ved hjemkomst: den vanlige temperaturen gjelder, og sendes når den slås på."""
    freezer.move_to(START)
    # Plass til alle: ellers tar de andre plassen mens badet står av i minst 10 min
    entry = await setup_list(hass, calls, list_budget_w=4000)
    c = entry.runtime_data
    set_heater(hass, "climate.bad", "heat", current=22.0, target=21.0)
    c.vacation.start_now()
    await run(hass, freezer, entry, 5)
    assert target(hass, "climate.bad") == 16.0
    assert hass.states.get("climate.bad").state == "off"
    c.vacation.stop_now()
    await step(hass, freezer, entry)
    assert "climate.bad" not in c.vacation.applied
    assert c.heaters["climate.bad"].setpoint == 21.0
    set_heater(hass, "climate.bad", "off", current=16.0, target=16.0)
    await run(hass, freezer, entry, 10)
    assert hass.states.get("climate.bad").state != "off"
    assert target(hass, "climate.bad") == 21.0


@pytest.mark.parametrize("away", [19, 23, 16])
async def test_away_temperature_is_not_mistaken_for_normal(
    hass, calls, deaf_when_off, freezer, away
):
    """Senket like mye som «Senk» (2°): termostaten har likevel ikke tatt imot 21."""
    freezer.move_to(START)
    entry = await setup_list(hass, calls, list_budget_w=0)
    c = entry.runtime_data
    bad = c.heaters["climate.bad"]
    set_heater(hass, "climate.bad", "off", current=16.0, target=away)
    await hass.async_block_till_done()
    c.expect_setpoint(bad, 21.0)
    await run(hass, freezer, entry, 3)
    assert target(hass, "climate.bad") == away  # av: tok ikke imot
    assert bad.normal == bad.setpoint == 21.0
    assert bad.pending == 21.0


async def test_lowered_again_remembers_normal_temperature(
    hass, calls, deaf_when_off, freezer
):
    """Varmet opp og senket igjen mens ovnen er av: 16 blir ikke det vanlige."""
    freezer.move_to(START)
    entry = await setup_list(hass, calls)
    vac = entry.runtime_data.vacation
    set_heater(hass, "climate.bad", "heat", current=22.0, target=21.0)
    vac.start_now()
    await run(hass, freezer, entry, 3)
    assert target(hass, "climate.bad") == 16.0
    now = dt_util.utcnow()
    await vac._restore("climate.bad", now, "varmer opp til hjemkomst")
    assert target(hass, "climate.bad") == 16.0  # av: tok ikke imot
    vac._raised.clear()  # snudde: senkes på nytt
    await run(hass, freezer, entry, 2)
    assert vac.applied["climate.bad"]["setpoint"] == 21.0


async def test_never_raises_a_cool_room(hass, calls, deaf_when_off, freezer):
    freezer.move_to(START)
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    set_heater(hass, "climate.bad", "heat", current=13.8, target=14.0)
    c.vacation.start_now()
    await run(hass, freezer, entry, 5)
    assert target(hass, "climate.bad") == 14.0
    assert ("climate.bad", 16.0) not in deaf_when_off


async def test_manual_change_on_vacation_is_kept(hass, calls, deaf_when_off, freezer):
    """Har termostaten tatt imot, gjelder det noen stiller den på etterpå."""
    freezer.move_to(START)
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    set_heater(hass, "climate.bad", "heat", current=15.0, target=21.0)
    c.vacation.start_now()
    await run(hass, freezer, entry, 3)
    assert target(hass, "climate.bad") == 16.0
    set_heater(hass, "climate.bad", "heat", current=15.0, target=18.0)
    await run(hass, freezer, entry, 5)
    assert target(hass, "climate.bad") == 18.0
    assert c.heaters["climate.bad"].setpoint == 18.0
    assert c.vacation.applied["climate.bad"]["setpoint"] == 21.0


async def test_applied_from_older_version(hass, calls, deaf_when_off, freezer):
    """Lagret uten mål av 3.72.1: får det ved første minutt."""
    freezer.move_to(START)
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    c.vacation.start_now()
    await run(hass, freezer, entry, 2)
    for key in ("target", "accepted", "tries"):
        c.vacation.applied["climate.bad"].pop(key, None)
    freezer.tick(timedelta(minutes=1))
    await run(hass, freezer, entry, 2)
    assert c.vacation.applied["climate.bad"]["target"] == 16.0
    assert c.heaters["climate.bad"].setpoint == 16.0


async def test_gives_up_after_three_tries(hass, calls, freezer):
    freezer.move_to(START)
    log = []

    async def temp(call: ServiceCall) -> None:
        log.append((call.data["entity_id"], call.data["temperature"]))

    hass.services.async_register("climate", "set_temperature", temp)
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    set_heater(hass, "climate.bad", "heat", current=14.0, target=21.0)
    c.vacation.start_now()
    await run(hass, freezer, entry, 10)
    assert log.count(("climate.bad", 16.0)) == 4  # første gang og tre forsøk
    assert c.heaters["climate.bad"].setpoint == 21.0
