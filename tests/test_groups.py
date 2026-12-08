"""Automatikk per gruppe: ovner, gulvvarme, bereder, billader, laststyring."""

from datetime import timedelta

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .test_extras import full_entry, tick  # noqa: F401
from .test_load import amps, load_entry, state, wait  # noqa: F401

P = "effektstyring"


async def turn(hass, entity_id, on):
    await hass.services.async_call(
        "switch",
        "turn_on" if on else "turn_off",
        {"entity_id": entity_id},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_group_switches_and_master(hass, load_entry):  # noqa: F811
    c = load_entry.runtime_data
    # Bare gruppene som finnes i oppsettet (ingen bereder eller gulvvarme her)
    assert c.present_groups == ["heaters", "charger", "shed"]
    for name in ("ovner", "billader", "laststyring"):
        assert state(hass, f"switch.{P}_automatikk_{name}") == "on"
    assert hass.states.get(f"switch.{P}_automatikk_bereder") is None
    assert state(hass, f"sensor.{P}_status") == "running"
    # Alt av, så bare ovnene på igjen
    await turn(hass, f"switch.{P}_automatikk", False)
    assert state(hass, f"switch.{P}_automatikk_laststyring") == "off"
    assert state(hass, f"sensor.{P}_status") == "disabled"
    await turn(hass, f"switch.{P}_automatikk_ovner", True)
    assert state(hass, f"switch.{P}_automatikk") == "on"
    assert state(hass, f"sensor.{P}_status") == "partial"
    assert c.auto("heaters") and not c.auto("charger") and not c.auto("shed")


async def test_shed_off_restores_and_stops_shedding(hass, load_entry, freezer):  # noqa: F811
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 20, 11000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    await turn(hass, f"switch.{P}_automatikk_laststyring", False)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    # Fortsatt over grensen: ingenting kobles ut
    await wait(hass, freezer, 60, 11000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    # På igjen: styrer som før
    await turn(hass, f"switch.{P}_automatikk_laststyring", True)
    await wait(hass, freezer, 20, 11000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"


async def test_charger_off_gets_full_current(hass, load_entry, easee, freezer):  # noqa: F811
    assert amps(easee) == 31
    await turn(hass, f"switch.{P}_automatikk_billader", False)
    await wait(hass, freezer, 10, 3000, 31)
    assert amps(easee) == 32
    assert state(hass, f"sensor.{P}_ladestatus") == "manual"
    sent = len(easee)
    # Mer i huset: integrasjonen rører ikke laderen
    await wait(hass, freezer, 60, 4500, 32)
    assert len(easee) == sent
    await turn(hass, f"switch.{P}_automatikk_billader", True)
    await wait(hass, freezer, 10, 4500, 32)
    assert amps(easee) < 32


async def test_water_off_stays_on_with_thermostat(hass, full_entry, freezer):  # noqa: F811
    hass.states.async_set("input_boolean.bereder", "off")
    await hass.async_block_till_done()
    await turn(hass, f"switch.{P}_automatikk_bereder", False)
    assert state(hass, "input_boolean.bereder") == "on"
    for _ in range(12):
        await tick(hass, freezer, 30)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "manual"
    # Uten måling slår ikke integrasjonen den av heller
    for entity_id in ("sensor.hus", "sensor.l1"):
        hass.states.async_set(entity_id, "unavailable")
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "input_boolean.bereder") == "on"


async def test_old_switch_only_meant_heaters(hass, load_entry):  # noqa: F811
    c = load_entry.runtime_data
    c._restore({"enabled": False})
    assert c.groups == {
        "heaters": False,
        "floors": True,
        "water": True,
        "charger": True,
        "shed": True,
    }
    c._restore({"groups": {"water": False}})
    assert c.auto("heaters") and not c.auto("water")


# ------------------------------------------------------------------ bereder: aldri kald


async def test_water_back_on_when_meter_gone_long(hass, full_entry, freezer):  # noqa: F811
    assert state(hass, "input_boolean.bereder") == "on"
    for entity_id in ("sensor.hus", "sensor.l1"):
        hass.states.async_set(entity_id, "unavailable")
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "input_boolean.bereder") == "off"
    # En halv time uten måler: på igjen, så termostaten holder vannet varmt
    for _ in range(7):
        freezer.tick(timedelta(minutes=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert state(hass, "input_boolean.bereder") == "on"


async def test_water_on_when_integration_unloaded(hass, full_entry):  # noqa: F811
    hass.states.async_set("input_boolean.bereder", "off")
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(full_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, "input_boolean.bereder") == "on"


async def test_water_checked_when_long_since_hot(hass, full_entry, freezer):  # noqa: F811
    from homeassistant.util import dt as dt_util

    entry = full_entry
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "water_mode": "smart"}
    )
    # Torsdag kl. 18: av-periode på arbeidsdager, ingen blokk
    freezer.move_to("2026-12-03 18:00:05+01:00")
    hass.states.async_set("input_boolean.bereder", "off")
    water = entry.runtime_data.load.water
    water.plan = {}
    water.next_check = dt_util.utcnow() + timedelta(hours=5)
    water.last_ok = dt_util.utcnow() - timedelta(hours=11)
    water.quiet_after = 12.0  # sjekk i av-tid har lært seg bort: bare vakten
    water._last_switch = None
    await tick(hass, freezer, 10)
    await tick(hass, freezer, 10)
    assert state(hass, "input_boolean.bereder") == "off"
    # 12 timer uten varme: sjekkes selv om det er av-periode
    water.last_ok = dt_util.utcnow() - timedelta(hours=13)
    await tick(hass, freezer, 10)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "checking"


async def test_water_quiet_check_learns(hass, full_entry, freezer):  # noqa: F811
    from homeassistant.util import dt as dt_util

    entry = full_entry
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "water_mode": "smart"}
    )
    await hass.async_block_till_done()
    # Torsdag kl. 18: av-periode på arbeidsdager, vanlig sjekk ikke tillatt
    freezer.move_to("2026-12-03 18:00:05+01:00")
    hass.states.async_set("input_boolean.bereder", "off")
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    water = entry.runtime_data.load.water
    water.plan = {}
    water._plan_at = dt_util.utcnow()
    water.next_check = dt_util.utcnow() - timedelta(minutes=1)
    water.last_ok = dt_util.utcnow() - timedelta(hours=4)
    water._last_switch = None
    await tick(hass, freezer, 10)
    await tick(hass, freezer, 10)
    assert state(hass, "input_boolean.bereder") == "off"
    # 5 timer uten varme: sjekkes i av-perioden
    water.last_ok = dt_util.utcnow() - timedelta(hours=5, minutes=1)
    await tick(hass, freezer, 10)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "checking"
    # Trekker strøm i 20 min: trengte varme, sjekker tidligere neste gang
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    for _ in range(20):
        await tick(hass, freezer, 60)
    hass.states.async_set("sensor.bereder_w", "5", {"unit_of_measurement": "W"})
    for _ in range(5):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"
    assert water.checks[-1]["needed"] is True and water.checks[-1]["quiet"] is True
    assert water.quiet_after == 3.5
    assert water.check_interval == 3.0  # vanlige sjekker uendret
    # Neste gang var den full: venter lenger
    freezer.tick(timedelta(minutes=10))
    water.last_ok = dt_util.utcnow() - timedelta(hours=4)
    water._last_switch = None
    await tick(hass, freezer, 10)
    assert state(hass, "input_boolean.bereder") == "on"
    for _ in range(6):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"
    assert water.checks[-1]["needed"] is False
    assert water.quiet_after == 4.9
    # Lagres og gjenopprettes
    data = water.as_dict()
    water.quiet_after = 5.0
    water.restore(data)
    assert water.quiet_after == 4.9


