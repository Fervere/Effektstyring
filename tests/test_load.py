"""Tester for laststyring, sikringsvern og billading."""

from datetime import timedelta

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.effektstyring.const import DEFAULTS, DOMAIN

from .conftest import A, B, set_heater

P = "effektstyring"
V = 230


@pytest.fixture
async def load_entry(hass, calls, easee, freezer):
    """Rotasjon med sikring, etiketter og lader."""
    freezer.move_to("2026-12-02 12:00:05+00:00")
    registry = er.async_get(hass)
    labels = lr.async_get(hass)
    low = labels.async_create("prioritet_lav").label_id
    medium = labels.async_create("prioritet_medium").label_id
    for entity_id, label in (
        ("climate.stue", low),
        ("climate.gang", low),
        ("climate.kjokken", medium),
    ):
        old = hass.states.get(entity_id)
        hass.states.async_remove(entity_id)
        item = registry.async_get_or_create(
            "climate", "test", entity_id, suggested_object_id=entity_id.split(".")[1]
        )
        assert item.entity_id == entity_id
        registry.async_update_entity(entity_id, labels={label})
        hass.states.async_set(entity_id, old.state, old.attributes)
    hass.states.async_set("sensor.lader_status", "charging")
    hass.states.async_set("sensor.soc", "60", {"unit_of_measurement": "%"})
    hass.states.async_set("binary_sensor.arbeidsdag", "on")
    await meter(hass, 3000)
    config = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=3,
        data={
            "heaters": [*A, *B],
            "house_power": "sensor.hus",
            "current_sensor": "sensor.l1",
            "fuse_amps": 50,
            "label_low": low,
            "label_medium": medium,
            "charger_device": "lader123",
            "charger_status": "sensor.lader_status",
            "charger_power": "sensor.lader_effekt",
            "soc_sensor": "sensor.soc",
            "workday_sensor": "binary_sensor.arbeidsdag",
        },
        options={**DEFAULTS, "charge_mode": "on", "hour_limit": 0},
    )
    config.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    return config


async def meter(hass, base: float, car_amps: float = 0) -> None:
    """Sett måler: hus uten bil + bilens strøm."""
    car = car_amps * V
    total = base + car
    hass.states.async_set("sensor.lader_effekt", str(car), {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.hus", str(total), {"unit_of_measurement": "W"})
    hass.states.async_set(
        "sensor.l1", str(round(total / V, 2)), {"unit_of_measurement": "A"}
    )
    await hass.async_block_till_done()


async def wait(hass, freezer, seconds: float, base: float, car_amps: float = 0):
    """La tiden gå med jevne målinger (måleren oppdateres hvert 5. sekund)."""
    left = seconds
    while left > 0:
        step = min(5, left)
        freezer.tick(timedelta(seconds=step))
        async_fire_time_changed(hass)
        await meter(hass, base, car_amps)
        left -= step


def state(hass, entity_id):
    found = hass.states.get(entity_id)
    assert found is not None, f"mangler {entity_id}"
    return found.state


def amps(easee) -> int:
    return easee[-1]["current_p1"]


async def test_car_gets_headroom(hass, load_entry, easee):
    # 45 A * 230 V = 10350 W, hus 3000 W -> (10350 - 3000) / 230 = 31
    assert easee[-1] == {"device_id": "lader123", "current_p1": 31, "time_to_live": 0}
    assert state(hass, f"sensor.{P}_ladestatus") == "limited"
    assert float(state(hass, f"sensor.{P}_tillatt_effekt")) == 10350


async def test_decrease_now_increase_slowly(hass, load_entry, easee, freezer):
    # Vannkoker mens bilen lader for fullt: 52,7 A, over sikringen men under 55 A
    await meter(hass, 5000, 31)
    # (10350 - 5000) / 230 = 23. Målerne oppdateres hver for seg, så et
    # mellomtrinn kan gi en litt lavere verdi.
    assert amps(easee) <= 23
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    await wait(hass, freezer, 30, 3000, amps(easee))
    assert amps(easee) < 31  # venter før økning
    await wait(hass, freezer, 35, 3000, amps(easee))
    # (10350 - 3000) / 230 = 31,9: økes til 1 A under det som er ledig
    assert amps(easee) == 30


async def test_over_fuse_sheds_without_delay(hass, load_entry, easee, calls):
    hass.states.async_set("sensor.lader_status", "disconnected")
    await meter(hass, 11200)  # 48,7 A
    calls.clear()
    hass.states.async_set("sensor.l1", "50.5", {"unit_of_measurement": "A"})
    await hass.async_block_till_done()
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    assert calls == [("turn_off", "climate.stue")]


def _capture_sends(load) -> list[dict]:
    sent: list[dict] = []
    original = load.notifier.send

    def send(
        title,
        message,
        priority=None,
        kind=None,
        group=None,
        resolves=False,
        speak=True,
        quiet=False,
        spoken=None,
        **more,
    ):
        sent.append(
            {
                "title": title,
                "priority": priority,
                "kind": kind,
                "group": group,
                "speak": speak,
                "resolves": resolves,
                "spoken": spoken,
            }
        )
        original(
            title,
            message,
            priority,
            kind,
            group,
            resolves,
            speak=speak,
            quiet=quiet,
            spoken=spoken,
        )

    load.notifier.send = send
    return sent


async def test_short_peak_over_fuse_warns_without_emergency(
    hass, load_entry, easee, freezer
):
    """Bakeovnen slår inn: 50,2 A i noen sekunder gir advarsel, ikke nødstopp."""
    load = load_entry.runtime_data.load
    events = async_capture_events(hass, "effektstyring_load")
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 10, 8000)
    sent = _capture_sends(load)
    await wait(hass, freezer, 5, 11554)  # 50,2 A
    assert not [s for s in sent if s["title"] == "⚠️ Over sikringen"]  # venter 10 s
    await wait(hass, freezer, 10, 11554)
    assert "emergency" not in [e.data["type"] for e in events]
    assert load.fuse_over is not None
    warn = [s for s in sent if s["title"] == "⚠️ Over sikringen"]
    assert len(warn) == 1
    assert warn[0]["priority"] == "advarsel" and warn[0]["speak"] is False
    assert not [s for s in sent if s["title"].startswith("🚨")]
    # Tilbake under: perioden telles når den har vært under en stund
    await wait(hass, freezer, 20, 8000)
    assert load.fuse_over is None
    assert load.stats.current["fuse_over"] == 1
    assert load.stats.current["fuse_over_max_a"] == pytest.approx(50.2, abs=0.1)
    assert load.fuse_log[-1]["emergency"] is False
    assert "fuse_over" in [e.data["type"] for e in events]
    # Løst også uten nødstopp, i samme gruppe som advarselen
    done = [s for s in sent if s["title"] == "✅ Under sikringen igjen"]
    assert len(done) == 1 and done[0]["resolves"] is True
    assert done[0]["group"] == warn[0]["group"] == "fuse_over"
    # Ny topp like etter: ingen ny advarsel (høyst hvert 10. minutt)
    await wait(hass, freezer, 15, 11554)
    assert len([s for s in sent if s["title"] == "⚠️ Over sikringen"]) == 1


async def test_blip_over_fuse_is_silent(hass, load_entry, easee, freezer):
    """Under 10 s over sikringen: telles, men verken advarsel eller «løst»."""
    load = load_entry.runtime_data.load
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 10, 8000)
    sent = _capture_sends(load)
    await wait(hass, freezer, 5, 11554)
    await wait(hass, freezer, 20, 8000)
    assert load.stats.current["fuse_over"] == 1
    assert not [s for s in sent if "sikringen" in s["title"]]


