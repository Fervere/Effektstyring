"""Tester for rotasjon, sensorer og avvik."""

import asyncio
from datetime import timedelta

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)
import yaml

from custom_components.effektstyring.const import DOMAIN
from custom_components.effektstyring.controller import HourMeter

from .conftest import A, B, set_heater, set_power

P = "effektstyring"


def state(hass, entity_id):
    found = hass.states.get(entity_id)
    assert found is not None, f"mangler {entity_id}"
    return found.state


async def advance(hass, freezer, **kwargs):
    delta = timedelta(**kwargs)
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def to_next_hour(hass, freezer, minutes=0):
    """Spol kun fremover til neste hele time (pluss minutter)."""
    now = dt_util.utcnow()
    hour = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    freezer.tick(hour + timedelta(minutes=minutes) - now)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def press(hass, entity_id):
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()


async def test_entities_and_values(hass, entry):
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "a"
    assert state(hass, f"sensor.{P}_status") == "running"
    assert float(state(hass, f"sensor.{P}_gruppe_a_effekt")) == 1200
    assert float(state(hass, f"sensor.{P}_ovner_andel")) == 30.0
    assert float(state(hass, f"sensor.{P}_stue_temperatur")) == 21
    assert float(state(hass, f"sensor.{P}_stue_settpunkt")) == 21
    assert float(state(hass, f"sensor.{P}_stue_avvik")) == 0
    assert state(hass, f"binary_sensor.{P}_stue_avviksvarsel") == "off"
    assert state(hass, f"binary_sensor.{P}_problem") == "off"


async def test_rotate_both_directions(hass, entry, calls):
    await press(hass, f"button.{P}_bytt_na")
    assert calls == [("turn_off", A[0]), ("turn_off", A[1]), ("turn_on", B[0])]
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "b"
    assert state(hass, f"sensor.{P}_bytter_i_dag") == "1"
    calls.clear()
    await press(hass, f"button.{P}_bytt_na")
    assert calls[0] == ("turn_off", B[0])
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "a"


async def test_schedule_aligned_to_clock(hass, calls, freezer):
    await to_next_hour(hass, freezer, minutes=7)
    config = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        data={"group_a": A, "group_b": B},
        options={"pause": 0},
    )
    config.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    assert config.runtime_data.next_rotation.minute == 15
    for _ in range(7):
        await advance(hass, freezer, minutes=1)
    assert not calls
    await advance(hass, freezer, minutes=1, seconds=1)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "b"
    assert config.runtime_data.next_rotation.minute == 30


async def test_pause_between_off_and_on(hass, entry, calls, freezer):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "pause": 10}
    )
    await hass.async_block_till_done()
    task = hass.async_create_task(entry.runtime_data.async_switch_to("b"))
    for _ in range(5):
        await asyncio.sleep(0)
    assert [c[0] for c in calls] == ["turn_off", "turn_off"]
    assert state(hass, f"sensor.{P}_status") == "switching"
    assert await entry.runtime_data.async_switch_to("b") is False
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    assert await task is True
    assert calls[-1] == ("turn_on", B[0])


async def test_blocker(hass, entry, calls, freezer):
    hass.states.async_set("input_boolean.sperre", "on")
    await hass.async_block_till_done()
    assert state(hass, f"sensor.{P}_status") == "blocked"
    with pytest.raises(HomeAssistantError):
        await press(hass, f"button.{P}_bytt_na")
    with pytest.raises(HomeAssistantError):
        await press(hass, f"button.{P}_alle_pa")
    await advance(hass, freezer, minutes=31)
    assert not calls


async def test_blocker_release_restores_rotation(hass, entry, calls):
    hass.states.async_set("input_boolean.sperre", "on")
    await hass.async_block_till_done()
    # Sperreautomasjonen slår på alle ovner før sperren slippes
    for heater in (*A, *B):
        set_heater(hass, heater, "heat")
    await hass.async_block_till_done()
    assert not calls
    hass.states.async_set("input_boolean.sperre", "off")
    await hass.async_block_till_done()
    assert calls == [("turn_off", B[0]), ("turn_on", A[0]), ("turn_on", A[1])]
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "a"
    assert state(hass, f"sensor.{P}_bytter_i_dag") == "0"


