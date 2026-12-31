"""Tester for bereder, kapasitetsledd, ladeplan, komfortplan og statistikk."""

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
import voluptuous as vol

from custom_components.effektstyring.const import DEFAULTS, DOMAIN
from custom_components.effektstyring.tariff import evaluate, parse_numbers

from .conftest import A, B
from .test_load import V, meter, state

P = "effektstyring"
TIERS = [2, 5, 10, 15, 20]
PRICES = [170, 290, 465, 715, 965, 1215]


# ------------------------------------------------------------------ kapasitetsledd


def test_parse_numbers():
    assert parse_numbers("2, 5;10,x") == [2, 5, 10]


def test_tariff_free_up_to_third_highest():
    status = evaluate(
        {"2026-12-01": 6, "2026-12-02": 5, "2026-12-03": 3.9},
        0,
        "2026-12-04",
        TIERS,
        PRICES,
    )
    assert status.label == "2–5 kWh"
    assert status.cost == 290
    assert status.hour_allows == 3.99  # 4,00 gir snittet 5,00: neste trinn
    assert "løfter snittet over 5 kWh" in status.reason


def test_tariff_room_inside_higher_tier():
    status = evaluate(
        {"2026-12-01": 6, "2026-12-02": 5, "2026-12-03": 4.5},
        0,
        "2026-12-04",
        TIERS,
        PRICES,
    )
    assert status.label == "5–10 kWh"
    # Snittet tåler 19 kWh, men én time får aldri gå over trinngrensen
    assert status.hour_allows == pytest.approx(10, abs=0.01)
    assert status.next_cost == 715


def test_tariff_chosen_max_tier():
    peaks = {"2026-12-01": 3, "2026-12-02": 2.5, "2026-12-03": 2}
    # I trinn 2–5. Valgt maks 5–10: timen får bruke opptil 10
    status = evaluate(peaks, 0, "2026-12-04", TIERS, PRICES, max_tier=2)
    assert status.label == "2–5 kWh"
    assert status.target_label == "5–10 kWh"
    assert status.hour_allows == pytest.approx(10, abs=0.01)
    assert "valgt" in status.reason
    # Valgt et lavere trinn enn måneden allerede er i: blir i dagens trinn
    status = evaluate(peaks, 0, "2026-12-04", TIERS, PRICES, max_tier=0)
    assert status.target_label == "2–5 kWh"
    assert status.hour_allows == pytest.approx(5, abs=0.01)
    # Høyere topper i måneden gjør at timen må holde seg lavere enn grensen
    status = evaluate(
        {"2026-12-01": 12, "2026-12-02": 11, "2026-12-03": 2},
        0,
        "2026-12-04",
        TIERS,
        PRICES,
        max_tier=3,
    )
    assert status.hour_allows == pytest.approx(15, abs=0.01)  # snitt ok, grensen tar
    status = evaluate(
        {"2026-12-01": 19, "2026-12-02": 18, "2026-12-03": 2},
        0,
        "2026-12-04",
        TIERS,
        PRICES,
        max_tier=3,
    )
    assert status.tier == 3 and status.hour_allows == pytest.approx(8, abs=0.01)


def test_peaks_from_statistics():
    from custom_components.effektstyring.tariff import peaks_from_statistics

    old = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/Oslo"))

    rows = [
        # 22:00 UTC 30. nov = 23:00 lokal 30. nov; 23:00 UTC = 00:00 1. des
        {
            "start": dt_util.parse_datetime("2026-11-30T22:00:00+00:00").timestamp(),
            "mean": 9000,
        },
        {"start": dt_util.parse_datetime("2026-11-30T23:00:00+00:00"), "mean": 4200},
        {"start": dt_util.parse_datetime("2026-12-01T05:00:00+00:00"), "mean": 7300},
        {"start": dt_util.parse_datetime("2026-12-02T05:00:00+00:00"), "mean": None},
    ]
    try:
        assert peaks_from_statistics(rows, "2026-12") == {"2026-12-01": 7.3}
    finally:
        dt_util.set_default_time_zone(old)


def test_tariff_top_tier_is_unlimited():
    status = evaluate(
        {"2026-12-01": 30, "2026-12-02": 25, "2026-12-03": 22},
        0,
        "2026-12-04",
        TIERS,
        PRICES,
    )
    assert status.label == "over 20 kWh"
    assert status.hour_allows >= 50


# ------------------------------------------------------------------ oppsett


@pytest.fixture
async def full_entry(hass, calls, easee, freezer):
    """Med bereder, varmepumpe og nattsenk."""
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-12-02 23:00:05+01:00")
    log = calls

    async def switch(call):
        log.append((f"input_boolean.{call.service}", call.data["entity_id"]))
        ids = call.data["entity_id"]
        for entity_id in [ids] if isinstance(ids, str) else ids:
            hass.states.async_set(
                entity_id, "on" if call.service == "turn_on" else "off"
            )

    async def set_temperature(call):
        log.append(
            ("set_temperature", call.data["entity_id"], call.data["temperature"])
        )
        ids = call.data["entity_id"]
        for entity_id in [ids] if isinstance(ids, str) else ids:
            old = hass.states.get(entity_id)
            hass.states.async_set(
                entity_id,
                old.state,
                {**old.attributes, "temperature": call.data["temperature"]},
            )

    hass.services.async_register("input_boolean", "turn_on", switch)
    hass.services.async_register("input_boolean", "turn_off", switch)
    hass.services.async_register("climate", "set_temperature", set_temperature)
    hass.states.async_set("input_boolean.bereder", "off")
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    hass.states.async_set(
        "climate.vp", "heat", {"temperature": 22, "current_temperature": 21}
    )
    hass.states.async_set("sensor.lader_status", "charging")
    hass.states.async_set("sensor.soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("binary_sensor.arbeidsdag", "on")
    await meter(hass, 3000)
    config = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=4,
        data={
            "heaters": [*A, *B],
            "house_power": "sensor.hus",
            "current_sensor": "sensor.l1",
            "fuse_amps": 50,
            "charger_device": "lader123",
            "charger_status": "sensor.lader_status",
            "charger_power": "sensor.lader_effekt",
            "soc_sensor": "sensor.soc",
            "workday_sensor": "binary_sensor.arbeidsdag",
            "water_heater": "input_boolean.bereder",
            "water_power": "sensor.bereder_w",
            "comfort_entity": "climate.vp",
            "setback_entities": ["climate.vp"],
        },
        options={
            **DEFAULTS,
            "charge_mode": "on",
            "hour_limit": 0,
            "setback_enabled": True,
            "notify_to_info": ["mobile_app_test"],
            "notify_to_advarsel": ["mobile_app_test"],
            "notify_to_alarm": ["mobile_app_test"],
        },
    )
    messages, acks = tts_soner(hass)
    config.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    config.messages = messages
    config.acks = acks
    return config


def tts_soner(hass):
    """Handlingene til TTS-soner: varsle og kvitter."""
    messages: list[dict] = []
    acks: list[dict] = []

    async def varsle(call):
        messages.append(dict(call.data))

    async def kvitter(call):
        acks.append(dict(call.data))

    hass.services.async_register("tts_soner", "varsle", varsle)
    hass.services.async_register("tts_soner", "kvitter", kvitter)
    return messages, acks


async def tick(hass, freezer, seconds=10, base=3000, car=0):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await meter(hass, base, car)


# ------------------------------------------------------------------ bereder


async def test_water_heater_needed_goes_before_car(hass, full_entry):
    # Ingen driftstid ennå i døgnet, billig time: må varme selv om bilen lader
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "needed"


async def test_water_heater_needed_late_in_day(hass, full_entry, calls, freezer):
    load = full_entry.runtime_data.load
    freezer.move_to("2026-12-03 09:30:00+01:00")  # dyrt, 2,5 t igjen av døgnet
    hass.states.async_set("sensor.lader_status", "disconnected")
    load.water.runtime = 0
    await tick(hass, freezer)
    assert load.water.needed(freezer_now(load)) is True
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "needed"


def freezer_now(load):
    from homeassistant.util import dt as dt_util

    return dt_util.utcnow()


# ------------------------------------------------------------------ ladeplan


