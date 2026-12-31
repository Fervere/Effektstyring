"""Lager mat: bil, bereder og ovner viker for komfyren, men bare når det trengs."""

from datetime import timedelta

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.effektstyring.cooking import COOKING_RESERVE_W
from custom_components.effektstyring.cooking_stats import summary_line

from .conftest import set_heater
from .test_extras import full_entry, tick  # noqa: F401 - fikstur
from .test_groups import turn
from .test_load import amps, load_entry, state, wait  # noqa: F401 - fikstur

P = "effektstyring"
SWITCH = f"switch.{P}_lager_mat"
MINUTES = f"number.{P}_lager_mat_tid"
WATER = "input_boolean.bereder"
STUE, KJOKKEN, GANG = "climate.stue", "climate.kjokken", "climate.gang"
LOW, HIGH = 3000, 10000  # huset uten bil: rolig, og med komfyren på


async def set_minutes(hass, value):
    await hass.services.async_call(
        "number", "set_value", {"entity_id": MINUTES, "value": value}, blocking=True
    )
    await hass.async_block_till_done()


async def run(hass, freezer, minutes, base=LOW, car=0):
    """La tiden gå med målinger hvert 10. sekund."""
    for _ in range(round(minutes * 6)):
        await tick(hass, freezer, 10, base, car)


def attr(hass, name):
    return hass.states.get(SWITCH).attributes[name]


async def warm_up(hass, freezer):
    """Berederen varmer og har stått på over minstetiden; ovnene er litt under."""
    hass.states.async_set("sensor.bereder_w", "1950", {"unit_of_measurement": "W"})
    for entity_id in (STUE, KJOKKEN):
        set_heater(hass, entity_id, "heat", current=20.8)
    await run(hass, freezer, 6)
    assert state(hass, WATER) == "on"


async def test_nothing_is_turned_off_when_there_is_room(
    hass,
    full_entry,  # noqa: F811
    easee,
    freezer,
):
    await warm_up(hass, freezer)
    before = amps(easee)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 15)
    assert state(hass, SWITCH) == "on"
    assert state(hass, WATER) == "on"
    assert state(hass, STUE) == state(hass, KJOKKEN) == "heat"
    assert attr(hass, "paused") == []
    # Bilen lader videre, men lar plassen til komfyren stå
    assert 0 < amps(easee) <= before - COOKING_RESERVE_W / 230 + 2


async def test_makes_room_when_the_stove_is_on(hass, full_entry, easee, freezer):  # noqa: F811
    await warm_up(hass, freezer)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 2)
    await run(hass, freezer, 1.5, HIGH)
    assert amps(easee) == 0
    assert state(hass, f"sensor.{P}_ladestatus") == "cooking"
    # Berederen varmer, men skal ikke vente på termostaten
    assert state(hass, WATER) == "off"
    assert state(hass, f"sensor.{P}_bereder_status") == "cooking"
    assert state(hass, STUE) == state(hass, KJOKKEN) == "off"
    assert attr(hass, "paused") == ["charger", "water", KJOKKEN, STUE]


async def test_heaters_step_down_one_by_one(hass, full_entry, freezer):  # noqa: F811
    """Ovnene trappes ned: den kaldeste beholder plassen når det er plass til én."""
    c = full_entry.runtime_data
    await turn(hass, f"switch.{P}_automatikk_bereder", False)
    for entity_id in (STUE, KJOKKEN):
        c.heaters[entity_id].learned_power = 1000
    set_heater(hass, STUE, "heat", current=20.2)
    set_heater(hass, KJOKKEN, "heat", current=20.8)
    await run(hass, freezer, 6)
    await turn(hass, SWITCH, True)
    # 10350 - 3000 i reserve - 5800 til resten av huset = plass til én på 1000 W
    for _ in range(18):
        on = [e for e in (STUE, KJOKKEN, GANG) if state(hass, e) == "heat"]
        await tick(hass, freezer, 10, 5800 + 1000 * len(on))
    assert state(hass, STUE) == "heat"
    assert state(hass, KJOKKEN) == "off"
    assert attr(hass, "paused")[-1] == KJOKKEN
    assert STUE not in attr(hass, "paused")