async def test_over_fuse_for_five_minutes_is_emergency(
    hass, load_entry, easee, freezer
):
    """Over sikringen så lenge at utkoblingen ikke greier det: nødstopp."""
    load = load_entry.runtime_data.load
    events = async_capture_events(hass, "effektstyring_load")
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 10, 8000)
    await wait(hass, freezer, 285, 12000)  # 52,2 A: under nødgrensen på 55 A
    assert "emergency" not in [e.data["type"] for e in events]
    sent = _capture_sends(load)
    await wait(hass, freezer, 20, 12000)
    assert "emergency" in [e.data["type"] for e in events]
    assert load.fuse_over["emergency"] is True
    alarm = [s for s in sent if s["title"] == "🚨 Sikring truet"]
    # Kort, fast tekst til høyttalerne: detaljene står i push
    assert alarm and alarm[0]["spoken"] == "Sikring truet. Billading stoppet."
    # Under sikringen igjen: alarmen kvitteres, så den ikke gjentas
    await wait(hass, freezer, 20, 8000)
    assert load.fuse_over is None
    done = [s for s in sent if s["title"] == "✅ Under sikringen igjen"]
    assert len(done) == 1
    assert done[0]["resolves"] is True and done[0]["speak"] is False
    assert done[0]["kind"] == "fuse" and done[0]["priority"] == "info"


async def test_emergency_at_55_a_from_power_alone(hass, load_entry, easee):
    """Effekt delt på spenning over 55 A: nødstopp straks, også uten strømsensor."""
    events = async_capture_events(hass, "effektstyring_load")
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.states.async_set("sensor.l1", "40", {"unit_of_measurement": "A"})
    hass.states.async_set("sensor.hus", "12800", {"unit_of_measurement": "W"})  # 55,7 A
    await hass.async_block_till_done()
    assert "emergency" in [e.data["type"] for e in events]


async def test_emergency_over_fuse(hass, load_entry, easee):
    events = async_capture_events(hass, "effektstyring_load")
    await meter(hass, 11000, 31)  # 18130 W = 78 A
    assert amps(easee) == 0
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "2"
    assert state(hass, "climate.stue") == "off"
    assert state(hass, "climate.kjokken") == "off"
    assert state(hass, f"sensor.{P}_ladestatus") == "emergency"
    assert "emergency" in [e.data["type"] for e in events]