async def test_water_does_not_learn_when_already_hot(hass, full_entry):  # noqa: F811
    from homeassistant.util import dt as dt_util

    entry = full_entry
    water = entry.runtime_data.load.water
    session = {"block": "night", "heat": 0.0, "blocked": 0.0, "done": False}
    # Første gang læres den likevel, så startverdien ikke blir stående
    water.needs["night"] = []
    water.session = dict(session)
    water._finish(dt_util.utcnow(), full=True)
    assert water.needs["night"] == [0.0]
    # Etterpå: var den allerede varm, læres ingenting
    water.needs["night"] = [3600.0, 4000.0]
    for heat in (0.0, 30.0):
        water.session = {**session, "heat": heat}
        water._finish(water.last_full, full=True)
    assert water.needs["night"] == [3600.0, 4000.0]
    assert water.last_full is not None
    water.session = {**session, "heat": 1200.0}
    water._finish(water.last_full, full=True)
    assert water.needs["night"] == [3600.0, 4000.0, 1200.0]
    # Eldre lagrede 0-målinger fjernes ved oppstart
    data = water.as_dict()
    data["needs"] = {"night": [0, 1020, 0, 9000, 6060, 0, 0], "day": [0, 0]}
    water.restore(data)
    assert water.needs["night"] == [1020, 9000, 6060]
    assert water.needs["day"] == [0, 0]