async def test_departure_plan_spreads_over_cheap_hours(
    hass, full_entry, easee, freezer
):
    load = full_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        full_entry,
        options={**full_entry.options, "charge_mode": "plan", "target_soc": 80},
    )
    await hass.async_block_till_done()
    await tick(hass, freezer, 70)
    # 30 % av 78 kWh / 0,9 = 26 kWh over 23:00-06:00 (7 t) * 1,1 = 4086 W = 18 A
    assert load.plan["need_kwh"] == pytest.approx(26.0, abs=0.1)
    assert load.plan["amps"] == 18
    assert easee[-1]["current_p1"] == 18
    assert state(hass, f"sensor.{P}_ladestatus") == "planned"
    # Litt høyere batterinivå: planen endres ikke for 1 A
    hass.states.async_set("sensor.soc", "51", {"unit_of_measurement": "%"})
    await tick(hass, freezer, 70)
    assert easee[-1]["current_p1"] == 18


async def test_departure_plan_small_need_uses_lowest_current(
    hass, full_entry, easee, freezer
):
    """Bare noen prosent igjen: 6 A hele veien, ikke full strøm en kort stund."""
    load = full_entry.runtime_data.load
    hass.states.async_set("sensor.soc", "76", {"unit_of_measurement": "%"})
    hass.config_entries.async_update_entry(
        full_entry,
        options={**full_entry.options, "charge_mode": "plan", "target_soc": 80},
    )
    await hass.async_block_till_done()
    await tick(hass, freezer, 70)
    assert load.plan["amps"] == 6
    assert easee[-1]["current_p1"] == 6


async def test_departure_plan_steps_down_slowly(hass, full_entry, easee, freezer):
    """Ligger bilen foran planen, trappes strømmen ned, men høyst hver halvtime."""
    load = full_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        full_entry,
        options={**full_entry.options, "charge_mode": "plan", "target_soc": 80},
    )
    await hass.async_block_till_done()
    await tick(hass, freezer, 70)
    assert load.plan["amps"] == 18
    # Mye ladet: planen trenger mindre, men holder 18 A en halvtime først
    hass.states.async_set("sensor.soc", "62", {"unit_of_measurement": "%"})
    await tick(hass, freezer, 70)
    assert load.plan["amps"] == 18
    for _ in range(30):
        await tick(hass, freezer, 60)
    assert load.plan["amps"] < 18
    lowered = load.plan["amps"]
    assert easee[-1]["current_p1"] == lowered
    # Henger den etter igjen, går den opp med en gang
    hass.states.async_set("sensor.soc", "40", {"unit_of_measurement": "%"})
    await tick(hass, freezer, 70)
    assert load.plan["amps"] > lowered


async def test_departure_plan_counts_charging_between_soc_reports(
    hass, full_entry, easee, freezer
):
    """Bilen melder hele prosent: det som er ladet siden regnes med."""
    load = full_entry.runtime_data.load
    per_pct = load.battery_kwh / 0.9 / 100
    assert load._soc_estimate(50, per_pct) == 50
    load.session_kwh += per_pct / 2
    assert load._soc_estimate(50, per_pct) == pytest.approx(50.5, abs=0.01)
    load.session_kwh += per_pct * 3  # bilen har ikke meldt: høyst 0,9 ekstra
    assert load._soc_estimate(50, per_pct) == pytest.approx(50.9, abs=0.01)
    assert load._soc_estimate(51, per_pct) == 51


async def test_departure_plan_profile_leaves_out_the_car(
    hass, full_entry, easee, freezer
):
    """Timene bilen ladet i før, regnes ikke som husets forbruk i planen."""
    load = full_entry.runtime_data.load
    load._hour_limit_seen = 10.0
    now = dt_util.utcnow()
    for days in range(1, 4):
        for hour in range(24):
            start = (now - timedelta(days=days)).replace(
                hour=hour, minute=0, second=0, microsecond=0
            )
            load.rotation.cost.hourly[start.isoformat()] = {
                "house": 9.0,
                "charger": 5.0,
            }
    slots = load._plan_slots(now, now + timedelta(hours=2), 230.0, 6, 32)
    # 10 kWh - buffer - 4 kWh hus, ikke 10 - 9
    assert slots[0][3] == pytest.approx(10 - load.hour_buffer_kwh - 4.0, abs=0.05)


async def test_departure_plan_waits_in_expensive_hours(
    hass, full_entry, easee, freezer
):
    freezer.move_to("2026-12-03 15:00:00+01:00")
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "charge_mode": "plan"}
    )
    await hass.async_block_till_done()
    await tick(hass, freezer)
    assert state(hass, f"sensor.{P}_ladestatus") == "waiting"


async def test_departure_plan_while_waiting_shows_amps_and_ready(
    hass, full_entry, easee, freezer
):
    """Om dagen venter planen, men viser strømmen og at den rekker avreise."""
    freezer.move_to("2026-12-03 15:00:00+01:00")
    load = full_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        full_entry,
        options={**full_entry.options, "charge_mode": "plan", "target_soc": 80},
    )
    await hass.async_block_till_done()
    await tick(hass, freezer)
    assert state(hass, f"sensor.{P}_ladestatus") == "waiting"
    # 26 kWh over 22:00-06:00 (8 t) * 1,1 = 3575 W = 16 A
    assert load.plan["amps"] == 16
    assert dt_util.parse_datetime(load.plan["start"]).hour == 22
    assert load.ready_by_departure is True


async def test_departure_plan_shown_when_full_or_disconnected(
    hass, full_entry, easee, freezer
):
    """Planen (og batterinivået) vises selv om bilen er full eller frakoblet."""
    load = full_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        full_entry,
        options={**full_entry.options, "charge_mode": "plan", "target_soc": 80},
    )
    await hass.async_block_till_done()
    hass.states.async_set("sensor.soc", "80", {"unit_of_measurement": "%"})
    await tick(hass, freezer, 70)
    assert state(hass, f"sensor.{P}_ladestatus") == "full"
    assert load.plan["need_kwh"] == 0
    assert load.ready_by_departure is True

    hass.states.async_set("sensor.soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.lader_status", "disconnected")
    await tick(hass, freezer, 70)
    assert state(hass, f"sensor.{P}_ladestatus") == "disconnected"
    assert load.plan["need_kwh"] == pytest.approx(26.0, abs=0.1)

    # Uten batterinivå: ingen plan
    hass.states.async_set("sensor.soc", "unavailable")
    await tick(hass, freezer, 70)
    assert load.plan == {}


# ------------------------------------------------------------------ komfort og nattsenk


async def test_setback_while_car_charges_then_restore(hass, full_entry, calls, freezer):
    await tick(hass, freezer, 10, 3000, 31)
    assert state(hass, f"binary_sensor.{P}_nattsenk") == "on"
    assert hass.states.get("climate.vp").attributes["temperature"] == 20
    # 7130 W i 85 min = 10,1 kWh
    for _ in range(85 * 6):
        await tick(hass, freezer, 10, 3000, 31)
    assert state(hass, f"binary_sensor.{P}_nattsenk") == "off"
    assert hass.states.get("climate.vp").attributes["temperature"] == 22
    # Bare én gang per natt
    await tick(hass, freezer, 10, 3000, 31)
    assert hass.states.get("climate.vp").attributes["temperature"] == 22


async def test_setback_respects_manual_change(hass, full_entry, calls, freezer):
    await tick(hass, freezer, 10, 3000, 31)
    old = hass.states.get("climate.vp")
    hass.states.async_set(
        "climate.vp", old.state, {**old.attributes, "temperature": 23}
    )
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": f"switch.{P}_nattsenk_under_lading"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get("climate.vp").attributes["temperature"] == 23