async def test_emergency_not_held_by_hanging_charger_call(hass, load_entry, easee):
    """Nødstopp sendes straks selv om en økning henger hos Easee."""
    import asyncio

    load = load_entry.runtime_data.load
    release = asyncio.Event()
    sent: list[int] = []

    async def slow(call):
        sent.append(call.data["current_p1"])
        if call.data["current_p1"] > 0:
            await release.wait()  # skyen henger på økningen

    hass.services.async_register("easee", "set_circuit_dynamic_limit", slow)
    try:
        load.charger_amps = 6
        load._last_raise = None
        await load._set_charger(31)
        for _ in range(5):
            await asyncio.sleep(0)
        assert sent and sent[-1] > 6
        assert load._charger_busy
        # Sikringen trues mens økningen henger: stoppen går likevel ut.
        # (async_block_till_done ville ventet på kallet som henger.)
        car = 31 * V
        for entity_id, value, unit in (
            ("sensor.lader_effekt", car, "W"),
            ("sensor.hus", 11000 + car, "W"),
            ("sensor.l1", round((11000 + car) / V, 2), "A"),
        ):
            hass.states.async_set(entity_id, str(value), {"unit_of_measurement": unit})
        for _ in range(50):
            await asyncio.sleep(0)
        assert load._charger_busy  # økningen henger fortsatt
        assert sent[-1] == 0
        assert load.charger_amps == 0
        sent.clear()
    finally:
        release.set()
    # Økningen blir ferdig etter stoppen: skyen kan ha brukt den sist,
    # så stoppen sendes på nytt
    await hass.async_block_till_done()
    await meter(hass, 11000, 31)
    assert sent and sent[-1] == 0
    assert load.charger_amps == 0


