"""Tester for ovnene i én liste etter avvik."""

from datetime import timedelta

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.effektstyring.const import DEFAULTS, DOMAIN

from .conftest import set_heater, set_power

H = ["climate.stue", "climate.kjokken", "climate.gang", "climate.bad"]


async def setup_list(hass, calls, data=None, **options):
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
        version=2,
        minor_version=3,
        data={
            "heaters": H,
            "heater_power": {h: f"sensor.{h.split('.')[1]}_w" for h in H},
            **(data or {}),
        },
        options={**DEFAULTS, "list_budget_w": 2000, **options},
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
    assert c.status == "running"
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang"]  # -3°, én om gangen
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang", "climate.stue"]  # -2°
    await step(hass, freezer, entry)
    # Grensen 2000 W er nådd: kjøkkenet (-0,5°) må vente
    assert on(hass) == ["climate.gang", "climate.stue"]
    # Gangen når settpunktet: av etter minste tid, kjøkkenet får plassen
    set_heater(hass, "climate.gang", "heat", current=21.3, target=21.0)
    await step(hass, freezer, entry, seconds=600)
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
    await step(hass, freezer, entry, seconds=600)
    # Stua ut og kjøkkenet inn i samme runde, uten å vente på neste minutt
    assert on(hass) == ["climate.gang", "climate.kjokken"]