async def test_does_not_follow_the_oven_thermostat(
    hass,
    full_entry,  # noqa: F811
    calls,
    freezer,
):
    """Stekeovnen går av og på: ovnene og berederen gjør det ikke."""
    await warm_up(hass, freezer)
    for entity_id in (STUE, KJOKKEN):
        set_heater(hass, entity_id, "heat", current=20.2)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 2, HIGH)
    assert state(hass, STUE) == state(hass, WATER) == "off"
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    calls.clear()
    for _ in range(3):
        await run(hass, freezer, 6, LOW)
        await run(hass, freezer, 3, HIGH)
    assert [c for c in calls if "turn_on" in c[0]] == []
    # Komfyren er av en stund: alt kommer tilbake selv om tiden ikke er ute
    await run(hass, freezer, 18, LOW)
    assert state(hass, SWITCH) == "on"
    assert state(hass, STUE) == state(hass, KJOKKEN) == "heat"
    assert state(hass, WATER) == "on"
    assert attr(hass, "paused") == []


async def test_short_spike_when_a_load_switches_off_is_ignored(
    hass,
    full_entry,  # noqa: F811
    freezer,
):
    """Husets måler henger etter lasten som slo seg av: det er ikke komfyren."""
    await warm_up(hass, freezer)
    cooking = full_entry.runtime_data.cooking
    before = max(v for _, v in cooking._peaks)
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    await run(hass, freezer, 1 / 6, LOW)
    await run(hass, freezer, 1, LOW - 1950)
    assert max(v for _, v in cooking._peaks) == before


async def test_everything_comes_back_when_time_is_up(
    hass,
    full_entry,  # noqa: F811
    easee,
    freezer,
):
    await warm_up(hass, freezer)
    await set_minutes(hass, 15)
    set_heater(hass, STUE, "heat", current=20.2)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 14, HIGH)
    assert state(hass, SWITCH) == "on"
    assert state(hass, STUE) == state(hass, WATER) == "off"
    await run(hass, freezer, 8, LOW)
    assert state(hass, SWITCH) == "off"
    assert attr(hass, "until") is None
    assert attr(hass, "paused") == []
    assert amps(easee) > 0
    assert state(hass, WATER) == "on"
    assert state(hass, STUE) == "heat"


async def test_can_be_ended_early(hass, full_entry, easee, freezer):  # noqa: F811
    await warm_up(hass, freezer)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 3, HIGH)
    assert amps(easee) == 0
    await turn(hass, SWITCH, False)
    assert state(hass, SWITCH) == "off"
    await run(hass, freezer, 7, LOW)
    assert amps(easee) > 0
    assert state(hass, WATER) == "on"


async def test_time_can_be_changed_while_running(hass, full_entry, freezer):  # noqa: F811
    assert state(hass, MINUTES) == "60.0"
    start = dt_util.utcnow()
    await turn(hass, SWITCH, True)
    assert attr(hass, "until") == start + timedelta(minutes=60)
    await run(hass, freezer, 20)
    await set_minutes(hass, 90)
    assert attr(hass, "until") == start + timedelta(minutes=90)
    await run(hass, freezer, 45)
    assert state(hass, SWITCH) == "on"
    # Kortere enn det som alt er gått: ferdig nå
    await set_minutes(hass, 30)
    assert state(hass, SWITCH) == "off"
    # Andre innstillinger rører ikke tiden
    await turn(hass, SWITCH, True)
    end = attr(hass, "until")
    await turn(hass, f"switch.{P}_komfortplan", False)
    assert attr(hass, "until") == end