async def test_car_first_then_heaters_in_order(hass, load_entry, easee, freezer, calls):
    # Bilen tar støyten: ingen ovner kobles ut så lenge den kan gå ned
    await wait(hass, freezer, 30, 3000, 31)  # bilen trekker det den fikk
    await meter(hass, 8900)
    # Ned til 6 A, eller stopp hvis bilens måling kom før husets (da venter
    # den 5 minutter før den starter igjen, i stedet for å vippe av og på)
    assert amps(easee) in (0, 6)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    # Huset alene over grensen (47,8 A, under sikringen): bil av, så trinn
    calls.clear()
    await meter(hass, 11000)
    assert amps(easee) == 0
    assert not calls
    await wait(hass, freezer, 15, 11000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    assert calls == [("turn_off", "climate.stue")]
    await wait(hass, freezer, 20, 10500)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "2"
    assert calls[-1] == ("turn_off", "climate.kjokken")
    assert load_entry.runtime_data.load.drop[1] == 500


async def test_restore_needs_room_for_the_load(hass, load_entry, easee, freezer):
    # Uten automatisk rotasjon kobles det inn som var på før utkoblingen
    await load_entry.runtime_data.async_set_group("heaters", False)
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 20, 11000)
    await wait(hass, freezer, 20, 9000)  # trinn 1 frigjorde 2000 W
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    assert load_entry.runtime_data.load.drop[1] == 2000
    # 9000 + 1500 margin > 10350: blir stående ute
    await wait(hass, freezer, 2000, 9000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    # 7500 + 2000 + 1500 > 10350: plass til margin, men ikke til lasten
    await wait(hass, freezer, 900, 7500)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    await wait(hass, freezer, 620, 6000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    assert state(hass, "climate.stue") == "heat"


async def test_car_leaves_room_for_shed_heaters(hass, load_entry, easee, freezer):
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 20, 11000)
    await wait(hass, freezer, 20, 9000)
    hass.states.async_set("sensor.lader_status", "charging")
    await wait(hass, freezer, 70, 6000)
    # (10350 - 6000 - 2000 reservert) / 230 = 10. Ned dit direkte, eller opp
    # til 1 A under (avhenger av rekkefølgen på målingene)
    assert amps(easee) in (9, 10)


async def test_overestimated_drop_does_not_block_forever(
    hass, load_entry, easee, freezer
):
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 20, 11000)
    await wait(hass, freezer, 20, 3000)  # noe annet slo seg av samtidig
    load = load_entry.runtime_data.load
    assert load.drop[1] == round(10350 * 0.6)
    await wait(hass, freezer, 900, 8000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    await wait(hass, freezer, 1000, 8000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"


async def test_restore_button(hass, load_entry, easee):
    await meter(hass, 11000, 31)
    assert state(hass, "climate.stue") == "off"
    await meter(hass, 2000)
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": f"button.{P}_gjenopprett_laster"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    assert state(hass, "climate.stue") == "heat"
    assert state(hass, "climate.kjokken") == "heat"
    assert state(hass, "climate.gang") == "off"


async def test_sensor_loss_stops_car(hass, load_entry, easee, freezer):
    assert amps(easee) == 31
    for entity_id in ("sensor.hus", "sensor.l1"):
        hass.states.async_set(entity_id, "unavailable")
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert amps(easee) == 0
    assert state(hass, f"binary_sensor.{P}_malefeil") == "on"
    assert state(hass, f"sensor.{P}_ladestatus") == "sensor_fault"
    await meter(hass, 3000)
    assert state(hass, f"binary_sensor.{P}_malefeil") == "off"


async def test_stale_meter_counts_as_lost(hass, load_entry, easee, freezer):
    freezer.tick(timedelta(seconds=200))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert amps(easee) == 0


async def test_steady_charger_power_is_not_lost(hass, load_entry, easee, freezer):
    """Easee melder bare når effekten endres: en jevn lading er ikke borte.

    Før: etter 120 s uten ny verdi ble bilen regnet som 0 W, hele ladingen så
    ut som husets forbruk, og bilen ble strupet til 6 A eller stoppet.
    """
    await meter(hass, 3000, 31)
    assert amps(easee) == 31
    car_w = 31 * V
    for _ in range(60):  # 5 min med HAN hvert 5. sekund, laderen sier ingenting
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        total = 3000 + car_w
        hass.states.async_set("sensor.hus", str(total), {"unit_of_measurement": "W"})
        hass.states.async_set(
            "sensor.l1", str(round(total / V, 2)), {"unit_of_measurement": "A"}
        )
        await hass.async_block_till_done()
    assert amps(easee) == 31
    assert state(hass, f"sensor.{P}_ladestatus") != "no_capacity"


async def test_stale_charger_power_never_above_limit(hass, load_entry, easee, freezer):
    """En gammel verdi brukes aldri for mer enn laderen har lov til."""
    await meter(hass, 3000, 31)
    controller = load_entry.runtime_data.load
    controller.charger_amps = 10
    freezer.tick(timedelta(seconds=200))
    assert controller._charger_power(dt_util.utcnow()) <= 10 * V * 1.1 + 1


async def test_failed_charger_command_is_retried(hass, load_entry, easee, freezer):
    async def broken(call):
        raise RuntimeError("Easee-skyen svarer ikke")

    hass.services.async_register("easee", "set_circuit_dynamic_limit", broken)
    await meter(hass, 9000, 31)
    assert load_entry.runtime_data.load.charger_failed
    assert load_entry.runtime_data.load.charger_amps == 31

    async def ok(call):
        easee.append(dict(call.data))

    hass.services.async_register("easee", "set_circuit_dynamic_limit", ok)
    await wait(hass, freezer, 15, 9000, 31)
    assert amps(easee) == 5 or amps(easee) == 0
    assert not load_entry.runtime_data.load.charger_failed


@pytest.mark.parametrize(
    ("when", "workday", "soc", "status", "expected"),
    [
        ("2026-12-02 12:00:00+01:00", "on", "60", "charging", "waiting"),
        ("2026-12-02 12:00:00+01:00", "on", "10", "charging", "limited"),
        ("2026-12-02 12:00:00+01:00", "on", "unavailable", "charging", "waiting"),
        ("2026-12-02 12:00:00+01:00", "off", "60", "charging", "limited"),
        ("2026-12-02 23:00:00+01:00", "on", "60", "charging", "limited"),
        ("2026-12-02 05:00:00+01:00", "on", "60", "charging", "limited"),
        ("2026-12-02 23:00:00+01:00", "on", "60", "disconnected", "disconnected"),
    ],
)
async def test_smart_rules(
    hass, load_entry, easee, freezer, when, workday, soc, status, expected
):
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to(when)
    hass.states.async_set("binary_sensor.arbeidsdag", workday)
    hass.states.async_set("sensor.soc", soc)
    hass.states.async_set("sensor.lader_status", status)
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": f"select.{P}_lademodus", "option": "smart"},
        blocking=True,
    )
    await meter(hass, 3000)
    assert state(hass, f"sensor.{P}_ladestatus") == expected
    if expected == "disconnected":
        # Ingen bil: 0 A én gang, så ingen flere kommandoer
        assert [c["current_p1"] for c in easee].count(0) == 1
        count = len(easee)
        await wait(hass, freezer, 120, 3000)
        assert len(easee) == count
    else:
        assert (amps(easee) > 0) is (expected == "limited")


async def test_no_charger_commands_without_car(hass, load_entry, easee, freezer):
    load = load_entry.runtime_data.load
    # Oppstart: status ukjent, ingen ladekommando opp
    hass.states.async_set("sensor.lader_status", "unavailable")
    load.charger_amps = None
    easee.clear()
    await meter(hass, 3000)
    assert easee == []
    # Bilen frakoblet: 0 A én gang (grensen kjent), så står laderen stille
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 60, 3000)
    assert [c["current_p1"] for c in easee] == [0]
    await wait(hass, freezer, 120, 3000)
    assert [c["current_p1"] for c in easee] == [0]
    easee.clear()
    # Koblet til: grensen settes, men tidslinjen sier ikke «startet» før den lader
    hass.states.async_set("sensor.lader_status", "awaiting_start")
    await wait(hass, freezer, 5, 3000)
    assert amps(easee) > 0
    texts = [i["text"] for i in load.timeline.as_list()]
    assert "Bilen koblet til" in texts
    assert not any(t.startswith("Lading startet") for t in texts)
    hass.states.async_set("sensor.lader_status", "charging")
    await wait(hass, freezer, 5, 3000, amps(easee))
    assert load.timeline.as_list()[0]["text"].startswith("Lading startet")
    # Ukjent status mens den lader: kan gå ned, ikke opp
    hass.states.async_set("sensor.lader_status", "unavailable")
    current = load.charger_amps
    await wait(hass, freezer, 70, 9500, current)
    assert load.charger_amps < current


async def test_mode_off(hass, load_entry, easee):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": f"select.{P}_lademodus", "option": "off"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert amps(easee) == 0
    assert state(hass, f"sensor.{P}_ladestatus") == "off"