@pytest.mark.parametrize("new", ["unavailable", "off"])
async def test_no_restore_when_unavailable_or_disabled(hass, entry, calls, new):
    if new == "off":
        await entry.runtime_data.async_set_enabled(False)
    hass.states.async_set("input_boolean.sperre", "on")
    await hass.async_block_till_done()
    hass.states.async_set("input_boolean.sperre", new)
    await hass.async_block_till_done()
    assert not calls


async def test_blocker_during_pause_prevents_turn_on(hass, entry, calls):
    controller = entry.runtime_data
    original = controller._command

    async def command(group, service):
        result = await original(group, service)
        hass.states.async_set("input_boolean.sperre", "on")
        return result

    controller._command = command
    assert await controller.async_switch_to("b") is False
    assert [c[0] for c in calls] == ["turn_off", "turn_off"]
    assert controller.active_group == "a"


async def test_failing_heater_does_not_stop_others(hass, entry, calls):
    hass.states.async_set(A[0], "unavailable")
    await press(hass, f"button.{P}_bytt_na")
    assert ("turn_on", B[0]) in calls
    assert state(hass, f"binary_sensor.{P}_problem") == "on"
    assert entry.runtime_data.command_failures == [A[0]]


async def test_verify_detects_ignored_command(hass, entry, freezer):
    # Ingen planlagte bytter i testen, uansett klokkeslett
    await entry.runtime_data.async_set_enabled(False)
    await press(hass, f"button.{P}_bytt_na")
    set_heater(hass, A[0], "heat")
    await advance(hass, freezer, seconds=61)
    assert entry.runtime_data.command_failures == [A[0]]


async def test_switch_disables_and_persists(hass, entry, calls, freezer):
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": f"switch.{P}_automatikk"}, blocking=True
    )
    await advance(hass, freezer, minutes=31)
    assert not calls
    assert state(hass, f"sensor.{P}_status") == "disabled"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, f"switch.{P}_automatikk") == "off"


async def test_active_group_survives_reload(hass, entry):
    await press(hass, f"button.{P}_bytt_na")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, f"sensor.{P}_aktiv_gruppe") == "b"
    assert state(hass, f"sensor.{P}_bytter_i_dag") == "1"


async def test_deviation_alarm_after_delay(hass, entry, freezer):
    events = async_capture_events(hass, "effektstyring_deviation")
    set_heater(hass, A[0], current=17.5, target=21)
    await hass.async_block_till_done()
    assert float(state(hass, f"sensor.{P}_stue_avvik")) == -3.5
    assert float(state(hass, f"sensor.{P}_storste_avvik")) == -3.5
    await advance(hass, freezer, minutes=44)
    assert state(hass, f"binary_sensor.{P}_stue_avviksvarsel") == "off"
    await advance(hass, freezer, minutes=2)
    alarm = hass.states.get(f"binary_sensor.{P}_stue_avviksvarsel")
    assert alarm.state == "on"
    assert alarm.attributes["type"] == "cold"
    assert state(hass, f"sensor.{P}_ovner_med_avvik") == "1"
    set_heater(hass, A[0], current=20.5, target=21)
    await hass.async_block_till_done()
    assert state(hass, f"binary_sensor.{P}_stue_avviksvarsel") == "off"
    assert [e.data["active"] for e in events] == [True, False]


async def test_setpoint_remembered_when_off(hass, entry):
    hass.states.async_set(
        A[0], "off", {"current_temperature": 19.0, "temperature": None}
    )
    await hass.async_block_till_done()
    assert float(state(hass, f"sensor.{P}_stue_settpunkt")) == 21
    assert float(state(hass, f"sensor.{P}_stue_avvik")) == -2