async def test_comfort_schedule(hass, full_entry, calls, freezer):
    freezer.move_to("2026-12-03 04:59:58+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    calls.clear()
    freezer.move_to("2026-12-03 05:00:00.6+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert ("set_temperature", "climate.vp", 22.0) in calls
    freezer.move_to("2026-12-03 08:00:00.6+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("climate.vp").attributes["temperature"] == 20


# ------------------------------------------------------------------ statistikk og varsler


async def test_summary_button_and_stats(hass, full_entry, freezer):
    await tick(hass, freezer, 10, 3000, 31)
    await tick(hass, freezer, 60, 3000, 31)
    await hass.services.async_call(
        "button", "press", {"entity_id": f"button.{P}_send_oppsummering"}, blocking=True
    )
    await hass.async_block_till_done()
    summary = [m for m in full_entry.messages if "Ukesoppsummering" in m["tittel"]]
    assert summary and "Billading" in summary[-1]["message"]
    stats = hass.states.get(f"sensor.{P}_ukestatistikk").attributes
    assert stats["car_kwh"] > 0.1


async def test_hour_allows_sensor_and_auto_limit(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.daily_peaks = {"2026-12-01": 6, "2026-12-02": 5, "2026-12-03": 4.5}
    freezer.move_to("2026-12-04 12:00:05+01:00")
    await tick(hass, freezer)
    assert state(hass, f"sensor.{P}_kapasitetstrinn") == "5–10 kWh"
    assert float(state(hass, f"sensor.{P}_timen_taler")) == pytest.approx(10, abs=0.01)
    assert "tåler" in hass.states.get(f"sensor.{P}_timen_taler").attributes["reason"]
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "hour_mode": "tier"}
    )
    await tick(hass, freezer)
    # 10 kWh - 0,5 buffer over resten av timen: under 45 A, trinnet styrer
    allowed = float(state(hass, f"sensor.{P}_tillatt_effekt"))
    assert 9000 < allowed < 45 * V
    assert load.hour_source == "tier"
    # Bufferen og valgt maks trinn kan endres fra entitetene
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": f"number.{P}_buffer_timesgrense", "value": 1.5},
        blocking=True,
    )
    await tick(hass, freezer)
    assert float(state(hass, f"sensor.{P}_tillatt_effekt")) < allowed - 900
    select = f"select.{P}_maks_kapasitetstrinn"
    assert "10–15 kWh" in hass.states.get(select).attributes["options"]
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": select, "option": "10–15 kWh"},
        blocking=True,
    )
    await tick(hass, freezer)
    assert full_entry.options["max_tier"] == "3"
    assert state(hass, select) == "10–15 kWh"
    assert float(state(hass, f"sensor.{P}_timen_taler")) == pytest.approx(15, abs=0.01)


def test_tariff_early_month_divides_by_three():
    status = evaluate({}, 0, "2026-12-01", TIERS, PRICES)
    assert status.days == 0
    assert status.hour_allows == pytest.approx(2, abs=0.01)  # aldri over grensen
    assert "venter" in status.reason


async def test_auto_hour_limit_waits_for_three_days(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "hour_mode": "tier"}
    )
    load.daily_peaks = {}
    freezer.move_to("2026-12-01 12:00:05+01:00")
    await tick(hass, freezer)
    assert load.level == 0
    assert load.allowed == pytest.approx(45 * V, rel=0.01)


async def test_setback_restored_when_setpoint_returns(hass, full_entry, freezer):
    await tick(hass, freezer, 10, 3000, 31)
    assert hass.states.get("climate.vp").attributes["temperature"] == 20
    # Av og skjuler settpunktet mens senkingen avsluttes
    hass.states.async_set("climate.vp", "off", {"current_temperature": 21})
    for _ in range(85 * 6):
        await tick(hass, freezer, 10, 3000, 31)
    comfort = full_entry.runtime_data.load.comfort
    assert comfort.active is False
    assert "climate.vp" in comfort.lowered  # venter på å kunne settes tilbake
    hass.states.async_set(
        "climate.vp", "heat", {"temperature": 20, "current_temperature": 21}
    )
    await tick(hass, freezer, 10, 3000, 31)
    assert hass.states.get("climate.vp").attributes["temperature"] == 22
    assert not comfort.lowered


async def test_meter_fault_turns_water_heater_off(hass, full_entry, freezer):
    assert state(hass, "input_boolean.bereder") == "on"
    for entity_id in ("sensor.hus", "sensor.l1"):
        hass.states.async_set(entity_id, "unavailable")
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "input_boolean.bereder") == "off"


async def test_plan_with_bad_departure_falls_back(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "departure": "25:99"}
    )
    await hass.async_block_till_done()
    assert dt_util.as_local(load._departure(dt_util.utcnow())).hour == 7


async def schedule_mode(hass, entry):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "water_mode": "schedule"}
    )
    await hass.async_block_till_done()


async def test_water_schedule_finishes_heating_before_off(
    hass, full_entry, calls, freezer
):
    hass.states.async_set("sensor.lader_status", "disconnected")
    await schedule_mode(hass, full_entry)
    freezer.move_to("2026-12-03 16:59:00+01:00")  # torsdag
    hass.states.async_set("input_boolean.bereder", "on")
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    await tick(hass, freezer, 70)  # 17:00:10
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "finishing"
    hass.states.async_set("sensor.bereder_w", "30", {"unit_of_measurement": "W"})
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "off"
    assert state(hass, f"sensor.{P}_bereder_status") == "scheduled_off"


async def test_water_schedule_gives_up_waiting_after_an_hour(hass, full_entry, freezer):
    hass.states.async_set("sensor.lader_status", "disconnected")
    await schedule_mode(hass, full_entry)
    freezer.move_to("2026-12-03 17:00:05+01:00")
    hass.states.async_set("input_boolean.bereder", "on")
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "on"
    for _ in range(61):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"


async def test_water_schedule_on_at_night_and_weekend(hass, full_entry, freezer):
    hass.states.async_set("sensor.lader_status", "disconnected")
    await schedule_mode(hass, full_entry)
    hass.states.async_set("input_boolean.bereder", "off")
    freezer.move_to("2026-12-03 22:00:30+01:00")
    await tick(hass, freezer, 301)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "scheduled_on"
    # Fridag: på også i av-perioden
    hass.states.async_set("binary_sensor.arbeidsdag", "off")
    hass.states.async_set("input_boolean.bereder", "off")
    freezer.move_to("2026-12-05 18:00:00+01:00")
    await tick(hass, freezer, 301)
    assert state(hass, "input_boolean.bereder") == "on"


async def test_water_schedule_windows_parse(hass, full_entry):
    water = full_entry.runtime_data.load.water
    assert water.off_windows() == [(180, 300), (1020, 1320)]


async def test_water_auto_waits_for_thermostat_before_off(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.water.runtime = 5 * 3600  # minste driftstid nådd
    freezer.move_to("2026-12-03 09:00:00+01:00")  # dyr time: ingen grunn til å varme
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.states.async_set("input_boolean.bereder", "on")
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    await tick(hass, freezer, 301)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "finishing"
    hass.states.async_set("sensor.bereder_w", "12", {"unit_of_measurement": "W"})
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "off"


async def test_water_heater_runs_in_cheap_hour_with_room(
    hass, full_entry, calls, freezer
):
    load = full_entry.runtime_data.load
    load.water.runtime = 5 * 3600  # minste driftstid er nådd
    await hass.services.async_call(
        "input_boolean",
        "turn_off",
        {"entity_id": "input_boolean.bereder"},
        blocking=True,
    )
    freezer.tick(timedelta(seconds=301))
    # «Lad nå» og bilen vil ha mer enn det er plass til: bilen går foran
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "off"
    assert state(hass, f"sensor.{P}_bereder_status") == "yield_car"
    hass.states.async_set("sensor.lader_status", "disconnected")
    await tick(hass, freezer, 310)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "opportunity"


async def test_water_heater_shed_after_heaters(hass, full_entry, calls, freezer):
    load = full_entry.runtime_data.load
    hass.states.async_set("sensor.lader_status", "disconnected")
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "on"
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    calls.clear()
    for _ in range(4):
        await tick(hass, freezer, 5, 11000)  # over grensen, under sikringen
    assert load.level == 1  # lav prioritet først
    assert state(hass, "input_boolean.bereder") == "on"
    for _ in range(8):
        await tick(hass, freezer, 5, 11000)
    assert load.level == 3  # berederen sist
    assert state(hass, "input_boolean.bereder") == "off"
    assert load.order == ["low", "medium", "water"]
    # Talen er kort og uten tall, og bare første trinn snakker
    await hass.async_block_till_done()
    shed = [m for m in full_entry.messages if "koblet ut" in (m["tittel"] or "")]
    assert len(shed) == 3
    assert {m["tts_melding"] for m in shed} == {
        "Høyt strømforbruk. Noe varme er slått av."
    }
    assert shed[0].get("tale", True) is True
    assert "Forbruk" in shed[0]["message"]  # tallene står på telefonen


async def test_water_order_first_can_be_chosen(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "water_order": "first"}
    )
    await tick(hass, freezer)
    assert load.order == ["water", "low", "medium"]
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    for _ in range(4):
        await tick(hass, freezer, 5, 11000)
    assert load.level == 1
    assert state(hass, "input_boolean.bereder") == "off"


async def test_water_order_change_waits_for_normal_load(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    hass.states.async_set("sensor.lader_status", "disconnected")
    for _ in range(4):
        await tick(hass, freezer, 5, 11000)
    assert load.level == 1
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "water_order": "first"}
    )
    await tick(hass, freezer, 5, 11000)
    assert load.order[0] == "low"  # uendret mens noe er ute