async def test_setpoint_mode_does_not_swap(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    set_heater(hass, "climate.kjokken", "off", current=17.0, target=21.0)
    set_heater(hass, "climate.stue", "heat", current=20.6, target=21.0)
    await step(hass, freezer, entry, seconds=600)
    assert on(hass) == ["climate.gang", "climate.stue"]


async def test_list_timeline_and_stats(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    assert hass.states.get("sensor.effektstyring_status").state == "running"
    await step(hass, freezer, entry)
    load = entry.runtime_data.load
    item = load.timeline.as_list()[0]
    assert item["kind"] == "heater_on" and "avvik -3.0°" in item["text"]
    gang = entry.runtime_data.heaters["climate.gang"]
    assert gang.on_today == 1 and gang.extra_today == 1
    # Døgnskifte: tellingen går inn i ukestatistikken
    entry.runtime_data._close_day()
    assert load.stats.current["heater_on"]["climate.gang"] == 1
    assert load.stats.current["extra_on"] == 1
    assert gang.on_today == 0


async def test_manual_rated_power(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    number = "number.effektstyring_gang_merkeeffekt"
    assert float(hass.states.get(number).state) == 0
    await hass.services.async_call(
        "number", "set_value", {"entity_id": number, "value": 1500}, blocking=True
    )
    await hass.async_block_till_done()
    gang = c.heaters["climate.gang"]
    assert gang.max_power == 1500 and gang.learned_power == 1000
    # Gangen (1500 W) + stua (1000 W) får ikke plass i 2000 W
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang"]
    await hass.services.async_call(
        "number", "set_value", {"entity_id": number, "value": 0}, blocking=True
    )
    await hass.async_block_till_done()
    assert gang.max_power == 1000  # lært verdi igjen


def test_switching_flagged_in_summary():
    from custom_components.effektstyring.stats import WeekStats, summary_text

    stats = WeekStats()
    stats.heater_day("climate.gang", 15, 9)
    stats.heater_day("climate.gang", 4, 2)
    assert stats.switching() == ["climate.gang"]
    text = summary_text(stats.current, None, {"climate.gang": "Gang"})
    assert "Gang (15 på ett døgn)" in text
    assert "slått på av styringen: 11 ganger" in text


async def test_fixed_modes(hass, calls, freezer):
    entry = await setup_list(hass, calls, list_fixed_counts=True)
    # Badet (over settpunkt) alltid på, gangen (kaldest) alltid av
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.effektstyring_bad_styring", "option": "on"},
        blocking=True,
    )
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.effektstyring_gang_styring", "option": "off"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert on(hass) == ["climate.bad"]
    assert hass.states.get("select.effektstyring_bad_styring").state == "on"
    # Badet teller i grensen: bare én til (stua, -2°), gangen hoppes over
    for _ in range(3):
        await step(hass, freezer, entry)
    assert on(hass) == ["climate.bad", "climate.stue"]
    # Noen slår på gangen: listen slår den av igjen
    hass.states.async_set(
        "climate.gang", "heat", hass.states.get("climate.gang").attributes
    )
    await step(hass, freezer, entry)
    assert "climate.gang" not in on(hass)
    # Badet slås ikke av selv om det er over settpunktet
    await step(hass, freezer, entry, seconds=400)
    assert "climate.bad" in on(hass)
    # Huskes ved omstart
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.heaters["climate.gang"].mode == "off"
    assert entry.runtime_data.heaters["climate.bad"].mode == "on"
    # Tilbake til auto: badet styres av listen igjen og går av (over settpunkt)
    await entry.runtime_data.async_set_mode("climate.bad", "auto")
    await step(hass, freezer, entry, seconds=400)
    assert "climate.bad" not in on(hass)


async def test_all_on_skips_always_off(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    await c.async_set_mode("climate.gang", "off")
    await c.async_set_group("heaters", False)
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.effektstyring_alle_pa"}, blocking=True
    )
    await hass.async_block_till_done()
    assert on(hass) == ["climate.bad", "climate.kjokken", "climate.stue"]


async def test_min_time_survives_restart(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang"]
    changed = entry.runtime_data.heater_list._changed["climate.gang"]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # Gangen når settpunktet rett etter omstart: står likevel minst 5 min
    set_heater(hass, "climate.gang", "heat", current=21.3, target=21.0)
    await step(hass, freezer, entry)
    assert entry.runtime_data.heater_list._changed["climate.gang"] == changed
    assert "climate.gang" in on(hass)
    await step(hass, freezer, entry, seconds=600)
    assert "climate.gang" not in on(hass)


async def test_always_on_not_counted_by_default(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    await entry.runtime_data.async_set_mode("climate.bad", "on")
    for _ in range(4):
        await step(hass, freezer, entry)
    # Badet teller ikke: like mye plass til de andre som uten det (2000 W)
    assert "climate.bad" in on(hass)
    others = [e for e in on(hass) if e != "climate.bad"]
    assert len(others) == 2


async def test_count_limit_keeps_coldest_n(hass, calls, freezer):
    entry = await setup_list(
        hass, calls, list_limit="count", list_count=1, list_budget_w=99999
    )
    for _ in range(4):
        await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang"]  # bare den kaldeste
    # Begge: antallet er høyt nok, men effekten stopper
    entry2 = entry
    hass.config_entries.async_update_entry(
        entry2,
        options={
            **entry2.options,
            "list_limit": "both",
            "list_count": 3,
            "list_budget_w": 1000,
        },
    )
    await hass.async_block_till_done()
    for _ in range(4):
        await step(hass, freezer, entry2)
    assert len(on(hass)) == 1


async def test_open_door_pauses_heater(hass, calls, freezer):
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    entry = await setup_list(
        hass,
        calls,
        data={"openings": {"climate.gang": ["binary_sensor.dor"]}},
        list_budget_w=3000,
    )
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang"]
    hass.states.async_set("binary_sensor.dor", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    await step(hass, freezer, entry)  # ett minutt: ikke ennå
    assert "climate.gang" in on(hass)
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    c = entry.runtime_data
    assert c.heaters["climate.gang"].paused
    assert "climate.gang" not in on(hass)
    # Listen gir plassen til de neste
    for _ in range(3):
        await step(hass, freezer, entry)
    assert "climate.gang" not in on(hass)
    assert not c.heaters["climate.gang"].alarm
    # Lukket: styres igjen etter 1 minutt (og minste tid av)
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    await hass.async_block_till_done()
    for _ in range(6):
        await step(hass, freezer, entry)
    assert not c.heaters["climate.gang"].paused
    assert "climate.gang" in on(hass)


async def test_stuck_heater_does_not_stall_list(hass, calls, freezer):
    """En ovn som ikke lar seg slå av (dør åpen), stopper ikke resten av listen."""
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    entry = await setup_list(
        hass,
        calls,
        data={"openings": {"climate.bad": ["binary_sensor.dor"]}},
        list_budget_w=3000,
    )
    set_heater(hass, "climate.bad", "heat", current=21.5, target=21.0)

    async def turn_off(call):
        entity_id = call.data["entity_id"]
        if "climate.bad" in entity_id:
            raise HomeAssistantError("Støtter ikke av")
        for e in [entity_id] if isinstance(entity_id, str) else entity_id:
            hass.states.async_set(e, "off", hass.states.get(e).attributes)

    hass.services.async_register("climate", "turn_off", turn_off)
    hass.states.async_set("binary_sensor.dor", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    for _ in range(3):
        await step(hass, freezer, entry)
    assert entry.runtime_data.heaters["climate.bad"].paused
    assert "climate.bad" in on(hass)  # nekter å slå seg av
    for _ in range(3):
        await step(hass, freezer, entry)
    # De kalde ovnene får likevel varme
    assert "climate.gang" in on(hass)
    assert "climate.stue" in on(hass)


async def test_door_log_only_counts_starts(hass, calls, freezer):
    from custom_components.effektstyring.analysis import Inputs, heaters

    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    entry = await setup_list(
        hass,
        calls,
        data={"openings": {"climate.gang": ["binary_sensor.dor"]}},
        list_budget_w=3000,
    )
    c = entry.runtime_data
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "heater_control": {"climate.gang": {"door": "log"}}},
    )
    await hass.async_block_till_done()
    gang = c.heaters["climate.gang"]
    assert gang.door_mode == "log"
    await step(hass, freezer, entry)
    hass.states.async_set("binary_sensor.dor", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    for _ in range(5):
        await step(hass, freezer, entry)
    assert not gang.paused  # styres som vanlig
    assert gang.opened_today == 1
    assert gang.open_seconds_today >= 240
    assert gang.door_related(dt_util.utcnow())
    # Ovnen starter mens døren er åpen
    hass.states.async_set(
        "climate.gang", "off", hass.states.get("climate.gang").attributes
    )
    await hass.async_block_till_done()
    hass.states.async_set(
        "climate.gang", "heat", hass.states.get("climate.gang").attributes
    )
    await hass.async_block_till_done()
    assert gang.door_on_today == 1
    # Lukket: en halvtime etter regnes fortsatt med
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    await hass.async_block_till_done()
    await step(hass, freezer, entry)
    assert gang.last_closed is not None
    assert gang.door_related(dt_util.utcnow())
    freezer.tick(timedelta(minutes=31))
    assert not gang.door_related(dt_util.utcnow())
    # Tipset skiller dør fra vanlige oppstarter
    inp = Inputs.__new__(Inputs)
    inp.heaters = {
        "climate.gang": {
            "on_today": 30,
            "door_on_today": 18,
            "opened_today": 5,
            "open_minutes": 130,
        }
    }
    inp.names = {"climate.gang": "Gang"}
    inp.hourly = {}
    inp.now = dt_util.utcnow()
    tips = heaters(inp)
    assert tips[0]["title"] == "Gang slås på mye når døren er åpen"
    assert "2 t 10 min" in tips[0]["text"]


async def test_fire_alarm_stops_heaters_until_reset(hass, calls, freezer):
    from homeassistant.exceptions import HomeAssistantError
    import pytest

    hass.states.async_set("binary_sensor.roykvarsler", "off", {"device_class": "smoke"})
    entry = await setup_list(
        hass, calls, data={"smoke_sensors": ["binary_sensor.roykvarsler"]}
    )
    c = entry.runtime_data
    await entry.runtime_data.async_set_mode("climate.bad", "on")
    for _ in range(3):
        await step(hass, freezer, entry)
    assert on(hass)
    hass.states.async_set("binary_sensor.roykvarsler", "on", {"device_class": "smoke"})
    await hass.async_block_till_done()
    await step(hass, freezer, entry)
    assert c.fire
    assert on(hass) == []  # også «alltid på»
    with pytest.raises(HomeAssistantError):
        await c.async_fire_reset()
    hass.states.async_set("binary_sensor.roykvarsler", "off", {"device_class": "smoke"})
    await hass.async_block_till_done()
    await step(hass, freezer, entry)
    assert c.fire and on(hass) == []  # står av til knappen trykkes
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.effektstyring_gjenopprett_brannalarm"},
        blocking=True,
    )
    assert not c.fire
    for _ in range(3):
        await step(hass, freezer, entry)
    assert "climate.bad" in on(hass)


async def test_warm_alarm_only_when_heater_is_on(hass, calls, freezer):
    from .conftest import set_heater, set_power

    entry = await setup_list(hass, calls, alarm_delay=0)
    c = entry.runtime_data
    # Peisen: rommet er 3,5 over, ovnen er av -> ingen alarm
    set_heater(hass, "climate.stue", "off", current=24.5, target=21.0)
    set_power(hass, "sensor.stue_w", 0)
    for _ in range(3):
        await step(hass, freezer, entry)
    assert not c.heaters["climate.stue"].alarm
    # Ovnen står på og trekker strøm selv om det er varmt -> alarm
    set_heater(hass, "climate.stue", "heat", current=24.5, target=21.0)
    set_power(hass, "sensor.stue_w", 1000)
    c.heater_list.request = lambda: None  # ikke la listen slå den av
    for _ in range(3):
        await step(hass, freezer, entry)
    assert c.heaters["climate.stue"].alarm
    assert c.heaters["climate.stue"].kind == "warm"


async def test_cold_alarm_only_when_heater_is_not_heating(hass, calls, freezer):
    from .conftest import set_heater, set_power

    entry = await setup_list(hass, calls, alarm_delay=0)
    c = entry.runtime_data
    c.heater_list.request = lambda: None  # ikke la listen slå den av eller på
    # Kald og vindfull natt: 3 under, men ovnen varmer for fullt -> ingen alarm
    set_heater(hass, "climate.stue", "heat", current=18.0, target=21.0)
    set_power(hass, "sensor.stue_w", 1000)
    for _ in range(3):
        await step(hass, freezer, entry)
    assert not c.heaters["climate.stue"].alarm
    assert c.heaters["climate.stue"].kind is None
    # Står på, men trekker ingen strøm (rele eller ovn død) -> alarm
    set_power(hass, "sensor.stue_w", 0)
    for _ in range(3):
        await step(hass, freezer, entry)
    assert c.heaters["climate.stue"].alarm
    assert c.heaters["climate.stue"].kind == "cold"


async def test_cold_alarm_while_heating_when_option_off(hass, calls, freezer):
    from .conftest import set_heater, set_power

    entry = await setup_list(hass, calls, alarm_delay=0, cold_only_idle=False)
    c = entry.runtime_data
    c.heater_list.request = lambda: None
    set_heater(hass, "climate.stue", "heat", current=18.0, target=21.0)
    set_power(hass, "sensor.stue_w", 1000)
    for _ in range(3):
        await step(hass, freezer, entry)
    assert c.heaters["climate.stue"].alarm


async def test_cooling_rate_learned_when_off(hass, calls, freezer):
    from .conftest import set_heater, set_power

    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    c.heater_list.request = lambda: None
    set_heater(hass, "climate.kjokken", "off", current=21.0, target=21.0)
    set_power(hass, "sensor.kjokken_w", 0)
    await step(hass, freezer, entry)
    # Etter 10 min starter målingen, så faller det 1° på en time
    for minute in range(70):
        temp = 21.0 if minute < 10 else 21.0 - (minute - 10) / 60
        set_heater(hass, "climate.kjokken", "off", current=round(temp, 2), target=21.0)
        await step(hass, freezer, entry, seconds=60)
    set_heater(hass, "climate.kjokken", "heat", current=20.0, target=21.0)
    set_power(hass, "sensor.kjokken_w", 1000)
    await step(hass, freezer, entry)
    h = c.heaters["climate.kjokken"]
    assert h.cool_n == 1
    assert h.cool_rate == pytest.approx(1.0, abs=0.1)


async def test_hot_room_turns_off_only_that_heater(hass, calls, freezer):
    from .conftest import set_heater

    entry = await setup_list(hass, calls, list_budget_w=4000)
    c = entry.runtime_data
    for _ in range(5):
        await step(hass, freezer, entry)
    assert "climate.gang" in on(hass)
    set_heater(hass, "climate.gang", "heat", current=41.0, target=21.0)
    await step(hass, freezer, entry)
    assert not c.heaters["climate.gang"].hot  # én måling: venter et minutt
    for _ in range(2):
        await step(hass, freezer, entry)
    assert c.heaters["climate.gang"].hot
    assert not c.fire
    assert "climate.gang" not in on(hass)
    assert on(hass)  # de andre går som før
    # Under grensen − 5 i 10 minutter: styres igjen
    set_heater(hass, "climate.gang", "off", current=19.0, target=21.0)
    for _ in range(12):
        await step(hass, freezer, entry)
    assert not c.heaters["climate.gang"].hot


async def test_door_survives_restart_and_unavailable_sensor(hass, calls, freezer):
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    entry = await setup_list(
        hass,
        calls,
        data={"openings": {"climate.gang": ["binary_sensor.dor"]}},
        list_budget_w=3000,
    )
    c = entry.runtime_data
    await step(hass, freezer, entry)
    hass.states.async_set("binary_sensor.dor", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    for _ in range(3):
        await step(hass, freezer, entry)
    gang = c.heaters["climate.gang"]
    assert gang.paused
    assert gang.opened_today == 1
    # Omstart: lagret og lest inn igjen
    data = c._as_dict()
    gang.paused = False
    gang.open_since = None
    c._restore(data)
    assert gang.paused
    assert gang.open_since is not None
    await step(hass, freezer, entry)
    assert gang.opened_today == 1  # samme åpning, ikke en ny
    assert "climate.gang" not in on(hass)
    # Dørsensoren blir utilgjengelig: regnes som lukket, ovnen styres igjen
    hass.states.async_set("binary_sensor.dor", "unavailable")
    await hass.async_block_till_done()
    for _ in range(9):  # minst 10 min av først
        await step(hass, freezer, entry)
    assert not gang.paused
    assert "climate.gang" in on(hass)


async def test_door_warn_mode_notifies_without_turning_off(hass, calls, freezer):
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    entry = await setup_list(
        hass,
        calls,
        data={"openings": {"climate.gang": ["binary_sensor.dor"]}},
        list_budget_w=3000,
    )
    c = entry.runtime_data
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "heater_control": {"climate.gang": {"door": "warn"}}},
    )
    await hass.async_block_till_done()
    sent = []
    c.load._send = lambda title, msg, **kw: sent.append((title, kw.get("resolves")))
    await step(hass, freezer, entry)
    hass.states.async_set("binary_sensor.dor", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    for _ in range(32):
        await step(hass, freezer, entry)
    gang = c.heaters["climate.gang"]
    assert not gang.paused
    assert "climate.gang" in on(hass)
    assert sent and sent[0][0].startswith("🚪")
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    await hass.async_block_till_done()
    await step(hass, freezer, entry)
    assert sent[-1] == ("✅ Lukket", True)


async def test_start_and_on_time_counters(hass, calls, freezer):
    entry = await setup_list(hass, calls, list_budget_w=3000)
    c = entry.runtime_data
    for _ in range(10):
        await step(hass, freezer, entry)
    assert hass.states.get("sensor.effektstyring_gang_oppstarter") is None
    starts = hass.states.get("sensor.effektstyring_ovner_oppstarter")
    assert starts.attributes["state_class"] == "total_increasing"
    assert "oppstarter" in starts.attributes
    gang = c.heaters["climate.gang"]
    if gang.was_on:
        assert gang.on_seconds_today > 0
    assert hass.states.get("sensor.effektstyring_ovner_oppstarter") is not None
    total = hass.states.get("sensor.effektstyring_ovner_tid_pa")
    assert total.attributes["unit_of_measurement"] == "h"
    assert len(total.attributes["timer_pa"]) == len(c.heaters)
    # Lagres og leses inn
    data = c._as_dict()
    gang.on_seconds_today = 0
    c._restore(data)
    assert gang.on_seconds_today == data["switches_today"]["climate.gang"][5]


async def test_heat_loss_learned_against_outdoor(hass, calls, freezer):
    from .conftest import set_heater, set_power

    hass.states.async_set("sensor.ute", "1.0", {"unit_of_measurement": "°C"})
    entry = await setup_list(hass, calls, data={"outdoor_temp": "sensor.ute"})
    c = entry.runtime_data
    c.heater_list.request = lambda: None
    assert c.outdoor_temp == 1.0
    h = c.heaters["climate.kjokken"]
    for _ in range(5):
        set_heater(hass, "climate.kjokken", "off", current=21.0, target=21.0)
        set_power(hass, "sensor.kjokken_w", 0)
        await step(hass, freezer, entry)
        # Faller 1° på en time med 1 °C ute: snitt inne 20,5, forskjell 19,5
        for minute in range(70):
            temp = 21.0 if minute < 10 else 21.0 - (minute - 10) / 60
            set_heater(
                hass, "climate.kjokken", "off", current=round(temp, 2), target=21.0
            )
            await step(hass, freezer, entry, seconds=60)
        set_heater(hass, "climate.kjokken", "heat", current=20.0, target=21.0)
        set_power(hass, "sensor.kjokken_w", 1000)
        await step(hass, freezer, entry)
    assert h.loss_n == 5
    assert h.loss_k == pytest.approx(1.0 / 19.5, rel=0.1)
    # Ved −10 °C ute og 21 °C inne: rundt 31/19,5 ≈ 1,6°/t
    assert h.cool_at(-10.0, inside=21.0) == pytest.approx(31 / 19.5, rel=0.1)
    # Lagres og gjenopprettes
    data = c._as_dict()
    h.loss_k, h.loss_n = None, 0
    c._restore(data)
    assert h.loss_n == 5


async def test_heat_loss_needs_outdoor_and_enough_difference(hass, calls):
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    assert c.outdoor_temp is None  # ingen sensor valgt, ingen ventilasjon
    h = c.heaters["climate.kjokken"]
    h.loss_k, h.loss_n = None, 0
    c._learn_loss(h, 1.0, 21.0, 20.0, None)
    assert h.loss_k is None
    # Ventilasjonens uteluftsensor brukes når ingen er valgt
    c.data["vent_outdoor"] = "sensor.uteluft"
    hass.states.async_set("sensor.uteluft", "19.0")
    assert c.outdoor_temp == 19.0
    c._learn_loss(h, 1.0, 21.0, 20.0, 19.0)  # 1,5 °C forskjell: for lite
    assert h.loss_k is None
    # Før nok målinger brukes det vanlige snittet
    h.cool_rate = 0.8
    assert h.cool_at(-10.0, inside=21.0) == 0.8


async def test_open_window_suspected_from_fast_cooling(hass, calls, freezer):
    from .conftest import set_heater, set_power

    hass.states.async_set("sensor.ute", "0.0", {"unit_of_measurement": "°C"})
    entry = await setup_list(hass, calls, data={"outdoor_temp": "sensor.ute"})
    c = entry.runtime_data
    c.heater_list.request = lambda: None
    sent = []
    c.load._send = lambda *a, **k: sent.append((a, k))
    h = c.heaters["climate.kjokken"]
    h.cool_rate, h.cool_n = 0.8, 6  # vanlig: 0,8°/t
    # Varslet om en dørsensor som siden er fjernet: skal ikke blandes med mistanken
    h.open_warned = True
    set_heater(hass, "climate.kjokken", "off", current=21.0, target=21.0)
    set_power(hass, "sensor.kjokken_w", 0)
    await step(hass, freezer, entry)
    # Etter 10 min starter målingen; så faller det 1,5° på 20 min (4,5°/t)
    for minute in range(40):
        temp = 21.0 if minute < 10 else 21.0 - (minute - 10) * 0.075
        set_heater(hass, "climate.kjokken", "off", current=round(temp, 2), target=21.0)
        await step(hass, freezer, entry, seconds=60)
    assert h.open_suspect is not None
    doors = [a for a, k in sent if k.get("kind") == "door"]
    assert len(doors) == 1 and "dør eller vindu" in doors[0][0]
    # Ovnen slår seg på: målingen læres ikke, og mistanken nullstilles
    set_heater(hass, "climate.kjokken", "heat", current=18.6, target=21.0)
    set_power(hass, "sensor.kjokken_w", 1000)
    await step(hass, freezer, entry)
    assert h.cool_n == 6 and h.open_suspect is None


async def _open_setup(hass, calls):
    hass.states.async_set("sensor.ute", "6.0", {"unit_of_measurement": "°C"})
    entry = await setup_list(hass, calls, data={"outdoor_temp": "sensor.ute"})
    c = entry.runtime_data
    c.heater_list.request = lambda: None
    sent = []
    c.load._send = lambda *a, **k: sent.append((a, k))
    h = c.heaters["climate.kjokken"]
    h.cool_rate, h.cool_n = 1.6, 80  # vanlig: 1,6°/t
    return entry, c, h, sent


async def _heat_then_cool(hass, freezer, entry, start, peak, after):
    """Ovnen varmer i 14 min (termostaten fra start til peak), så av med «after» per minutt."""
    from .conftest import set_heater, set_power

    set_heater(hass, "climate.kjokken", "off", current=start, target=start + 1)
    set_power(hass, "sensor.kjokken_w", 0)
    await step(hass, freezer, entry, seconds=60)
    set_power(hass, "sensor.kjokken_w", 1000)
    for minute in range(14):
        temp = start + (peak - start) * minute / 13
        set_heater(
            hass, "climate.kjokken", "heat", current=round(temp, 1), target=start + 1
        )
        await step(hass, freezer, entry, seconds=60)
    set_power(hass, "sensor.kjokken_w", 0)
    for temp in after:
        set_heater(hass, "climate.kjokken", "off", current=temp, target=start + 1)
        await step(hass, freezer, entry, seconds=60)


async def test_open_window_not_suspected_when_thermostat_cools_after_short_heating(
    hass, calls, freezer
):
    # Som Kjeller gjesterom natt til 9. des.: termostaten i ovnen stiger 12,8 → 14,5 på 14 min,
    # fortsetter til 15,1, og faller tilbake til 13,3 på et kvarter. Rommet var aldri åpent.
    entry, c, h, sent = await _open_setup(hass, calls)
    after = (
        [14.5, 15.1, 15.1, 15.1] + [15.1] * 6 + [14.5] * 4 + [13.9] * 4 + [13.3] * 12
    )
    await _heat_then_cool(hass, freezer, entry, 12.8, 14.5, after)
    assert h.open_suspect is None
    assert not [a for a, k in sent if k.get("kind") == "door"]


async def test_open_window_after_short_heating_and_not_repeated(hass, calls, freezer):
    # Faller godt under temperaturen fra før ovnen startet: varsle, men bare én gang på 6 timer
    entry, c, h, sent = await _open_setup(hass, calls)
    falling = [19.0] * 10 + [
        round(18.0 - 0.1 * m, 1) for m in range(1, 32)
    ]  # 18,0 → 14,9 på en halvtime
    await _heat_then_cool(hass, freezer, entry, 18.0, 19.0, falling)
    doors = [a for a, k in sent if k.get("kind") == "door"]
    assert h.open_suspect is not None
    assert len(doors) == 1 and "dør eller vindu" in doors[0][0]
    # Samme igjen en time senere: mistanken settes, men ingen nytt varsel
    freezer.tick(3600)
    await _heat_then_cool(hass, freezer, entry, 18.0, 19.0, falling)
    assert h.open_suspect is not None
    assert len([a for a, k in sent if k.get("kind") == "door"]) == 1
    # Etter 6 timer kan det varsles igjen
    freezer.tick(6 * 3600)
    await _heat_then_cool(hass, freezer, entry, 18.0, 19.0, falling)
    assert len([a for a, k in sent if k.get("kind") == "door"]) == 2


async def test_heater_at_setpoint_gives_room_to_cold_one(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang", "climate.stue"]
    # Gangen står på settpunktet (termostaten regulerer), kjøkkenet venter
    set_heater(hass, "climate.gang", "heat", current=21.0, target=21.0)
    set_heater(hass, "climate.kjokken", "off", current=20.0, target=21.0)
    await step(hass, freezer, entry, seconds=600)
    assert on(hass) == ["climate.stue"]
    load = entry.runtime_data.load
    assert any("gir plass" in i["text"] for i in load.timeline.as_list())
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.kjokken", "climate.stue"]


async def test_at_setpoint_stays_when_nobody_waits(hass, calls, freezer):
    entry = await setup_list(hass, calls)
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    set_heater(hass, "climate.gang", "heat", current=21.0, target=21.0)
    set_heater(hass, "climate.kjokken", "off", current=20.9, target=21.0)
    await step(hass, freezer, entry, seconds=600)
    assert on(hass) == ["climate.gang", "climate.stue"]


async def test_swap_tries_every_warm_heater(hass, calls, freezer):
    entry = await setup_list(hass, calls, list_swap="deviation", list_swap_diff=1.0)
    heaters = entry.runtime_data.heaters
    heaters["climate.gang"].max_power = 600
    heaters["climate.stue"].max_power = 1400
    heaters["climate.kjokken"].max_power = 1200
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang", "climate.stue"]
    # Gangen er varmest, men gir ikke nok plass. Stua gjør det.
    set_heater(hass, "climate.gang", "heat", current=20.5, target=21.0)
    set_heater(hass, "climate.stue", "heat", current=20.0, target=21.0)
    set_heater(hass, "climate.kjokken", "off", current=18.0, target=21.0)
    await step(hass, freezer, entry, seconds=600)
    assert on(hass) == ["climate.gang", "climate.kjokken"]


async def test_budget_as_percent_of_learned_power(hass, calls, freezer):
    entry = await setup_list(
        hass, calls, list_budget_w=500, list_budget_mode="percent", list_budget_pct=50
    )
    assert entry.runtime_data.heater_list.budget == 2000  # 50 % av 4000 W
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang", "climate.stue"]


async def test_auto_budget_follows_the_hour(hass, calls, freezer, monkeypatch):
    from custom_components.effektstyring.heaterlist import HeaterList

    room = {"w": 1500.0}
    monkeypatch.setattr(HeaterList, "room", property(lambda self: room["w"]))
    entry = await setup_list(hass, calls, list_budget_mode="auto")
    hl = entry.runtime_data.heater_list
    await step(hass, freezer, entry)
    assert hl.budget == 1500  # mellom 30 % (1200) og 70 % (2800)
    room["w"] = 9000.0
    await step(hass, freezer, entry)
    assert hl.budget == 2800  # taket
    room["w"] = 2700.0
    await step(hass, freezer, entry)
    assert hl.budget == 2800  # lite fall: holdes
    room["w"] = 0.0
    await step(hass, freezer, entry)
    assert hl.budget == 1200  # gulvet


async def test_boost_when_many_are_cold(hass, calls, freezer, monkeypatch):
    from custom_components.effektstyring.heaterlist import HeaterList

    monkeypatch.setattr(HeaterList, "room", property(lambda self: 5000.0))
    entry = await setup_list(hass, calls, list_boost_pct=25)
    hl = entry.runtime_data.heater_list
    set_heater(hass, "climate.kjokken", "off", current=19.5, target=21.0)
    for _ in range(3):
        await step(hass, freezer, entry)
    assert hl.boosting and hl.budget == 3000
    assert on(hass) == ["climate.gang", "climate.kjokken", "climate.stue"]


async def test_boost_limited_by_what_the_hour_allows(hass, calls, freezer, monkeypatch):
    from custom_components.effektstyring.heaterlist import HeaterList

    monkeypatch.setattr(HeaterList, "room", property(lambda self: 2300.0))
    entry = await setup_list(hass, calls, list_boost_pct=25)
    hl = entry.runtime_data.heater_list
    await step(hass, freezer, entry)
    assert hl.boosting and hl.budget == 2300


async def test_more_power_while_heating_up_after_vacation(
    hass, calls, freezer, monkeypatch
):
    from types import SimpleNamespace

    from custom_components.effektstyring.heaterlist import HeaterList

    room = {"w": 9000.0}
    monkeypatch.setattr(HeaterList, "room", property(lambda self: room["w"]))
    entry = await setup_list(
        hass, calls, list_boost_pct=0, list_boost_vacation_pct=50
    )
    c = entry.runtime_data
    hl = c.heater_list
    set_heater(hass, "climate.kjokken", "off", current=19.5, target=21.0)
    await step(hass, freezer, entry)
    assert hl.boosting and hl.budget == 2000  # en vanlig kald dag
    c.vacation._episodes["climate.kjokken"] = {
        "kind": "heat",
        "t0": dt_util.utcnow().isoformat(),
        "temp0": 16.0,
        "target": 21.0,
    }
    assert hl.budget == 4000
    room["w"] = 3000.0
    assert hl.budget == 3000  # aldri mer enn timen tåler
    room["w"] = 9000.0
    water = SimpleNamespace(power=0.0)
    load = SimpleNamespace(
        car_w=7000.0, heat_yield=False, water=water, hour_limit_used=10.0
    )
    with monkeypatch.context() as m:
        m.setattr(c, "load", load, raising=False)
        assert hl.budget == 2000  # bilen lader
        load.car_w = 0.0
        assert hl.budget == 4000
        assert hl.warm_budget == 4000
        load.hour_limit_used = 5.0
        assert hl.warm_budget == 2500  # starttidene regner med timesgrensen
        load.hour_limit_used = 2.0
        assert hl.warm_budget == 2000
    freezer.tick(timedelta(hours=25))
    assert hl.budget == 2000  # et rom som aldri blir varmt, holder den ikke oppe
    monkeypatch.undo()


async def test_bedroom_first_while_someone_sleeps(hass, calls, freezer):
    hass.states.async_set("input_boolean.baby_sover", "off")
    entry = await setup_list(
        hass,
        calls,
        sleep_heaters=["climate.kjokken"],
        sleep_entities=["input_boolean.baby_sover"],
    )
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)
    assert on(hass) == ["climate.gang", "climate.stue"]
    # Noen sover: kjøkkenet (-0,5°) byttes inn selv om stua er kaldere
    hass.states.async_set("input_boolean.baby_sover", "on")
    await step(hass, freezer, entry, seconds=600)
    assert entry.runtime_data.heater_list.sleeping
    assert len(on(hass)) == 2
    assert "climate.kjokken" in on(hass)
    # Soverommet gir ikke fra seg plassen ved settpunktet
    set_heater(hass, "climate.kjokken", "heat", current=21.0, target=21.0)
    await step(hass, freezer, entry, seconds=600)
    assert "climate.kjokken" in on(hass)


async def test_sleep_night_window(hass, calls, freezer):
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-12-13 23:30:00+01:00")
    entry = await setup_list(
        hass, calls, sleep_heaters=["climate.kjokken"], sleep_night=True
    )
    hl = entry.runtime_data.heater_list
    assert hl.sleeping
    assert hl.ranked()[0].entity_id == "climate.kjokken"
    freezer.move_to("2026-12-14 12:00:00+01:00")
    assert not hl.sleeping
    assert hl.ranked()[0].entity_id == "climate.gang"


async def test_learned_budget_rises_after_cold_day(hass, calls, freezer):
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-12-13 20:00:00+01:00")
    entry = await setup_list(
        hass, calls, list_budget_mode="learned", list_budget_pct=50
    )
    hl = entry.runtime_data.heater_list
    set_heater(hass, "climate.kjokken", "off", current=19.5, target=21.0)
    assert hl.budget == 2000  # 50 % av 4000 W
    for _ in range(30):  # 2,5 timer med tre kalde ovner: står fast
        await step(hass, freezer, entry, seconds=300)
        assert hl.budget == 2000
    for _ in range(7):  # 3-timersvinduet er over: opp
        await step(hass, freezer, entry, seconds=300)
    assert hl.learned_share == 55 and hl.budget == 2200
    # Varmt døgn: ned om natten
    for h in H:
        set_heater(hass, h, hass.states.get(h).state, current=21.5, target=21.0)
    freezer.move_to("2026-12-14 00:01:00+01:00")
    await step(hass, freezer, entry)
    freezer.move_to("2026-12-15 00:01:00+01:00")
    await step(hass, freezer, entry)
    assert hl.learned_share == 50


async def test_learned_budget_rests_on_vacation(hass, calls, freezer, monkeypatch):
    from unittest.mock import AsyncMock

    from custom_components.effektstyring.vacation import Trip

    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-12-13 20:00:00+01:00")
    entry = await setup_list(
        hass, calls, list_budget_mode="learned", list_budget_pct=50
    )
    c = entry.runtime_data
    hl = c.heater_list
    for h in H:
        set_heater(hass, h, "off", current=21.5, target=21.0)
    now = dt_util.utcnow()
    c.vacation.trips = [Trip("t", "Hytta", now, now + timedelta(days=9))]
    monkeypatch.setattr(type(c.vacation), "async_step", AsyncMock())
    for day in (14, 15, 16):
        freezer.move_to(f"2026-12-{day} 00:01:00+01:00")
        await step(hass, freezer, entry)
    assert hl.learned_share == 50  # senkede rom er ikke et varmt døgn
    c.vacation.trips = []
    for day in (17, 18):
        freezer.move_to(f"2026-12-{day} 00:01:00+01:00")
        await step(hass, freezer, entry)
    assert hl.learned_share == 45


async def test_more_power_when_the_house_is_quiet(hass, calls, freezer, monkeypatch):
    from types import SimpleNamespace

    from custom_components.effektstyring.heaterlist import HeaterList

    monkeypatch.setattr(HeaterList, "room", property(lambda self: 9000.0))
    entry = await setup_list(
        hass,
        calls,
        list_budget_mode="percent",
        list_budget_pct=50,
        list_boost_pct=25,
    )
    c = entry.runtime_data
    hl = c.heater_list
    set_heater(hass, "climate.kjokken", "off", current=19.5, target=21.0)
    await step(hass, freezer, entry)
    assert hl.budget == 3000  # 50 % + 25 % av 4000 W
    water = SimpleNamespace(power=1900.0)
    load = SimpleNamespace(car_w=0.0, heat_yield=False, water=water)
    monkeypatch.setattr(c, "load", load, raising=False)
    hl._update_budget()
    assert hl.budget == 2000  # berederen varmer
    water.power = 0.0
    hl._update_budget()
    assert hl.budget == 2000  # nettopp av: venter litt, så det ikke flimrer
    freezer.tick(301)
    assert hl.budget == 3000
    load.car_w = 7000.0
    assert hl.budget == 2000  # bilen lader
    load.car_w = 0.0
    monkeypatch.setattr(type(c.cooking), "active", property(lambda self: True))
    assert hl.budget == 2000  # lager mat
    monkeypatch.undo()


def test_watt_boost_is_migrated():
    from custom_components.effektstyring import _list_budget_options

    assert _list_budget_options(
        {
            "list_budget_mode": "learned",
            "list_budget_pct": 50,
            "list_budget_max_pct": 70,
            "list_boost_w": 600,
            "list_boost_away_w": 0,
        }
    ) == {
        "list_budget_mode": "learned",
        "list_budget_pct": 50,
        "list_budget_max_pct": 70,
        "list_boost_pct": 10.0,
        "list_boost_vacation_pct": 0.0,
    }
    assert _list_budget_options({"list_budget_mode": "fixed"}) == {
        "list_budget_mode": "fixed"
    }


async def test_own_sleep_signal_only_for_that_room(
    hass, calls, freezer, hass_ws_client
):
    hass.states.async_set("input_boolean.baby_sover", "off")
    entry = await setup_list(hass, calls)
    hl = entry.runtime_data.heater_list
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "effektstyring/heater_control",
            "entry_id": entry.entry_id,
            "entity_id": "climate.kjokken",
            "sleep": ["input_boolean.baby_sover", "input_boolean.finnes_ikke"],
        }
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert hl.sleep_signals("climate.kjokken") == ["input_boolean.baby_sover"]
    heaters = entry.runtime_data.heaters
    assert not hl.priority(heaters["climate.kjokken"])
    hass.states.async_set("input_boolean.baby_sover", "on")
    assert hl.priority(heaters["climate.kjokken"])
    assert not hl.priority(heaters["climate.stue"])  # gjelder bare kjøkkenet
    assert hl.ranked()[0].entity_id == "climate.kjokken"
    # Tømt: lagres ikke
    await client.send_json_auto_id(
        {
            "type": "effektstyring/heater_control",
            "entry_id": entry.entry_id,
            "entity_id": "climate.kjokken",
            "sleep": [],
        }
    )
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert "climate.kjokken" not in (entry.options.get("heater_control") or {})


async def test_own_sleep_signal_replaces_common_ones(hass, calls, freezer):
    # «Baby sover» er felles for soverommene, men Sebastians rom (kjøkken her)
    # har sitt eget signal: da gjelder ikke «Baby sover» der
    hass.states.async_set("input_boolean.baby_sover", "on")
    hass.states.async_set("input_boolean.sebastian_sover", "off")
    entry = await setup_list(
        hass,
        calls,
        sleep_heaters=["climate.stue", "climate.kjokken"],
        sleep_entities=["input_boolean.baby_sover"],
        heater_control={"climate.kjokken": {"sleep": ["input_boolean.sebastian_sover"]}},
    )
    hl = entry.runtime_data.heater_list
    heaters = entry.runtime_data.heaters
    assert hl.priority(heaters["climate.stue"])
    assert not hl.priority(heaters["climate.kjokken"])
    hass.states.async_set("input_boolean.sebastian_sover", "on")
    assert hl.priority(heaters["climate.kjokken"])