async def test_power_limit_number(hass, load_entry, easee):
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": f"number.{P}_effektgrense", "value": 5000},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert float(state(hass, f"sensor.{P}_tillatt_effekt")) == 5000
    assert amps(easee) == 8  # (5000 - 3000) / 230


async def test_hour_limit_budget(hass, load_entry, easee, freezer):
    hass.config_entries.async_update_entry(
        load_entry,
        options={**load_entry.options, "hour_limit": 3.0, "hour_mode": "fixed"},
    )
    await hass.async_block_till_done()
    # 3 kWh fordelt på resten av timen ~ 3000 W; huset bruker 3000 W alene
    assert float(state(hass, f"sensor.{P}_tillatt_effekt")) < 3100
    assert amps(easee) == 0
    assert state(hass, f"sensor.{P}_ladestatus") == "no_capacity"


async def test_capacity_from_daily_peaks(hass, load_entry):
    load = load_entry.runtime_data.load
    hour = load_entry.runtime_data.hour
    base = dt_util.parse_datetime("2026-12-01T10:00:00+00:00")
    for day, kwh in ((0, 4.0), (0, 6.0), (1, 5.0), (2, 2.0), (3, 7.0)):
        hour.completed = (base + timedelta(days=day, hours=kwh), kwh, False)
        load._record_peaks()
    assert load.capacity == pytest.approx((7 + 6 + 5) / 3)
    assert [d for d, _ in load.top_peaks] == ["2026-12-04", "2026-12-01", "2026-12-02"]