async def test_energy_runtime_and_hour(hass, calls, freezer):
    await to_next_hour(hass, freezer, minutes=1)
    config = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        data={
            "group_a": A,
            "group_b": B,
            "power_a": ["sensor.a"],
            "house_power": "sensor.hus",
        },
        options={"interval": "60", "hour_limit": 3.0, "pause": 0},
    )
    config.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    for _ in range(30):
        await advance(hass, freezer, minutes=1)
    assert float(state(hass, f"sensor.{P}_gruppe_a_energi")) == pytest.approx(
        0.6, abs=0.01
    )
    assert float(state(hass, f"sensor.{P}_gruppe_a_driftstid")) == pytest.approx(
        0.5, abs=0.01
    )
    assert float(state(hass, f"sensor.{P}_timesforbruk")) == pytest.approx(
        31 * 4 / 60, abs=0.01
    )
    assert float(state(hass, f"sensor.{P}_timesforbruk_estimat")) == pytest.approx(
        4.0, abs=0.05
    )
    assert state(hass, f"binary_sensor.{P}_effekttopp_fare") == "on"
    set_power(hass, "sensor.hus", 500)
    await hass.async_block_till_done()
    assert state(hass, f"binary_sensor.{P}_effekttopp_fare") == "off"


def test_hour_meter_rollover_and_gap():
    meter = HourMeter()
    start = dt_util.parse_datetime("2026-11-28T12:30:00+00:00")
    meter.update(start, 2000)
    assert meter.energy == pytest.approx(1.0)
    assert meter.estimated
    meter.update(start + timedelta(minutes=29), 2000)
    meter.update(start + timedelta(minutes=31), 1000)
    assert meter.energy == pytest.approx(2000 / 60 / 1000)
    assert not meter.estimated


async def test_interval_select_applies_without_reload(hass, entry):
    controller = entry.runtime_data
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": f"select.{P}_intervall", "option": "30"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert entry.runtime_data is controller
    assert entry.options["interval"] == "30"
    assert controller.next_rotation.minute in (0, 30)


async def test_services(hass, entry):
    await hass.services.async_call(
        DOMAIN, "set_active_group", {"group": "b"}, blocking=True
    )
    assert entry.runtime_data.active_group == "b"
    await hass.services.async_call(DOMAIN, "rotate_now", {}, blocking=True)
    assert entry.runtime_data.active_group == "a"


@pytest.mark.parametrize("apex", [True, False])
async def test_dashboard_references_existing_entities(hass, entry, apex):
    response = await hass.services.async_call(
        DOMAIN,
        "generate_dashboard",
        {"apexcharts": apex},
        blocking=True,
        return_response=True,
    )
    config = yaml.safe_load(response["yaml"])
    found: list[str] = []

    def walk(node, key=None):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for item in node:
                walk(item, key)
        elif key in ("entity", "entities") and isinstance(node, str):
            found.append(node)

    walk(config)
    assert len(found) > 20
    assert not [e for e in found if hass.states.get(e) is None]
    assert ("apexcharts" in response["yaml"]) is apex


async def test_reconfigure_removes_old_entities(hass, entry):
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"group_a": [A[0]]}
    )
    assert result["step_id"] == "group_b"
    assert result["data_schema"].schema["group_b"].config["exclude_entities"] == [A[0]]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"group_b": B}
    )
    assert result["step_id"] == "heater_power"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get(f"sensor.{P}_kjokken_avvik") is None
    assert registry.async_get(f"sensor.{P}_gruppe_a_effekt") is None
    assert registry.async_get(f"sensor.{P}_stue_avvik") is not None


async def test_unload_during_pause_completes_switch(hass, entry, calls):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "pause": 300}
    )
    await hass.async_block_till_done()
    task = hass.async_create_task(entry.runtime_data.async_switch_to("b"))
    for _ in range(5):
        await asyncio.sleep(0)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await task is True
    assert calls[-1] == ("turn_on", B[0])


async def test_unload_and_remove(hass, entry):
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_remove(entry.entry_id)