async def test_water_yields_to_car_until_done(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.water.runtime = 5 * 3600
    hass.states.async_set("sensor.bereder_w", "30", {"unit_of_measurement": "W"})
    # «Lad nå» og bilen får ikke nok: 9000 W hus gir bare 5 A
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "charge_mode": "on"}
    )
    for _ in range(3):
        await tick(hass, freezer, 10, 8200, 6)
    assert load.reason == "limited"
    assert load.water.yielding
    assert state(hass, "input_boolean.bereder") == "off"
    assert state(hass, f"sensor.{P}_bereder_status") == "yield_car"
    # Bilen kobles fra: berederen kan komme tilbake
    hass.states.async_set("sensor.lader_status", "disconnected")
    await tick(hass, freezer, 310, 3000)
    await tick(hass, freezer, 70, 3000)
    assert not load.water.yielding
    assert state(hass, "input_boolean.bereder") == "on"


async def test_water_does_not_switch_on_with_others(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.water.runtime = 5 * 3600
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.states.async_set("input_boolean.bereder", "off")
    freezer.tick(timedelta(seconds=301))
    load.note_switch_on()  # f.eks. en ovnsgruppe akkurat slått på
    await tick(hass, freezer, 5)
    assert state(hass, "input_boolean.bereder") == "off"
    assert state(hass, f"sensor.{P}_bereder_status") == "staggered"
    await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "on"
    # Rotasjonen venter til berederen har gått et minutt
    assert 50 < load.stagger_wait() <= 60


async def test_water_waits_for_room_near_limit(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.water.runtime = 5 * 3600
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.states.async_set("input_boolean.bereder", "off")
    freezer.tick(timedelta(seconds=301))
    # 10350 - 7500 = 2850 W: plass til 2000 W, men ikke til 1500 W margin
    await tick(hass, freezer, 70, 7500)
    assert state(hass, "input_boolean.bereder") == "off"
    await tick(hass, freezer, 70, 6000)
    assert state(hass, "input_boolean.bereder") == "on"


# ------------------------------------------------------------------ sensoralarm


async def test_sensor_alarm_after_grace_and_recovery(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.health._started = dt_util.utcnow() - timedelta(hours=1)
    hass.states.async_set("sensor.soc", "unavailable")
    await tick(hass, freezer, 60)
    assert state(hass, f"binary_sensor.{P}_sensoralarm") == "off"  # under 5 min
    for _ in range(5):
        await tick(hass, freezer, 60)
    alarm = hass.states.get(f"binary_sensor.{P}_sensoralarm")
    assert alarm.state == "on"
    assert alarm.attributes["missing"] == ["sensor.soc"]
    assert "Batterinivå" in alarm.attributes["details"][0]["role"]
    assert any("Sensor mangler" in m["tittel"] for m in full_entry.messages)
    hass.states.async_set("sensor.soc", "55", {"unit_of_measurement": "%"})
    await tick(hass, freezer, 15)
    assert state(hass, f"binary_sensor.{P}_sensoralarm") == "off"
    assert any("Sensor tilbake" in m["tittel"] for m in full_entry.messages)


async def test_meter_alarm_after_30_seconds_when_one_remains(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.health._started = dt_util.utcnow() - timedelta(hours=1)
    for _ in range(4):
        freezer.tick(timedelta(seconds=10))
        hass.states.async_set("sensor.l1", "unavailable")
        hass.states.async_set("sensor.hus", "3000", {"unit_of_measurement": "W"})
        hass.states.async_set("sensor.lader_effekt", "0", {"unit_of_measurement": "W"})
        await hass.async_block_till_done()
    alarm = hass.states.get(f"binary_sensor.{P}_sensoralarm")
    assert alarm.state == "on"
    assert "effekt ÷ spenning" in alarm.attributes["details"][0]["consequence"]
    assert not load.fault  # husets effekt holder for å styre


async def test_water_temp_missing_falls_back_to_hours(hass, full_entry, freezer):
    water = full_entry.runtime_data.load.water
    water.temp_source = "sensor.vanntemp"
    hass.states.async_set("sensor.vanntemp", "unavailable")
    water.runtime = 0
    assert water.needed(dt_util.utcnow()) is True  # billig time og for få timer


async def test_water_power_missing_waits_before_off(hass, full_entry, freezer):
    water = full_entry.runtime_data.load.water
    hass.states.async_set("sensor.bereder_w", "unavailable")
    assert state(hass, "input_boolean.bereder") == "on"
    now = dt_util.utcnow()
    assert await water._soft_off(now) is False
    assert await water._soft_off(now + timedelta(minutes=61)) is True


# ------------------------------------------------------------------ varsling


async def test_notification_goes_to_tts_soner(hass, full_entry):
    load = full_entry.runtime_data.load
    full_entry.messages.clear()
    load._send("🚨 Sikring truet", "56 A.", kind="fuse")
    load._send("🔥 Trinn 1: laster koblet ut", "Stue.", kind="shed")
    load._send("✅ Normal last", "Trinn 1 inn.", kind="shed")
    await hass.async_block_till_done()
    got = full_entry.messages
    assert [m["prioritet"] for m in got] == ["alarm", "advarsel", "info"]
    alarm = got[0]
    assert alarm["tittel"] == "🚨 Sikring truet"
    assert alarm["message"] == "56 A."
    assert alarm["tts_melding"] == "Sikring truet"
    # Egen kort tekst til høyttalerne, hele meldingen til telefonen
    short = load.notifier.varsle_data(
        "🚨 Sikring truet", "56 A. Lang tekst.", "alarm", spoken="Sikring truet."
    )
    assert short["tts_melding"] == "Sikring truet."
    assert short["message"] == "56 A. Lang tekst."
    assert alarm["varsle_tts"] is True and got[1]["varsle_tts"] is False
    assert alarm["mottakere"] == ["mobile_app_test"] and alarm["push"] is True
    # Alarmer må kvitteres som standard, ett problem er én alarm
    assert alarm["kvittering"] is True
    assert alarm["alarm_id"] == "effektstyring_fuse"
    assert alarm["tag"] == "effektstyring_fuse"
    assert "kvittering" not in got[1]
    assert alarm["undertittel"] == "Effektstyring · Sikring"
    assert alarm["url"] == "/effektstyring"
    assert "knapper" not in alarm and "alarm_hoyttalere" not in alarm
    assert alarm["lagre"] is True and alarm["ignorer_sovn"] is False

    # Slått av med bryteren: TTS-soner får ingenting, siden har fortsatt loggen
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": f"switch.{P}_varsler_til_tts_soner"},
        blocking=True,
    )
    got.clear()
    load._send("🚨 Sikring truet", "57 A.")
    await hass.async_block_till_done()
    assert got == []
    assert load.notifier.latest["message"] == "57 A."

    # Laveste prioritet
    hass.config_entries.async_update_entry(
        full_entry,
        options={
            **full_entry.options,
            "notify_enabled": True,
            "notify_min": "advarsel",
        },
    )
    load._send("✅ Normal last", "Inn.")
    load._send("⚠️ Sensor mangler", "Lader.")
    await hass.async_block_till_done()
    assert [m["prioritet"] for m in got] == ["advarsel"]


async def test_notification_choices_per_priority(hass, full_entry):
    hass.config_entries.async_update_entry(
        full_entry,
        options={
            **full_entry.options,
            "notify_to_info": [],
            "notify_to_advarsel": ["notify.mobile_app_b"],
            "notify_to_alarm": ["mobile_app_b", "mobile_app_c"],
            "notify_speakers": ["advarsel", "alarm"],
            "notify_ignore_sleep": ["alarm"],
            "notify_ack": ["advarsel", "alarm"],
            "notify_repeat": 3,
            "notify_max_duration": 0,
            "notify_alarm_speakers": "valgte",
            "notify_save": ["advarsel", "alarm"],
            "notify_subtitle": False,
            "notify_link": False,
            "notify_button": True,
        },
    )
    load = full_entry.runtime_data.load
    full_entry.messages.clear()
    load._send("✅ Lading ferdig", "80 %.")
    load._send("⚠️ Sensor mangler", "Lader.", group="sensor_x")
    load._send("🚨 Nødstopp", "Over sikringen.")
    await hass.async_block_till_done()
    info, warn, alarm = full_entry.messages
    assert info["push"] is False and info["mottakere"] == []
    assert info["lagre"] is False and info["varsle_tts"] is False
    assert warn["mottakere"] == ["mobile_app_b"] and warn["push"] is True
    assert warn["varsle_tts"] is True and warn["ignorer_sovn"] is False
    assert warn["kvittering"] is True and warn["alarm_id"] == "effektstyring_sensor_x"
    assert warn["gjenta_hvert"] == 3 and warn["maks_varighet"] == 0
    assert "alarm_hoyttalere" not in warn
    assert alarm["mottakere"] == ["mobile_app_b", "mobile_app_c"]
    assert alarm["ignorer_sovn"] is True
    assert alarm["alarm_hoyttalere"] == "valgte"
    # Uten gruppe: TTS-soner lager egen alarm-id og tag
    assert (
        alarm["kvittering"] is True and "alarm_id" not in alarm and "tag" not in alarm
    )
    assert alarm["knapper"] == [
        {"tittel": "Åpne Effektstyring", "uri": "/effektstyring"}
    ]
    assert "undertittel" not in alarm and "url" not in alarm


async def test_notification_without_tts_soner(hass, full_entry, caplog):
    hass.services.async_remove("tts_soner", "varsle")
    load = full_entry.runtime_data.load
    load._send("🚨 Sikring truet", "57 A.")
    load._send("🚨 Sikring truet", "58 A.")
    await hass.async_block_till_done()
    assert load.notifier.latest["message"] == "58 A."
    assert caplog.text.count("TTS-soner er ikke satt opp") == 1


async def test_notification_log_on_page(hass, full_entry):
    from custom_components.effektstyring.panel import _entry_info

    load = full_entry.runtime_data.load
    for i in range(55):
        load._send("✅ Test", f"nr {i}")
    await hass.async_block_till_done()
    sensor = hass.states.get(f"sensor.{P}_siste_varsel")
    assert sensor.state == "✅ Test"
    assert sensor.attributes["message"] == "nr 54"
    info = _entry_info(hass, full_entry)["notifications"]
    assert len(info["items"]) == 50 and info["items"][0]["message"] == "nr 54"
    assert info["unread"] == 50
    load.notifier.mark_read()
    assert load.notifier.unread == 0
    # Lagres og hentes igjen
    stored = load._as_dict()["notifications"]
    load.notifier.restore(stored)
    assert load.notifier.as_list()[0]["message"] == "nr 54"
    load._send("ℹ️ Ny", "x")
    assert load.notifier.latest["id"] > max(i["id"] for i in stored)


async def test_history_fills_month(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    freezer.move_to("2026-12-04 12:00:00+01:00")
    rows = [
        {"start": dt_util.parse_datetime(f"2026-12-0{d}T17:00:00+00:00"), "mean": w}
        for d, w in ((1, 8100), (2, 7400), (3, 9200))
    ]
    load.daily_peaks = {"2026-12-03": 9.5}
    assert load.merge_history(rows, dt_util.utcnow()) == 2
    assert load.daily_peaks["2026-12-03"] == 9.5  # egen måling høyere: beholdes
    assert load.daily_peaks["2026-12-01"] == 8.1
    status = load.tariff_status()
    assert status.days == 3 and status.label == "5–10 kWh"


async def test_history_import_reads_recorder(hass, full_entry, freezer):
    from unittest.mock import MagicMock, patch

    load = full_entry.runtime_data.load
    freezer.move_to("2026-12-04 12:00:00+01:00")
    source = load.rotation.house_source
    rows = [
        {"start": dt_util.parse_datetime("2026-12-02T17:00:00+00:00"), "mean": 6600}
    ]
    recorder = MagicMock()
    recorder.async_db_ready = hass.loop.create_future()
    recorder.async_db_ready.set_result(True)

    async def run(func, *args):
        assert args[3] == {source} and args[4] == "hour" and args[5] == {"power": "W"}
        return {source: rows}

    recorder.async_add_executor_job = run
    hass.config.components.add("recorder")
    with patch("homeassistant.components.recorder.get_instance", return_value=recorder):
        await load._async_import_history()
    assert load.daily_peaks["2026-12-02"] == 6.6


async def test_last_month_and_tier_limit(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.daily_peaks = {"2026-11-28": 8.0, "2026-11-29": 9.0, "2026-11-30": 7.0}
    load._close_month("2026-12")
    m = load.last_month
    assert m["month"] == "2026-11" and m["tier"] == "5–10 kWh" and m["average"] == 8.0
    assert m["top_days"][0] == {"date": "2026-11-29", "kwh": 9.0, "hour": None}
    freezer.move_to("2026-12-04 12:00:05+01:00")
    load.daily_peaks = {"2026-12-01": 6, "2026-12-02": 5, "2026-12-03": 4.5}
    await tick(hass, freezer)
    assert float(state(hass, f"sensor.{P}_trinngrense")) == 10
    assert float(state(hass, f"sensor.{P}_kapasitetsledd_forrige_maned")) == 8.0
    attrs = hass.states.get(f"sensor.{P}_trinngrense").attributes
    assert attrs["buffer_kwh"] == 0.5 and attrs["tier"] == "5–10 kWh"


async def test_hour_mode_migrated_from_old_switch(hass, calls):
    """Gammel bryter og fast grense blir valget «Timesgrense»."""
    from custom_components.effektstyring.panel import _validate_option

    for old, expected in (
        ({"auto_hour_limit": True, "hour_limit": 3.0}, "tier"),
        ({"auto_hour_limit": False, "hour_limit": 3.0}, "fixed"),
        ({"hour_limit": 0}, "off"),
    ):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={"group_a": ["climate.stue"], "group_b": ["climate.gang"]},
            options={"interval": "60", **old},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.options["hour_mode"] == expected
        assert "auto_hour_limit" not in entry.options
        await hass.config_entries.async_unload(entry.entry_id)
    assert _validate_option("hour_mode", "tier") == "tier"
    assert _validate_option("max_tier", "2") == "2"
    assert _validate_option("max_tier", "") == "auto"
    with pytest.raises(vol.Invalid):
        _validate_option("max_tier", "x")


async def test_water_last_switch_is_stored(hass, full_entry):
    from homeassistant.util import dt as dt_util

    water = full_entry.runtime_data.load.water
    now = dt_util.utcnow().replace(microsecond=0)
    water._last_switch = now
    data = water.as_dict()
    water._last_switch = None
    water.restore(data)
    assert water._last_switch == now


async def test_notification_kinds_and_auto_ack(hass, full_entry):
    hass.config_entries.async_update_entry(
        full_entry,
        options={**full_entry.options, "notify_kinds": ["meter", "fuse"]},
    )
    load = full_entry.runtime_data.load
    full_entry.messages.clear()
    load._send("📈 Nytt kapasitetstrinn", "5-10", kind="tier")  # ikke valgt
    load._send("🚨 Sikring truet", "57 A.", kind="fuse")
    load._send("✅ Måling tilbake", "OK", kind="meter", resolves=True)
    await hass.async_block_till_done()
    titles = [m["tittel"] for m in full_entry.messages]
    assert titles == ["🚨 Sikring truet", "✅ Måling tilbake"]
    assert load.notifier.log[-3]["title"] == "📈 Nytt kapasitetstrinn"  # logges likevel
    # Løst: alarmen for gruppen kvitteres, og «løst» får samme tag
    assert full_entry.acks == [{"alarm_id": "effektstyring_meter"}]
    assert full_entry.messages[1]["tag"] == "effektstyring_meter"

    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "notify_auto_ack": False}
    )
    load._send("✅ Måling tilbake", "OK", kind="meter", resolves=True)
    await hass.async_block_till_done()
    assert len(full_entry.acks) == 1


async def test_month_report(hass, full_entry):
    load = full_entry.runtime_data.load
    c = full_entry.runtime_data
    load.daily_peaks = {"2026-11-03": 6.2, "2026-11-10": 7.1, "2026-11-20": 5.0}
    c.cost.months["2026-11"] = {
        "kwh": 1500.0,
        "norges": 750.0,
        "spot": 1200.0,
        "norges_s": 750.0,
    }
    c.cost.use_months["2026-11"] = {
        "water": {"kwh": 300, "kr": 150},
        "rest": {"kwh": 1200, "kr": 600},
    }
    load._close_month("2026-12")
    report = load.notifier.latest
    assert report["title"].startswith("🗓️ Månedsrapport 11.2026")
    assert "Toppdøgn" in report["message"]
    assert "Regning ca." in report["message"]
    assert "sparte 450 kr" in report["message"]
    assert "Bereder 150 kr" in report["message"]


async def test_water_smart_learns_night_block(hass, full_entry, calls, freezer):
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "water_mode": "smart"}
    )
    await hass.async_block_till_done()
    load = full_entry.runtime_data.load
    water = load.water
    freezer.move_to("2026-12-03 01:00:00+01:00")
    hass.states.async_set("input_boolean.bereder", "off")
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    await tick(hass, freezer)
    # 4 t innstilling + 30 min margin, så sent som mulig: 01:30-06:00
    night = [dt_util_parse(x) for x in water.plan["night"]]
    assert dt_util_local(night[1]).hour == 6
    assert (night[1] - night[0]) == timedelta(hours=4, minutes=30)
    assert state(hass, "input_boolean.bereder") == "off"
    freezer.move_to("2026-12-03 01:30:05+01:00")
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "planned"
    # Varmer i 2 timer, så bryter termostaten
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    for _ in range(120):
        await tick(hass, freezer, 60)
    hass.states.async_set("sensor.bereder_w", "5", {"unit_of_measurement": "W"})
    for _ in range(5):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"
    assert water.needs["night"] and abs(water.needs["night"][0] - 7200) < 180
    assert water.last_full is not None
    # Neste natt: 2 t + 30 min, ferdig 06:00
    freezer.move_to("2026-12-03 21:00:00+01:00")
    water._plan_at = None
    await tick(hass, freezer)
    night = [dt_util_parse(x) for x in water.plan["night"]]
    assert (night[1] - night[0]) == timedelta(hours=2, minutes=30)


def dt_util_parse(value):
    from homeassistant.util import dt as dt_util

    return dt_util.parse_datetime(value)


def dt_util_local(value):
    from homeassistant.util import dt as dt_util

    return dt_util.as_local(value)


def test_tariff_early_month_uses_last_month_tier():
    # Forrige måned endte i 5–10: holdes der de første døgnene, ikke 0–2
    status = evaluate({}, 0, "2026-12-01", TIERS, PRICES, last_month_tier=2)
    assert status.target_tier == 2
    assert status.from_last_month and status.ready
    assert status.hour_allows == pytest.approx(10, abs=0.01)
    assert "forrige måneds" in status.reason
    # Etter tre døgn gjelder månedens eget trinn
    peaks = {"2026-12-01": 4, "2026-12-02": 4, "2026-12-03": 4}
    status = evaluate(peaks, 0, "2026-12-04", TIERS, PRICES, last_month_tier=2)
    assert not status.from_last_month
    assert status.target_tier == 1


def test_tariff_early_month_without_history_not_ready():
    status = evaluate({}, 0, "2026-12-01", TIERS, PRICES)
    assert not status.ready
    assert evaluate({}, 0, "2026-12-01", TIERS, PRICES, max_tier=2).ready


async def test_no_hour_warning_early_month_without_history(
    hass, full_entry, freezer, monkeypatch
):
    load = full_entry.runtime_data.load
    load.daily_peaks = {}
    load.last_month = None
    sent = []
    load._send = lambda title, *a, **k: sent.append(title)
    monkeypatch.setattr(
        type(load.rotation), "hour_projected", property(lambda self: 6.0)
    )
    freezer.move_to("2026-12-01 12:25:00+01:00")
    load._check_tariff(dt_util.utcnow())
    assert "⚠️ Timen gir nytt trinn" not in sent
    load._warned_hour = None
    load.last_month = {"month": "2026-11", "average": 3.0}  # trinn 2–5
    load._check_tariff(dt_util.utcnow())
    assert "⚠️ Timen gir nytt trinn" in sent


async def test_hour_warning_waits_for_a_reliable_estimate(
    hass, full_entry, freezer, monkeypatch
):
    """En topp tidlig i timen (koking) varsles ikke; den kan jevne seg ut."""
    load = full_entry.runtime_data.load
    load.daily_peaks = {}
    load.last_month = {"month": "2026-11", "average": 3.0}
    sent = []
    load._send = lambda title, *a, **k: sent.append(title)
    monkeypatch.setattr(
        type(load.rotation), "hour_projected", property(lambda self: 6.0)
    )
    freezer.move_to("2026-12-01 12:19:50+01:00")
    load._check_tariff(dt_util.utcnow())
    assert "⚠️ Timen gir nytt trinn" not in sent
    freezer.move_to("2026-12-01 12:20:00+01:00")
    load._check_tariff(dt_util.utcnow())
    assert "⚠️ Timen gir nytt trinn" in sent


async def test_no_new_tier_notice_while_month_fills(hass, full_entry, freezer):
    load = full_entry.runtime_data.load
    load.last_month = {"month": "2026-11", "average": 7.0}  # trinn 5–10
    sent = []
    load._send = lambda title, *a, **k: sent.append(title)
    freezer.move_to("2026-12-01 12:15:00+01:00")
    for day, peak in (("2026-12-01", 7.5), ("2026-12-02", 7.0)):
        load.daily_peaks[day] = peak
        load._check_tariff(dt_util.utcnow())
        freezer.tick(86400)
    # Snittet steg fra 0–2 til 2–5, men aldri over forrige måneds trinn
    assert "📈 Nytt kapasitetstrinn" not in sent
    load.daily_peaks["2026-12-03"] = 30.0  # over 5–10 også med tre døgn
    load._check_tariff(dt_util.utcnow())
    assert "📈 Nytt kapasitetstrinn" in sent


def test_auto_cap_limits_last_month_target():
    status = evaluate({}, 0, "2026-12-01", TIERS, PRICES, last_month_tier=3, auto_cap=1)
    assert status.target_tier == 1
    assert status.hour_allows == pytest.approx(5, abs=0.01)
    # Taket kan ikke gå under dagens trinn
    peaks = {"2026-12-01": 12, "2026-12-02": 12}
    status = evaluate(
        peaks, 0, "2026-12-03", TIERS, PRICES, last_month_tier=3, auto_cap=0
    )
    assert status.target_tier == status.tier == 2


def test_tariff_likely_tier_early_month():
    status = evaluate({}, 3.2, "2026-12-01", TIERS, PRICES)
    assert status.label == "0–2 kWh"  # så langt: 3,2 / 3
    assert status.likely_label == "2–5 kWh"
    assert status.likely_average == pytest.approx(3.2)
    peaks = {"2026-12-01": 3, "2026-12-02": 3, "2026-12-03": 3}
    status = evaluate(peaks, 0, "2026-12-04", TIERS, PRICES)
    assert status.likely_tier == status.tier


async def test_forecast_from_controller(hass, full_entry, freezer):
    c = full_entry.runtime_data
    freezer.move_to("2026-12-10 09:30:00+01:00")
    tz = dt_util.get_default_time_zone()
    log = {}
    for n in range(1, 15):
        day = datetime(2026, 12, 10, tzinfo=tz) - timedelta(days=n)
        for h in range(24):
            start = day.replace(hour=h)
            log[dt_util.as_utc(start).isoformat()] = {
                "house": 4.0 if h == 17 else 1.0,
                "price": 1.0,
            }
    c.cost.hourly = log
    c.cost.months["2026-12"] = {
        "kwh": 240.0,
        "norges": 240.0,
        "spot": 0.0,
        "norges_s": 0.0,
        "actual": 240.0,
    }
    c.load.daily_peaks = {f"2026-12-{d:02d}": 4.0 for d in range(1, 10)}
    f = c.forecast()
    assert f["tier"]["label"] == "2–5 kWh"
    assert f["day"]["peak_hour"] == 17
    assert f["energy"]["kwh"] == pytest.approx(240 + 22 * 27 - 9.5 * 1.0, abs=3)
    assert f["bill"]["expected"] > f["energy"]["cost"]


async def test_workdays_from_workday_service(hass, full_entry, freezer):
    from homeassistant.core import SupportsResponse

    freezer.move_to("2026-12-20 12:00:00+01:00")
    calls = []

    async def check(call):
        day = call.data["check_date"]
        calls.append(day)
        holiday = str(day) in ("2026-12-25", "2026-12-26")
        workday = not holiday and dt_util.parse_date(str(day)).weekday() < 5
        return {"binary_sensor.arbeidsdag": {"workday": workday}}

    hass.services.async_register(
        "workday", "check_date", check, supports_response=SupportsResponse.ONLY
    )
    c = full_entry.runtime_data
    await c.async_refresh_workdays()
    assert len(calls) == 72
    assert c.workdays[datetime(2026, 12, 25).date()] is False  # fredag, 1. juledag
    assert c.workdays[datetime(2026, 12, 24).date()] is True


def test_forecast_uses_workdays_for_holidays():
    from custom_components.effektstyring.forecast import _workday

    christmas = datetime(2026, 12, 25).date()
    assert _workday(christmas) is True
    assert _workday(christmas, {christmas: False}) is False


async def test_fire_alarm_stops_charger_and_water(hass, full_entry, easee, freezer):
    c = full_entry.runtime_data
    await tick(hass, freezer, 10, 3000, 7000)
    await hass.services.async_call(
        "input_boolean",
        "turn_on",
        {"entity_id": "input_boolean.bereder"},
        blocking=True,
    )
    assert state(hass, "input_boolean.bereder") == "on"
    c.data["smoke_sensors"] = ["binary_sensor.royk"]
    hass.states.async_set("binary_sensor.royk", "on", {"device_class": "smoke"})
    for _ in range(3):
        await tick(hass, freezer, 30, 3000, 7000)
    assert c.fire
    assert easee[-1]["current_p1"] == 0
    assert state(hass, "input_boolean.bereder") == "off"
    assert c.load.reason == "fire"
    assert any("Brannalarm" in m.get("tittel", "") for m in full_entry.messages)


async def test_top_consumers_text(hass, full_entry):
    c = full_entry.runtime_data
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.lader_effekt", "7400", {"unit_of_measurement": "W"})
    assert c.top_text().startswith("billader 7,4 kW, bereder 2,0 kW")
    assert c.top_text(("charger",)).startswith("bereder 2,0 kW")


def test_cost_total_counter():
    from custom_components.effektstyring.cost import CostTracker

    t = CostTracker()
    now = dt_util.utcnow()
    t.add(now, 2.0, None, 1.0, 5000)
    assert t.total_cost == pytest.approx(2.0)
    restored = CostTracker()
    restored.restore(t.as_dict())
    assert restored.total_cost == pytest.approx(2.0)


async def _smart(hass, full_entry):
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "water_mode": "smart"}
    )
    await hass.async_block_till_done()
    return full_entry.runtime_data.load.water