async def test_state_survives_reload(hass, load_entry, easee):
    await meter(hass, 11000, 31)
    assert await hass.config_entries.async_reload(load_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "2"
    # Ovnene holdes ute også etter omstart
    set_heater(hass, "climate.stue", "off")
    await hass.services.async_call(
        "button", "press", {"entity_id": f"button.{P}_alle_pa"}, blocking=True
    )
    await hass.async_block_till_done()
    assert state(hass, "climate.stue") == "off"


async def test_only_shed_loads_are_kept_off(hass, load_entry, easee, freezer, calls):
    hass.states.async_set("sensor.lader_status", "disconnected")
    await wait(hass, freezer, 20, 11000)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    load = load_entry.runtime_data.load
    assert load.blocked_entities == {"climate.stue"}
    # Den utkoblede holdes ute
    set_heater(hass, "climate.stue", "heat")
    calls.clear()
    await wait(hass, freezer, 70, 9000)
    assert ("turn_off", "climate.stue") in calls
    # En annen lav ovn som ikke måtte ut, får gå så lenge det er plass
    set_heater(hass, "climate.gang", "heat")
    calls.clear()
    await wait(hass, freezer, 70, 9000)
    assert ("turn_off", "climate.gang") not in calls


async def test_heaters_shed_when_car_ignores_command(hass, load_entry, easee, freezer):
    async def ignored(call):
        raise RuntimeError("Easee-skyen svarer ikke")

    hass.services.async_register("easee", "set_circuit_dynamic_limit", ignored)
    # Bilen blir stående på 31 A: 52,7 A totalt, huset alene langt under
    await wait(hass, freezer, 15, 5000, 31)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    await wait(hass, freezer, 15, 5000, 31)
    assert state(hass, f"sensor.{P}_laststyring_trinn") != "0"


async def test_heaters_shed_when_total_stays_over_limit(
    hass, load_entry, easee, freezer
):
    async def ignored(call):
        raise RuntimeError("Easee-skyen svarer ikke")

    hass.services.async_register("easee", "set_circuit_dynamic_limit", ignored)
    await wait(hass, freezer, 100, 4000, 31)  # 48,4 A: over 45 A, under 50 A
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    await wait(hass, freezer, 30, 4000, 31)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"


async def test_heat_returns_after_long_meter_fault(hass, load_entry, easee, freezer):
    await meter(hass, 11000, 31)
    assert state(hass, "climate.stue") == "off"
    for entity_id in ("sensor.hus", "sensor.l1"):
        hass.states.async_set(entity_id, "unavailable")
    await hass.async_block_till_done()
    for _ in range(185):
        freezer.tick(timedelta(seconds=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"
    assert state(hass, "climate.stue") == "heat"
    assert amps(easee) == 0


async def test_hour_budget_resets_at_new_hour(hass, load_entry, freezer):
    load = load_entry.runtime_data.load
    hour = load_entry.runtime_data.hour
    hass.config_entries.async_update_entry(
        load_entry,
        options={**load_entry.options, "hour_limit": 3.0, "hour_mode": "fixed"},
    )
    await hass.async_block_till_done()
    hour.energy = 2.9  # nesten brukt opp
    now = hour.hour_start + timedelta(hours=1, seconds=5)  # ny time, ikke oppdatert
    # 3 kWh minus 0,5 kWh buffer, fordelt på resten av den nye timen
    assert load._allowed(now, V) == pytest.approx(min(45 * V, 2.5 * 3_600_000 / 3595))


async def test_fastest_highest_reading_wins(hass, load_entry, easee, calls):
    """Strømmen (A) kommer hvert 6. s, effekten (W) hvert 3. s: den høyeste gjelder."""
    hass.states.async_set("sensor.lader_status", "disconnected")
    await meter(hass, 3000)
    calls.clear()
    # Effekten har steget til 13 kW (56,5 A), strømsensoren viser fortsatt 13 A
    hass.states.async_set("sensor.hus", "13000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    load = load_entry.runtime_data.load
    assert load.amps == pytest.approx(13000 / V)
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "2"
    # Og motsatt: strømmen er nyest og høyest
    await meter(hass, 3000)
    hass.states.async_set("sensor.l1", "56", {"unit_of_measurement": "A"})
    await hass.async_block_till_done()
    assert load.amps == 56


@pytest.mark.parametrize(
    ("soc", "commanded", "expected"),
    [
        ("80", 31, "full"),
        ("79", 31, "limited"),
        ("79", 0, "full"),
        ("77", 0, "limited"),
    ],
)
async def test_target_soc_with_restart_margin(
    hass, load_entry, easee, freezer, soc, commanded, expected
):
    load = load_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        load_entry, options={**load_entry.options, "target_soc": 80}
    )
    await hass.async_block_till_done()
    load.charger_amps = commanded
    hass.states.async_set("sensor.soc", soc, {"unit_of_measurement": "%"})
    await hass.async_block_till_done()
    assert load._rules()[1] in (expected, "charging")
    assert (load._rules()[0] == 0) is (expected == "full")


async def test_charger_calls_are_limited(hass, load_entry, easee, freezer):
    from custom_components.effektstyring.load import COMMAND_SOFT_LIMIT

    load = load_entry.runtime_data.load
    await meter(hass, 3000, 31)
    await wait(hass, freezer, 20, 3000, amps(easee))
    # Små senkinger samles: høyst én per 15 s
    await wait(hass, freezer, 3, 3300, amps(easee))
    first = len(easee)
    await wait(hass, freezer, 3, 3600, amps(easee))
    assert len(easee) == first
    # Ny senking når målingene har fulgt etter (minst 20 s) og 15 s er gått
    await wait(hass, freezer, 25, 3600, amps(easee))
    assert len(easee) == first + 1
    assert float(state(hass, f"sensor.{P}_kommandoer_til_laderen")) >= 2
    # Mange kall siste time: økninger holdes igjen, senkinger går fortsatt
    load._commands.extend([dt_util.utcnow()] * COMMAND_SOFT_LIMIT)
    before = len(easee)
    await wait(hass, freezer, 70, 2000, amps(easee))
    assert len(easee) == before and load.raises_held
    await wait(hass, freezer, 20, 9800, amps(easee))
    assert len(easee) == before + 1


async def test_charger_pause_after_429(hass, load_entry, easee, freezer):
    load = load_entry.runtime_data.load
    await meter(hass, 3000, 31)
    await wait(hass, freezer, 20, 3000, amps(easee))
    calls = []

    async def fail(call):
        calls.append(call.data["current_p1"])
        raise HomeAssistantError("429 Too Many Requests")

    hass.services.async_register("easee", "set_circuit_dynamic_limit", fail)
    await wait(hass, freezer, 20, 3500, amps(easee))
    assert len(calls) == 1
    assert load.charger_paused_until is not None
    await wait(hass, freezer, 60, 3800, amps(easee))
    assert len(calls) == 1  # venter 5 min
    # Pausen og kalltelleren overlever omstart
    sent = load.commands_last_hour()
    until = load.charger_paused_until
    assert await hass.config_entries.async_reload(load_entry.entry_id)
    await hass.async_block_till_done()
    load = load_entry.runtime_data.load
    assert load.charger_paused_until == until
    assert load.commands_last_hour() == sent
    await wait(hass, freezer, 260, 3800, amps(easee))
    assert len(calls) == 2


async def test_hour_limit_is_stable_within_band(hass, load_entry, easee, freezer):
    """Korte topper flytter ikke bilen så lenge timen holder seg i båndet."""
    freezer.move_to("2026-12-02 10:00:05+01:00")
    hass.config_entries.async_update_entry(
        load_entry,
        options={
            **load_entry.options,
            "hour_mode": "fixed",
            "hour_limit": 8.0,
            "hour_buffer": 0.5,
            "charge_stable_kwh": 1.0,
            "car_max_amps": 32,
        },
    )
    load = load_entry.runtime_data.load
    await wait(hass, freezer, 240, 2000, amps(easee))
    settled = amps(easee)
    # (7,0 kWh - brukt) over resten av timen, minus huset: rundt 20 A
    assert 15 <= settled <= 22
    assert load.adjust_cause in ("hour", "max_current")
    # En kort topp (30 s) gir ingen ny kommando
    before = len(easee)
    await wait(hass, freezer, 30, 4500, amps(easee))
    await wait(hass, freezer, 30, 2000, amps(easee))
    assert len(easee) == before
    assert load.charge_stats.held  # endringer holdt igjen, ikke sendt
    # Varig høyere forbruk: timen går over grensen, bilen ned
    # Måleren varierer litt, som en ekte HAN-måler
    for i in range(30):
        await wait(hass, freezer, 10, 5000 + i % 2, amps(easee))
    assert amps(easee) < settled
    log = load.charge_stats.as_list()
    assert log[0]["direction"] == "down" and log[0]["cause"] == "hour"
    assert log[0]["hour_estimate"] is not None
    summary = load.charge_stats.summary(dt_util.utcnow())
    assert summary["today"] == len(load.charge_stats.log)
    assert summary["per_hour"] >= 2


async def test_lagging_meters_do_not_overshoot(hass, load_entry, easee, freezer):
    """Laderen viser ny effekt før HAN: huset regnes med snittet, ikke for lavt."""
    load = load_entry.runtime_data.load
    await wait(hass, freezer, 150, 4000, 20)
    load.charger_amps = 20
    await meter(hass, 4000, 20)
    # Ny grense 26 A: Easee viser 26 A, men HAN viser fortsatt totalen med 20 A
    load.charger_amps = 26
    load._last_cmd_at = dt_util.utcnow()
    load._cmd_from_w, load._cmd_delta_w = 20 * V, 6 * V
    hass.states.async_set(
        "sensor.lader_effekt", str(26 * V), {"unit_of_measurement": "W"}
    )
    await hass.async_block_till_done()
    assert load.settling
    # Huset ville sett ut som 4000 - 6 A = 2620 W; snittet holder det på 4000
    assert load.base == pytest.approx(4000, abs=50)


async def test_tuning_learns_from_completed_hour(hass, load_entry, easee, freezer):
    load = load_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        load_entry,
        options={**load_entry.options, "hour_mode": "fixed", "hour_limit": 8.0},
    )
    freezer.move_to("2026-12-02 10:00:05+01:00")
    await wait(hass, freezer, 60, 2000, amps(easee))
    # Simuler mange justeringer i timen
    now = dt_util.utcnow()
    for i in range(10):
        load.charge_stats.add(now, 20, 19 if i % 2 else 20)
    # Måleren endrer seg litt hele tiden (som en ekte HAN-måler)
    for i in range(62):
        await wait(hass, freezer, 60, 2000 + i % 2, amps(easee))
    assert load.tuner.stable == 1.2
    assert load.stable_kwh == 1.2
    assert any(i["kind"] == "tuning" for i in load.timeline.as_list())
    # Automatikk av: innstillingen brukes
    hass.config_entries.async_update_entry(
        load_entry, options={**load_entry.options, "charge_stable_auto": False}
    )
    assert load.stable_kwh == 1.0


async def test_no_shedding_when_hour_fits_in_kwh(
    hass, load_entry, easee, freezer, calls
):
    """Mot slutten av timen: ingen utkobling når timen holder seg innenfor i kWh."""
    load = load_entry.runtime_data.load
    hass.states.async_set("sensor.lader_status", "disconnected")
    hass.config_entries.async_update_entry(
        load_entry,
        options={**load_entry.options, "hour_mode": "fixed", "hour_limit": 10.0},
    )
    freezer.move_to("2026-12-02 10:58:00+01:00")
    await wait(hass, freezer, 20, 6000)
    # Brukt 8,4 kWh, 6,75 kW det siste minuttet: timen ender rundt 8,6 kWh
    load.rotation.hour.energy = 8.4
    calls.clear()
    for i in range(12):
        await wait(hass, freezer, 5, 6750 + i % 2)
    assert load.level == 0
    assert not any(c[0] == "turn_off" for c in calls)


async def test_day_max_resets_at_midnight(hass, load_entry, freezer):
    load = load_entry.runtime_data.load
    await wait(hass, freezer, 30, 3000)
    await wait(hass, freezer, 30, 6000)
    await wait(hass, freezer, 30, 2000)
    assert load.day_max["house"] == pytest.approx(6000, abs=1)
    assert load.day_max["amps"] == pytest.approx(6000 / V, abs=0.1)
    first = load.day_max["house_t"]
    # Ny dag: starter på nytt
    day = load.day_max["day"]
    freezer.move_to("2026-12-03 12:00:05+00:00")
    await wait(hass, freezer, 30, 2500)
    assert load.day_max["day"] != day
    assert load.day_max["house"] == pytest.approx(2500, abs=1)
    assert load.day_max["house_t"] != first


async def test_gradual_shed_warmest_first_and_restore_coldest_first(
    hass, load_entry, easee, freezer, calls
):
    await load_entry.runtime_data.async_set_group("heaters", False)
    hass.states.async_set("sensor.lader_status", "disconnected")
    set_heater(hass, "climate.stue", "heat", current=21.5, target=21)
    set_heater(hass, "climate.gang", "heat", current=19, target=21)
    set_heater(hass, "climate.kjokken", "heat", current=20, target=21)
    await wait(hass, freezer, 10, 6000)
    calls.clear()
    # 650 W over: bare én ovn må ut, og det er den varmeste
    await wait(hass, freezer, 20, 11000)
    load = load_entry.runtime_data.load
    assert calls == [("turn_off", "climate.stue")]
    assert load.blocked_entities == {"climate.stue"}
    assert state(hass, "climate.gang") == "heat"
    assert load.shed_queue()[0] == "climate.gang"
    await wait(hass, freezer, 30, 10000)
    assert state(hass, "climate.gang") == "heat"
    # Mer over: neste i køen (gang), før medium (kjøkken)
    calls.clear()
    await wait(hass, freezer, 20, 11000)
    assert calls == [("turn_off", "climate.gang")]
    assert state(hass, "climate.kjokken") == "heat"
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "1"
    await wait(hass, freezer, 20, 10000)
    assert load.drop[1] == 2000  # målt for begge
    # Plass igjen: kaldeste inn først, så den neste etter kort tid
    calls.clear()
    await wait(hass, freezer, 620, 5000)
    assert calls == [("turn_on", "climate.gang")]
    # Det målte for trinnet gjelder nå bare stue
    assert load.drop.get(1, 0) < 2000
    await wait(hass, freezer, 130, 5000)
    assert ("turn_on", "climate.stue") in calls
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "0"


async def test_sleeping_bedroom_shed_last(hass, load_entry, easee, freezer, calls):
    await load_entry.runtime_data.async_set_group("heaters", False)
    hass.config_entries.async_update_entry(
        load_entry,
        options={**load_entry.options, "sleep_heaters": ["climate.stue"]},
    )
    await hass.async_block_till_done()
    hass.states.async_set("input_boolean.sover", "on")
    hass.config_entries.async_update_entry(
        load_entry,
        options={**load_entry.options, "sleep_entities": ["input_boolean.sover"]},
    )
    await hass.async_block_till_done()
    hass.states.async_set("sensor.lader_status", "disconnected")
    set_heater(hass, "climate.stue", "heat", current=21.5, target=21)
    set_heater(hass, "climate.gang", "heat", current=19, target=21)
    await wait(hass, freezer, 10, 6000)
    calls.clear()
    await wait(hass, freezer, 20, 11000)
    # Stue er soverom der noen sover: gang ut selv om den er kaldere
    assert calls == [("turn_off", "climate.gang")]


async def test_gradual_shed_continues_on_last_level(
    hass, load_entry, easee, freezer, calls
):
    # Uten bereder er medium siste trinn. Når kjøkken (medium) er ute og
    # gang (lav) fortsatt står på, må gang også kunne kobles ut.
    await load_entry.runtime_data.async_set_group("heaters", False)
    hass.states.async_set("sensor.lader_status", "disconnected")
    set_heater(hass, "climate.stue", "heat", current=21.5, target=21)
    set_heater(hass, "climate.gang", "heat", current=19, target=21)
    set_heater(hass, "climate.kjokken", "heat", current=20, target=21)
    await wait(hass, freezer, 10, 6000)
    load = load_entry.runtime_data.load
    load.level = 2
    load.shed = {1: ["climate.stue"], 2: ["climate.kjokken"]}
    load.snapshot = {1: ["climate.stue"], 2: ["climate.kjokken"]}
    hass.states.async_set("climate.stue", "off")
    hass.states.async_set("climate.kjokken", "off")
    calls.clear()
    await wait(hass, freezer, 60, 11000)
    assert ("turn_off", "climate.gang") in calls
    assert "climate.gang" in load.blocked_entities


async def test_emergency_sheds_partly_shed_levels(
    hass, load_entry, easee, freezer, calls
):
    # Alle trinn telt som ute, men gang (lav) står fortsatt på: nødstopp tar den
    await load_entry.runtime_data.async_set_group("heaters", False)
    hass.states.async_set("sensor.lader_status", "disconnected")
    set_heater(hass, "climate.gang", "heat", current=19, target=21)
    await wait(hass, freezer, 10, 6000)
    load = load_entry.runtime_data.load
    load.level = 2
    load.shed = {1: ["climate.stue"], 2: ["climate.kjokken"]}
    load.snapshot = {1: ["climate.stue"], 2: ["climate.kjokken"]}
    hass.states.async_set("climate.stue", "off")
    hass.states.async_set("climate.kjokken", "off")
    calls.clear()
    await meter(hass, 14000)
    assert ("turn_off", "climate.gang") in calls
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "2"


async def test_sleeping_bedroom_shed_after_higher_levels(
    hass, load_entry, easee, freezer, calls
):
    # Stue (lav) er soverom der noen sover: kjøkken (medium) kobles ut først
    await load_entry.runtime_data.async_set_group("heaters", False)
    hass.config_entries.async_update_entry(
        load_entry,
        options={
            **load_entry.options,
            "sleep_heaters": ["climate.stue"],
            "sleep_entities": ["input_boolean.sover"],
        },
    )
    await hass.async_block_till_done()
    hass.states.async_set("input_boolean.sover", "on")
    hass.states.async_set("sensor.lader_status", "disconnected")
    set_heater(hass, "climate.stue", "heat", current=21.5, target=21)
    set_heater(hass, "climate.gang", "off", current=19, target=21)
    set_heater(hass, "climate.kjokken", "heat", current=20, target=21)
    await wait(hass, freezer, 10, 6000)
    load = load_entry.runtime_data.load
    assert load.shed_queue() == ["climate.kjokken", "climate.stue"]
    calls.clear()
    await wait(hass, freezer, 20, 11000)
    assert calls == [("turn_off", "climate.kjokken")]
    assert state(hass, "climate.stue") == "heat"
    assert state(hass, f"sensor.{P}_laststyring_trinn") == "2"
    # Fortsatt over: nå er det bare soverommet igjen
    calls.clear()
    await wait(hass, freezer, 30, 11000)
    assert calls == [("turn_off", "climate.stue")]