async def test_cold_room_is_heated_and_stays_on(hass, full_entry, freezer):  # noqa: F811
    await warm_up(hass, freezer)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 7, HIGH)
    assert state(hass, STUE) == "off"
    set_heater(hass, STUE, "off", current=18.8)  # 2,2° under
    await run(hass, freezer, 6, HIGH)  # minst 10 min av først
    assert state(hass, STUE) == "heat"
    # Litt varmere: ikke av og på mens komfyren er på
    set_heater(hass, STUE, "heat", current=19.5)
    set_heater(hass, KJOKKEN, "off", current=19.2)
    await run(hass, freezer, 10, HIGH)
    assert state(hass, STUE) == "heat"
    assert state(hass, KJOKKEN) == "off"


async def test_sleeping_room_is_left_alone(hass, full_entry, freezer):  # noqa: F811
    await warm_up(hass, freezer)
    hass.states.async_set("switch.baby_sover", "on")
    hass.config_entries.async_update_entry(
        full_entry,
        options={
            **full_entry.options,
            "sleep_heaters": [STUE],
            "sleep_entities": ["switch.baby_sover"],
        },
    )
    await hass.async_block_till_done()
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 5, HIGH)
    assert state(hass, STUE) == "heat"
    assert state(hass, KJOKKEN) == "off"


async def test_always_on_heater_is_left_alone(hass, full_entry, freezer):  # noqa: F811
    await warm_up(hass, freezer)
    await full_entry.runtime_data.async_set_mode(STUE, "on")
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 5, HIGH)
    assert state(hass, STUE) == "heat"
    assert state(hass, KJOKKEN) == "off"


async def test_unknown_usage_turns_nothing_off(hass, full_entry, freezer):  # noqa: F811
    """Måleren svarer ikke: ovnene styres som vanlig, ikke av for sikkerhets skyld."""
    await warm_up(hass, freezer)
    await turn(hass, SWITCH, True)
    for entity_id in ("sensor.hus", "sensor.l1"):
        hass.states.async_set(entity_id, "unavailable")
    for _ in range(20):
        freezer.tick(timedelta(seconds=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert full_entry.runtime_data.cooking.room is None
    assert state(hass, STUE) == state(hass, KJOKKEN) == "heat"


async def test_survives_restart(hass, full_entry, freezer):  # noqa: F811
    await warm_up(hass, freezer)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 5, HIGH)
    end = attr(hass, "until")
    assert await hass.config_entries.async_reload(full_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, SWITCH) == "on"
    assert attr(hass, "until") == end
    await run(hass, freezer, 6, HIGH)
    assert state(hass, WATER) == state(hass, STUE) == "off"
    # Gikk ut mens Home Assistant var nede: ikke på igjen
    assert await hass.config_entries.async_unload(full_entry.entry_id)
    freezer.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    assert await hass.config_entries.async_setup(full_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, SWITCH) == "off"


async def test_untouched_without_automation(hass, full_entry, freezer):  # noqa: F811
    await warm_up(hass, freezer)
    await turn(hass, f"switch.{P}_automatikk_bereder", False)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 7, HIGH)
    assert state(hass, WATER) == "on"
    assert "water" not in attr(hass, "paused")
    assert state(hass, STUE) == "off"