async def test_water_block_extends_until_thermostat_cuts(
    hass, full_entry, calls, freezer
):
    water = await _smart(hass, full_entry)
    freezer.move_to("2026-12-03 01:00:00+01:00")
    hass.states.async_set("input_boolean.bereder", "off")
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    await tick(hass, freezer)
    freezer.move_to("2026-12-03 01:30:05+01:00")
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "on"
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    # Varmer hele blokken (til 06:00) og 40 min til
    for _ in range(4 * 60 + 30):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "extending"
    for _ in range(40):
        await tick(hass, freezer, 60)
    hass.states.async_set("sensor.bereder_w", "5", {"unit_of_measurement": "W"})
    for _ in range(5):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"
    # Lærer hele tiden den trengte: ca. 5 t 10 min
    assert abs(water.needs["night"][-1] - (5 * 3600 + 600)) < 300


async def test_water_check_rounds_learn_interval(hass, full_entry, calls, freezer):
    water = await _smart(hass, full_entry)
    freezer.move_to("2026-12-03 23:00:00+01:00")
    hass.states.async_set("input_boolean.bereder", "off")
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    await tick(hass, freezer)
    water.next_check = dt_util.utcnow()
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "on"
    assert state(hass, f"sensor.{P}_bereder_status") == "checking"
    # Trekker ikke strøm: var full, sjekker sjeldnere
    for _ in range(6):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"
    assert water.check_interval == pytest.approx(3 * 1.4)
    assert water.checks[-1]["needed"] is False
    # Neste sjekk: trenger varme i 20 min, så oftere
    freezer.tick(timedelta(minutes=6))
    water.next_check = dt_util.utcnow()
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "on"
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    for _ in range(20):
        await tick(hass, freezer, 60)
    assert state(hass, f"sensor.{P}_bereder_status") == "checking"
    hass.states.async_set("sensor.bereder_w", "5", {"unit_of_measurement": "W"})
    for _ in range(5):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"
    assert water.checks[-1]["needed"] is True
    assert water.check_interval == pytest.approx(round(4.2 * 0.7, 2))


async def test_new_sensors_and_stale_check(hass, full_entry, freezer):
    c = full_entry.runtime_data
    load = c.load
    # God tid for strøm og prognosesensorene finnes
    assert hass.states.get("binary_sensor.effektstyring_god_tid_for_strom") is not None
    assert hass.states.get(f"sensor.{P}_ligger_an_til_trinn") is not None
    assert hass.states.get(f"sensor.{P}_stromregning_prognose") is not None
    good, info = c.good_time()
    assert "room_kwh" in info
    # Sensorer som tier: bare med bryteren på
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "stale_check": True}
    )
    await hass.async_block_till_done()
    c = full_entry.runtime_data
    load = c.load
    heater = next(iter(c.heaters.values()))
    heater.temp_sensor = "sensor.stille_temp"
    hass.states.async_set("sensor.stille_temp", "20.1")
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=5))
    load.health._started = dt_util.utcnow() - timedelta(hours=8)
    new, _ = load.health.check()
    assert "sensor.stille_temp" not in [m.entity_id for m in new]
    freezer.tick(timedelta(hours=2))
    new, _ = load.health.check()
    found = [m for m in new if m.entity_id == "sensor.stille_temp"]
    assert found and "har ikke svart siden" in found[0].role
    hass.states.async_set("sensor.stille_temp", "20.2")
    _, back = load.health.check()
    assert "sensor.stille_temp" in back