async def test_load_shedding_does_not_turn_waiting_heaters_on(
    hass,
    load_entry,  # noqa: F811
    calls,
    freezer,
):
    hass.states.async_set("sensor.lader_status", "disconnected")
    set_heater(hass, STUE, "heat", current=20.0)
    await wait(hass, freezer, 20, 11000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    assert state(hass, STUE) == "off"
    await turn(hass, SWITCH, True)
    calls.clear()
    # Plass nok for laststyringen, men ikke ved siden av komfyren
    await wait(hass, freezer, 32 * 60, 7500)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    assert ("turn_on", STUE) not in calls
    await turn(hass, SWITCH, False)
    await wait(hass, freezer, 180, 1000)
    assert state(hass, STUE) == "heat"


async def test_not_during_fire(hass, full_entry):  # noqa: F811
    full_entry.runtime_data.fire = True
    with pytest.raises(HomeAssistantError):
        await turn(hass, SWITCH, True)
    full_entry.runtime_data.fire = False


# ---------------------------------------------------------------- måling av komfyren

STOVE = f"sensor.{P}_komfyr_effekt"


def watts(hass, entity_id, value):
    hass.states.async_set(
        entity_id, str(value), {"unit_of_measurement": "W", "device_class": "power"}
    )


async def reconfigure(hass, entry, **data):
    hass.config_entries.async_update_entry(entry, data={**entry.data, **data})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_no_stove_sensor_until_it_is_chosen(hass, full_entry):  # noqa: F811
    assert hass.states.get(STOVE) is None
    assert full_entry.runtime_data.stove_power is None


async def test_stove_from_sensors(hass, full_entry, freezer):  # noqa: F811
    watts(hass, "sensor.platetopp", 2400)
    watts(hass, "sensor.stekeovn", 1600)
    await reconfigure(
        hass,
        full_entry,
        stove_power=["sensor.platetopp", "sensor.stekeovn"],
        consumers=["sensor.stekeovn"],
    )
    await tick(hass, freezer, 10, 8000)
    assert float(state(hass, STOVE)) == 4000
    # Samlet som «Komfyr», og bare talt én gang
    c = full_entry.runtime_data
    groups = {g["name"]: g["w"] for g in c.power_now()["groups"]}
    assert groups["Komfyr"] == 4000
    assert ("platetopp", 2400) in c.top_consumers()
    # Én av dem svarer ikke: det som er kjent. Ingen svarer: ukjent, ikke 0
    # (og med en gang, uten å vente på husets måler)
    hass.states.async_set("sensor.stekeovn", "unavailable")
    await hass.async_block_till_done()
    assert float(state(hass, STOVE)) == 2400
    hass.states.async_set("sensor.platetopp", "unavailable")
    await hass.async_block_till_done()
    assert state(hass, STOVE) == "unknown"


async def test_stove_from_device(hass, full_entry, freezer):  # noqa: F811
    """Enhet med effekt per fase og samlet: summen brukes, ikke alt lagt sammen."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=full_entry.entry_id,
        identifiers={("test", "komfyr")},
        name="Komfyr kjøkken",
    )
    registry = er.async_get(hass)
    for name, value, kind in (
        ("fase_1", 1500, "power"),
        ("fase_2", 1500, "power"),
        ("samlet", 3000, "power"),
        ("temperatur", 9000, "temperature"),
    ):
        entity = registry.async_get_or_create(
            "sensor",
            "test",
            name,
            suggested_object_id=f"komfyr_{name}",
            device_id=device.id,
            original_device_class=kind,
        )
        watts(hass, entity.entity_id, value)
    await reconfigure(hass, full_entry, stove_devices=[device.id])
    await tick(hass, freezer, 10, 8000)
    assert float(state(hass, STOVE)) == 3000
    c = full_entry.runtime_data
    assert c.stove_sources() == {device.id: ("sensor.komfyr_samlet", "Komfyr kjøkken")}
    # Enheten og en av sensorene valgt: ikke dobbelt
    await reconfigure(hass, full_entry, stove_power=["sensor.komfyr_samlet"])
    assert full_entry.runtime_data.stove_power == 3000
    # Enheten er slettet: ukjent, uten feil
    await reconfigure(hass, full_entry, stove_power=[], stove_devices=["borte"])
    assert state(hass, STOVE) == "unknown"


# ---------------------------------------------------------------- automatisk start

AUTO = f"switch.{P}_lager_mat_automatisk"


@pytest.fixture
async def stove_entry(hass, full_entry, easee, freezer):  # noqa: F811
    """Komfyren måles og får starte «Lager mat» selv."""
    watts(hass, "sensor.komfyr", 0)
    await reconfigure(hass, full_entry, stove_power=["sensor.komfyr"])
    assert state(hass, AUTO) == "off"
    await turn(hass, AUTO, True)
    await run(hass, freezer, 1)
    return full_entry


async def test_no_auto_switch_without_a_stove(hass, full_entry):  # noqa: F811
    assert hass.states.get(AUTO) is None


async def test_stove_starts_nothing_unless_enabled(hass, stove_entry, freezer):
    await turn(hass, AUTO, False)
    watts(hass, "sensor.komfyr", 3000)
    await run(hass, freezer, 5)
    assert state(hass, SWITCH) == "off"


async def test_stove_starts_and_ends_it(hass, stove_entry, freezer):
    # Hvilestrøm, og et kort blaff: ingenting
    watts(hass, "sensor.komfyr", 40)
    await run(hass, freezer, 3)
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 1 / 6)
    watts(hass, "sensor.komfyr", 0)
    await run(hass, freezer, 1)
    assert state(hass, SWITCH) == "off"
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 1)
    assert state(hass, SWITCH) == "on"
    assert attr(hass, "automatic") is True
    assert attr(hass, "until") is None
    # Lenger enn valgt tid, med en termostat som slår av og på
    for _ in range(9):
        watts(hass, "sensor.komfyr", 0)
        await run(hass, freezer, 4)
        assert attr(hass, "until") is None
        watts(hass, "sensor.komfyr", 2000)
        await run(hass, freezer, 4)
    assert state(hass, SWITCH) == "on"
    # Av: slutten vises etter litt, og går tilbake hvis komfyren slås på igjen
    watts(hass, "sensor.komfyr", 0)
    await run(hass, freezer, 6)
    left = attr(hass, "until") - dt_util.utcnow()
    assert timedelta(minutes=13) < left < timedelta(minutes=15)
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 1)
    assert attr(hass, "until") is None
    watts(hass, "sensor.komfyr", 0)
    await run(hass, freezer, 19)
    assert state(hass, SWITCH) == "on"
    await run(hass, freezer, 2)
    assert state(hass, SWITCH) == "off"
    assert attr(hass, "automatic") is False


async def test_ended_by_hand_stays_off_until_the_stove_has_been_off(
    hass, stove_entry, freezer
):
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 1)
    await turn(hass, SWITCH, False)
    await run(hass, freezer, 10)
    assert state(hass, SWITCH) == "off"
    # Også etter omstart
    assert await hass.config_entries.async_reload(stove_entry.entry_id)
    await hass.async_block_till_done()
    await run(hass, freezer, 3)
    assert state(hass, SWITCH) == "off"
    watts(hass, "sensor.komfyr", 0)
    await run(hass, freezer, 21)
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 1)
    assert state(hass, SWITCH) == "on"


async def test_chosen_time_does_not_end_it_while_the_stove_is_on(
    hass, stove_entry, freezer
):
    await set_minutes(hass, 15)
    await turn(hass, SWITCH, True)
    assert attr(hass, "automatic") is False
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 16)
    assert state(hass, SWITCH) == "on"
    assert attr(hass, "automatic") is True
    # Tiden på skjermen gjelder ikke nå
    await set_minutes(hass, 30)
    assert attr(hass, "until") is None
    await turn(hass, AUTO, False)
    assert state(hass, SWITCH) == "off"


async def test_automatic_survives_restart_and_lost_meter(hass, stove_entry, freezer):
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 1)
    assert await hass.config_entries.async_reload(stove_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, SWITCH) == "on"
    assert attr(hass, "automatic") is True
    await run(hass, freezer, 5)
    assert state(hass, SWITCH) == "on"
    hass.states.async_set("sensor.komfyr", "unavailable")
    await run(hass, freezer, 21)
    assert state(hass, SWITCH) == "off"


async def test_automatic_has_a_limit(hass, stove_entry, freezer):
    """En måler som henger på samme tall skal ikke holde av plass for alltid."""
    watts(hass, "sensor.komfyr", 2000)
    await run(hass, freezer, 1)
    stove_entry.runtime_data.cooking.started -= timedelta(hours=2, minutes=50)
    await run(hass, freezer, 5)
    assert state(hass, SWITCH) == "on"
    await run(hass, freezer, 8)
    assert state(hass, SWITCH) == "off"


# ---------------------------------------------------------------- statistikk

USES = f"sensor.{P}_lager_mat_siste_7_dager"


async def test_statistics(hass, full_entry, freezer):  # noqa: F811
    stats = full_entry.runtime_data.cooking.stats
    assert state(hass, USES) == "0"
    assert summary_line(stats.week(dt_util.utcnow())) is None
    await warm_up(hass, freezer)
    # Et feiltrykk teller ikke
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 0.5)
    await turn(hass, SWITCH, False)
    assert stats.sessions == []
    # God plass i 10 minutter, så 5 minutter med komfyren på for fullt
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 10)
    await run(hass, freezer, 5, HIGH)
    await turn(hass, SWITCH, False)
    await run(hass, freezer, 12)
    # En gang til, uten at noe må vike
    await turn(hass, SWITCH, True)
    await set_minutes(hass, 30)  # ny tid er ikke en ny gang
    await run(hass, freezer, 20)
    await turn(hass, SWITCH, False)
    await run(hass, freezer, 1.5)
    assert state(hass, USES) == "2"
    week = hass.states.get(USES).attributes["last_7_days"]
    assert week["count"] == 2
    assert week["needed"] == 1
    assert week["automatic"] == 0
    assert week["minutes"] == 35
    assert week["average_minutes"] == 18
    assert week["longest_minutes"] == 20
    assert week["peak_w"] == HIGH
    assert week["stove_kwh"] is None
    for group in ("charger", "water", "heaters"):
        assert 3 <= week[f"{group}_minutes"] <= 5
    last = hass.states.get(USES).attributes["last"]
    assert last["minutes"] == 20 and last["paused"] == []
    # Ukesoppsummeringen
    full_entry.runtime_data.load.send_summary()
    await hass.async_block_till_done()
    text = next(
        m["message"]
        for m in reversed(full_entry.messages)
        if "Ukesoppsummering" in m["tittel"]
    )
    assert "Lager mat: 2 ganger, 35 min. Ventet: bil " in text
    # Eldre enn 7 dager: ute av sensoren, fortsatt i 30 dager
    later = dt_util.utcnow() + timedelta(days=8)
    assert stats.days(later, 7)["count"] == 0
    assert stats.days(later, 30)["count"] == 2


async def test_statistics_with_stove(hass, stove_entry, freezer):
    stats = stove_entry.runtime_data.cooking.stats
    watts(hass, "sensor.komfyr", 3000)
    await run(hass, freezer, 11)
    # Én gang selv om Home Assistant starter på nytt midt i
    assert await hass.config_entries.async_reload(stove_entry.entry_id)
    await hass.async_block_till_done()
    stats = stove_entry.runtime_data.cooking.stats
    await run(hass, freezer, 10)
    watts(hass, "sensor.komfyr", 0)
    await run(hass, freezer, 21)
    week = stats.days(dt_util.utcnow(), 7)
    assert week["count"] == week["automatic"] == 1
    assert 40 <= week["minutes"] <= 42
    assert week["stove_kwh"] == pytest.approx(3.0 * 20 / 60, abs=0.1)
    assert "(1 startet av komfyren)" in summary_line(week)


async def test_statistics_when_time_ran_out_while_down(hass, full_entry, freezer):  # noqa: F811
    await run(hass, freezer, 1)
    await turn(hass, SWITCH, True)
    await run(hass, freezer, 5)
    assert await hass.config_entries.async_unload(full_entry.entry_id)
    freezer.tick(timedelta(hours=5))
    async_fire_time_changed(hass)
    assert await hass.config_entries.async_setup(full_entry.entry_id)
    await hass.async_block_till_done()
    stats = full_entry.runtime_data.cooking.stats
    assert stats.current is None
    assert [s["seconds"] for s in stats.sessions] == [3600]