async def test_water_learned_schedule(hass, full_entry, calls, freezer):
    from homeassistant.util import dt as dt_util

    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "water_mode": "learned"}
    )
    await hass.async_block_till_done()
    water = full_entry.runtime_data.load.water
    water.needs["night"] = [3600.0]
    water.needs["morning"] = [1200.0]
    # Onsdag kl. 21: av-perioden før kl. 22 (5 t fra start)
    freezer.move_to("2026-12-02 21:00:05+01:00")
    hass.states.async_set("input_boolean.bereder", "on")
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    water._plan_at = None
    water._last_switch = None
    water.next_check = dt_util.utcnow() - timedelta(minutes=1)
    water.last_ok = dt_util.utcnow() - timedelta(hours=6)
    for _ in range(3):
        await tick(hass, freezer, 60)
    assert water.evening_window(dt_util.utcnow())
    assert state(hass, "input_boolean.bereder") == "off"  # ingen sjekk i av-tiden
    night = [dt_util_local(dt_util_parse(x)) for x in water.plan["night"]]
    assert (night[0].hour, night[0].minute) == (22, 0)
    morning = [dt_util_local(dt_util_parse(x)) for x in water.plan["morning"]]
    assert (morning[1].hour, morning[1].minute) == (6, 0)
    assert morning[1] - morning[0] == timedelta(minutes=35)
    # Kl. 22: på til den er mettet (10 min), så av
    freezer.move_to("2026-12-02 22:00:05+01:00")
    await tick(hass, freezer)
    assert state(hass, "input_boolean.bereder") == "on"
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    for _ in range(10):
        await tick(hass, freezer, 60)
    hass.states.async_set("sensor.bereder_w", "3", {"unit_of_measurement": "W"})
    for _ in range(5):
        await tick(hass, freezer, 60)
    assert state(hass, "input_boolean.bereder") == "off"
    # Varmet bare 10 min kl. 22: kan stå av lenger neste kveld
    assert water.evening_off == 5.5
    # Ingen ny nattblokk etter at den ble mettet, men påfyllingen står
    freezer.move_to("2026-12-02 23:30:00+01:00")
    water._plan_at = None
    await tick(hass, freezer)
    assert "night" not in water.plan and "morning" in water.plan
    # Om dagen sjekkes den også i travle timer, ikke i av-perioden før 22
    thursday = dt_util.parse_datetime("2026-12-03T15:00:00+01:00")
    assert not water._quiet_hour(thursday)
    evening = dt_util.parse_datetime("2026-12-03T17:00:00+01:00")
    assert water._quiet_hour(evening) and not water._quiet_due(evening, 9000, 2000)
    # Varmet lenge kl. 22: kortere av-periode
    water._learn_evening(
        thursday, 5400, dt_util.parse_datetime("2026-12-03T22:00:30+01:00")
    )
    assert water.evening_off == 5.0
    data = water.as_dict()
    water.evening_off = 2.0
    water.restore(data)
    assert water.evening_off == 5.0


async def test_try_lower_tier_at_month_start(hass, full_entry, freezer, monkeypatch):
    load = full_entry.runtime_data.load
    freezer.move_to("2026-12-01 12:00:05+01:00")
    load.daily_peaks = {"2026-11-28": 6.0, "2026-11-29": 6.4, "2026-11-30": 5.9}
    now = dt_util.utcnow()
    assert load.last_month_tier(now) == 2  # 6,1 kWh: 5–10
    assert load.start_tier(now) == 2  # av som standard
    original = load.option
    monkeypatch.setattr(
        load, "option", lambda key: True if key == "auto_try_lower" else original(key)
    )
    assert load.start_tier(now) == 1  # nær 5: prøv 2–5
    # Langt over grensen: blir i trinnet
    load.daily_peaks = {"2026-11-28": 8.0, "2026-11-29": 9.0, "2026-11-30": 7.0}
    assert load.start_tier(now) == 2


# ------------------------------------------------------------------ brann og TTS-soner


def _tts_entry(hass, **options):
    """TTS-soner er lastet med disse innstillingene."""
    from homeassistant.config_entries import ConfigEntryState

    entry = MockConfigEntry(
        domain="tts_soner",
        title="TTS-soner",
        state=ConfigEntryState.LOADED,
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


async def test_fire_alarm_comes_from_tts_soner(hass, full_entry, easee, freezer):
    c = full_entry.runtime_data
    _tts_entry(hass, brann_sensorer=["binary_sensor.royk_kjeller"])
    hass.states.async_set("binary_sensor.royk_kjeller", "off")
    await tick(hass, freezer, 60, 3000, 7000)  # neste runde følger røykvarsleren
    assert "binary_sensor.royk_kjeller" in c.smoke_sensors
    full_entry.messages.clear()
    hass.states.async_set("binary_sensor.royk_kjeller", "on", {"device_class": "smoke"})
    await hass.async_block_till_done()
    for _ in range(3):
        await tick(hass, freezer, 30, 3000, 7000)
    assert c.fire
    assert easee[-1]["current_p1"] == 0
    # Selve alarmen kommer fra TTS-soner: her bare en stille info om utkoblingen
    titles = [m["tittel"] for m in full_entry.messages]
    assert "🔥 Brannalarm" not in titles
    cut = next(m for m in full_entry.messages if "Strømmen koblet ut" in m["tittel"])
    assert cut["prioritet"] == "info"
    assert cut["varsle_tts"] is False and cut["tale"] is False
    assert "kvittering" not in cut


@pytest.mark.parametrize("in_tts", [True, False])
async def test_smoke_detector_missing_is_left_to_the_device_watch(
    hass, full_entry, freezer, in_tts
):
    c = full_entry.runtime_data
    load = c.load
    c.data["smoke_sensors"] = ["binary_sensor.royk"]
    _tts_entry(
        hass, ev_pa=True, brann_sensorer=["binary_sensor.royk"] if in_tts else []
    )
    load.health._started = dt_util.utcnow() - timedelta(hours=1)
    hass.states.async_set("binary_sensor.royk", "unavailable")
    full_entry.messages.clear()
    for _ in range(6):
        await tick(hass, freezer, 60)
    told = [m for m in full_entry.messages if "Sensor mangler" in m["tittel"]]
    if in_tts:
        # Enhetsvakten i TTS-soner melder den: ingenting herfra
        assert state(hass, f"binary_sensor.{P}_sensoralarm") == "off"
        assert not told
    else:
        # Ikke valgt i TTS-soner: ingen andre sier fra, så varselet må gå ut
        assert state(hass, f"binary_sensor.{P}_sensoralarm") == "on"
        assert len(told) == 1 and "binary_sensor.royk" in told[0]["message"]


async def test_speakers_get_only_the_title(hass, full_entry):
    load = full_entry.runtime_data.load
    full_entry.messages.clear()
    load._send("⚠️ Timen gir nytt trinn", "Lang forklaring. " * 20)
    load._send("🚨 Sikring truet", "56 A.")
    await hass.async_block_till_done()
    long, short = full_entry.messages
    assert long["tts_melding"] == "Timen gir nytt trinn"
    # Tall og detaljer står på telefonen, ikke i talen
    assert short["tts_melding"] == "Sikring truet"
    assert short["message"] == "56 A."
    assert "tale" not in short  # uten brannalarm i TTS-soner: som før


# ------------------------------------------------------------------ varmepumpens varsler


async def _at(hass, freezer, when):
    freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _pump(hass, state="heat", **attrs):
    old = hass.states.get("climate.vp")
    hass.states.async_set("climate.vp", state, {**old.attributes, **attrs})


def _sent(entry, text):
    return [m for m in entry.messages if text in m["tittel"]]


async def test_comfort_tells_when_plan_sets_temperature(hass, full_entry, freezer):
    await _at(hass, freezer, "2026-12-03 04:59:00+01:00")
    _pump(hass, temperature=20, current_temperature=21.5)
    await hass.async_block_till_done()
    await _at(hass, freezer, "2026-12-03 04:59:30+01:00")
    full_entry.messages.clear()
    await _at(hass, freezer, "2026-12-03 05:00:00.6+01:00")
    (message,) = _sent(full_entry, "satt til 22°")
    assert message["prioritet"] == "info"
    assert message["varsle_tts"] is False
    assert "fra 20° til 22°" in message["message"]
    assert "21,5°" in message["message"]
    # Vår egen endring meldes ikke som andres
    await _at(hass, freezer, "2026-12-03 05:01:00+01:00")
    assert not _sent(full_entry, "utenom")


async def test_comfort_tells_when_others_change(hass, full_entry, freezer):
    from homeassistant.core import Context

    await _at(hass, freezer, "2026-12-03 05:00:00.6+01:00")
    full_entry.messages.clear()
    old = hass.states.get("climate.vp")
    for temp in (23, 24, 25):
        hass.states.async_set(
            "climate.vp",
            "heat",
            {**old.attributes, "temperature": temp},
            context=Context(user_id="bruker"),
        )
        await hass.async_block_till_done()
    assert not _sent(full_entry, "utenom")
    await _at(hass, freezer, "2026-12-03 05:00:15+01:00")
    (message,) = _sent(full_entry, "utenom")  # flere trykk, ett varsel
    assert "manuelt fra 22° til 25°" in message["message"]
    # Tilbake til planen: ikke noe å melde
    full_entry.messages.clear()
    _pump(hass, temperature=22)
    await hass.async_block_till_done()
    await _at(hass, freezer, "2026-12-03 05:00:40+01:00")
    assert not _sent(full_entry, "utenom")


async def test_pump_that_does_not_heat(hass, full_entry, freezer):
    await _at(hass, freezer, "2026-12-03 04:59:00+01:00")
    _pump(hass, temperature=20, current_temperature=19.5)
    await _at(hass, freezer, "2026-12-03 05:00:00.6+01:00")
    for minute in range(1, 20):
        await _at(hass, freezer, f"2026-12-03 05:{minute:02}:30+01:00")
    assert not _sent(full_entry, "varmer ikke")
    for minute in range(20, 60):
        await _at(hass, freezer, f"2026-12-03 05:{minute:02}:30+01:00")
    (message,) = _sent(full_entry, "varmer ikke")  # bare én gang
    assert message["prioritet"] == "advarsel"
    assert "22°" in message["message"] and "19,5°" in message["message"]
    _pump(hass, current_temperature=20)
    await _at(hass, freezer, "2026-12-03 06:01:30+01:00")
    assert len(_sent(full_entry, "varmer igjen")) == 1


async def test_pump_that_heats_normally(hass, full_entry, freezer):
    await _at(hass, freezer, "2026-12-03 04:59:00+01:00")
    _pump(hass, temperature=20, current_temperature=19.5)
    await _at(hass, freezer, "2026-12-03 05:00:00.6+01:00")
    for minute in range(1, 60):
        _pump(hass, current_temperature=round(min(19.5 + minute * 0.08, 22.3), 1))
        await _at(hass, freezer, f"2026-12-03 05:{minute:02}:30+01:00")
    assert not _sent(full_entry, "varmer ikke")


async def test_pump_goes_cold_between_points(hass, full_entry, freezer):
    await _at(hass, freezer, "2026-12-03 18:00:00+01:00")
    full_entry.messages.clear()
    _pump(hass, temperature=22, current_temperature=21.5)
    for minute in range(1, 44):
        await _at(hass, freezer, f"2026-12-03 18:{minute:02}:30+01:00")
    assert not _sent(full_entry, "varmer ikke")
    for minute in range(44, 50):
        await _at(hass, freezer, f"2026-12-03 18:{minute:02}:30+01:00")
    assert len(_sent(full_entry, "varmer ikke")) == 1
    # Av i Home Assistant er ikke en feil
    _pump(hass, state="off")
    full_entry.messages.clear()
    for minute in range(0, 50):
        await _at(hass, freezer, f"2026-12-03 19:{minute:02}:30+01:00")
    assert not _sent(full_entry, "varmer")
