"""Tester for revisjonsfiksene."""

from __future__ import annotations

import ast
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.effektstyring.health import GRACE_OTHER, Missing, SensorHealth
from custom_components.effektstyring.sensor import _load_level_attrs
from custom_components.effektstyring.tariff import evaluate, tier_of

from .conftest import set_heater
from .test_extras import full_entry, tick  # noqa: F401 - fikstur
from .test_heaterlist import H, on, setup_list, step

TIERS = [2, 5, 10, 15, 20]
PRICES = [150, 250, 400, 650, 900, 1150]
FLOOR = "climate.gulv_bad"


def _make_health(hass, *, smoke_sensors=None, floors=None, comfort_entity=None):
    rotation = SimpleNamespace(
        house_source="sensor.hus",
        heaters={},
        smoke_sensors=list(smoke_sensors or []),
        ventilation=SimpleNamespace(configured=False),
        floors=dict(floors or {}),
    )
    water = SimpleNamespace(
        entity_id=None,
        power_source=None,
        temp_source=None,
    )
    comfort = SimpleNamespace(entity=comfort_entity)
    load = SimpleNamespace(
        hass=hass,
        rotation=rotation,
        current_source="sensor.l1",
        voltage_source=None,
        charger_power_source=None,
        charger_status=None,
        soc_source=None,
        workday_source=None,
        price_source=None,
        cap_source=None,
        water=water,
        comfort=comfort,
        option=lambda _key: False,
    )
    return SensorHealth(load)


async def test_sensor_health_store_and_restore(hass):
    """Aktive mangler og tidspunkt overlever lagring og gjenoppretting."""
    health = _make_health(hass)
    since = dt_util.utcnow() - timedelta(minutes=20)
    health.active["sensor.soc"] = Missing(
        "sensor.soc", "Batterinivå", "Ingen SOC", since
    )
    health._since["sensor.soc"] = since

    stored = health.as_store()
    assert "sensor.soc" in stored

    restored = _make_health(hass)
    restored.restore({"bad": "not-a-dict", **stored})
    assert list(restored.active) == ["sensor.soc"]
    assert restored.active["sensor.soc"].since == since
    assert restored._since["sensor.soc"] == since


async def test_sensor_health_skips_tts_smoke_and_removed_sources(hass):
    """Røykvarslere i TTS-soner med ev_pa utelates; fjernede kilder ryddes stille."""
    tts_entry = MockConfigEntry(
        domain="tts_soner",
        title="TTS-soner",
        state=ConfigEntryState.LOADED,
        options={
            "ev_pa": True,
            "brann_sensorer": ["binary_sensor.royk_kjeller"],
        },
    )
    tts_entry.add_to_hass(hass)
    hass.states.async_set("binary_sensor.royk_kjeller", "unavailable")
    hass.states.async_set("sensor.hus", "1000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.l1", "4.3", {"unit_of_measurement": "A"})
    hass.states.async_set("sensor.midlertidig", "unavailable")

    health = _make_health(hass, smoke_sensors=["binary_sensor.royk_kjeller"])
    health.load.soc_source = "sensor.midlertidig"
    health._started = dt_util.utcnow() - timedelta(hours=1)

    with patch(
        "custom_components.effektstyring.health.tts_fire_sensors",
        return_value=["binary_sensor.royk_kjeller"],
    ):
        # Mangler fra nå: varsles først når ventetiden er over
        now = dt_util.utcnow()
        assert health.check(now) == ([], [])
        new, back = health.check(now + timedelta(seconds=GRACE_OTHER))
        assert [m.entity_id for m in new] == ["sensor.midlertidig"]
        assert back == []
        assert "binary_sensor.royk_kjeller" not in health.active

        # Fjern kilden fra oppsettet: skal ryddes uten å meldes som «tilbake».
        health.load.soc_source = None
        new2, back2 = health.check(dt_util.utcnow())
        assert new2 == []
        assert back2 == []
        assert "sensor.midlertidig" not in health.active


def _floor(hass, c):
    """Gulvvarme på badet, slik oppsettet ville gitt."""
    hass.states.async_set(
        FLOOR, "heat", {"current_temperature": 21.0, "temperature": 24.0}
    )
    hass.states.async_set("sensor.gulv_w", "0", {"unit_of_measurement": "W"})
    c.floors = {FLOOR: "sensor.gulv_w"}


async def test_fire_stop_turns_off_floors_and_comfort(
    hass,
    full_entry,  # noqa: F811
    calls,
    freezer,
):
    """Brannalarm slår av gulvvarme og varmepumpe, og gjenoppretting slår dem på."""
    c = full_entry.runtime_data
    load = c.load
    _floor(hass, c)
    await c.floor_alt.async_set_floors(c.floors)
    assert load.comfort.entity == "climate.vp"

    c.data["smoke_sensors"] = ["binary_sensor.royk"]
    hass.states.async_set("binary_sensor.royk", "on", {"device_class": "smoke"})
    for _ in range(3):
        await tick(hass, freezer, 30)
    assert c.fire
    assert hass.states.get(FLOOR).state == "off"
    assert hass.states.get("climate.vp").state == "off"
    assert load.charger_amps == 0
    # Overlever en omstart midt i alarmen
    assert load._as_dict()["fire_off"] == [FLOOR, "climate.vp"]

    # Minutt-tikkene under alarmen rører ikke gulvet, heller ikke direkte kall
    f = c.floor_alt.floors[FLOOR]
    f.normal, f.waiting_since, f.lowered_to = 26.0, dt_util.utcnow(), 24.0
    calls.clear()
    for _ in range(3):
        await tick(hass, freezer, 60)
    await c._floor_step(dt_util.utcnow(), True, set())
    await c.floor_alt.async_step(dt_util.utcnow(), False)
    assert not [x for x in calls if x[1] == FLOOR]
    f.normal, f.waiting_since, f.lowered_to = 24.0, None, None

    hass.states.async_set("binary_sensor.royk", "off", {"device_class": "smoke"})
    await c.async_fire_reset()
    await hass.async_block_till_done()
    assert hass.states.get(FLOOR).state == "heat"
    assert hass.states.get("climate.vp").state == "heat"
    assert load.fire_off == []


async def test_hot_floor_is_turned_off(hass, full_entry, calls, freezer):  # noqa: F811
    """Brannfare ved en gulvvarme (ikke i ovnslisten): av, og på igjen etterpå."""
    c = full_entry.runtime_data
    _floor(hass, c)
    c.vacation.entities = lambda: [FLOOR]
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "fire_temp": 50}
    )
    hass.states.async_set(FLOOR, "heat", {"current_temperature": 60.0})
    now = dt_util.utcnow()
    await c._check_hot(now)
    await c._check_hot(now + timedelta(seconds=60))
    assert ("turn_off", FLOOR) in calls
    assert c.hot_rooms() == [(FLOOR, 60.0)]

    hass.states.async_set(FLOOR, "off", {"current_temperature": 21.0})
    calls.clear()
    c.fire = True
    await c._check_hot(now + timedelta(seconds=120))
    await c._check_hot(now + timedelta(seconds=900))
    assert not calls  # ingenting slås på under brannalarm
    c.fire = False
    await c._check_hot(now + timedelta(seconds=960))
    assert calls == [("turn_on", FLOOR)]


async def test_load_level_attrs_respect_water_order_first(
    hass,
    full_entry,  # noqa: F811
    freezer,
):
    """Attributtene følger rekkefølgen når berederen er valgt først."""
    load = full_entry.runtime_data.load
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "water_order": "first"}
    )
    await tick(hass, freezer)
    names = {1: ["input_boolean.bereder"], 2: ["climate.stue"], 3: ["climate.kjokken"]}
    with patch.object(load, "label_entities", side_effect=lambda i: names.get(i, [])):
        attrs = _load_level_attrs(load)
    assert attrs["order"] == ["water", "low", "medium"]
    assert attrs["water"] == ["input_boolean.bereder"]
    assert attrs["low"] == ["climate.stue"]
    assert attrs["medium"] == ["climate.kjokken"]


# ------------------------------------------------------------------ kapasitetsledd


@pytest.mark.parametrize(
    ("value", "tier"),
    [(1.999, 0), (2.0, 1), (4.999, 1), (5.0, 2), (9.999, 2), (10.0, 3), (20.0, 5)],
)
def test_tier_limit_belongs_to_the_tier_above(value, tier):
    assert tier_of(value, TIERS) == tier


@pytest.mark.parametrize("limit", [2.0, 10.0])
def test_hour_allows_stays_below_the_limit(limit):
    """Timen den tillater, holder faktisk trinnet; ett hundredels hakk til gjør ikke."""
    peaks = {"2026-12-01": limit, "2026-12-02": limit}
    target = TIERS.index(limit)
    today = "2026-12-03"
    status = evaluate(peaks, 0, today, TIERS, PRICES, max_tier=target)
    assert status.hour_allows == round(limit - 0.01, 2)
    after = evaluate(peaks, status.hour_allows, today, TIERS, PRICES)
    assert after.tier == target
    assert evaluate(peaks, limit, today, TIERS, PRICES).tier == target + 1


def test_hour_allows_rounds_down():
    peaks = {"2026-12-01": 4.993, "2026-12-02": 4.994, "2026-12-03": 1}
    status = evaluate(peaks, 0, "2026-12-04", TIERS, PRICES)
    assert status.hour_allows == 5.0  # aldri over trinngrensen for én time
    peaks = {"2026-12-01": 5.503, "2026-12-02": 5.501, "2026-12-03": 1}
    status = evaluate(peaks, 0, "2026-12-04", TIERS, PRICES)
    assert status.hour_allows == 3.99  # 3,996 ville blitt 4,00 med vanlig avrunding


# ------------------------------------------------------------------ frigjort effekt


@pytest.mark.parametrize(("sensor", "drop"), [("sensor.stue_w", 1200), (None, 3000)])
async def test_drop_is_capped_by_measured_loads(
    hass,
    full_entry,  # noqa: F811
    sensor,
    drop,
):
    """Noe annet slo seg av samtidig: teller ikke som frigjort av målte laster."""
    c = full_entry.runtime_data
    load = c.load
    c.heaters["climate.stue"].power_source = sensor
    now = dt_util.utcnow()
    load.level, load.allowed = 1, 10000
    load.shed = {1: ["climate.stue"], 2: ["climate.kjokken"]}
    load.shed_w = {"climate.stue": 1200, "climate.kjokken": 900}
    load._last_shed = now - timedelta(seconds=30)
    load._drop_check = (1, 8000, 0.0)
    load._check_drop(now, 5000)
    assert load.drop[1] == drop


# ------------------------------------------------------------------ bytte av ovn


async def test_swap_when_thermostat_reports_off_late(hass, calls, freezer):
    """Termostaten melder «av» først etter kallet: neste ovn på med en gang da."""
    entry = await setup_list(hass, calls, list_swap="deviation", list_swap_diff=1.0)
    await step(hass, freezer, entry)
    await step(hass, freezer, entry)

    async def slow(call):
        calls.append(("turn_off", call.data["entity_id"]))

    hass.services.async_register("climate", "turn_off", slow)
    set_heater(hass, "climate.kjokken", "off", current=17.0, target=21.0)
    set_heater(hass, "climate.stue", "heat", current=20.6, target=21.0)
    await step(hass, freezer, entry, seconds=600)
    assert calls[-1] == ("turn_off", "climate.stue")
    assert "climate.kjokken" not in on(hass)
    freezer.tick(3)
    set_heater(hass, "climate.stue", "off", current=20.6, target=21.0)
    await hass.async_block_till_done()
    assert on(hass) == ["climate.gang", "climate.kjokken"]
    assert set(on(hass)) < set(H)


# ------------------------------------------------------------------ syntaks


def test_syntax_works_on_python_312():
    """F.eks. «except A, B:» uten parenteser krever Python 3.14."""
    root = Path(__file__).parent.parent / "custom_components" / "effektstyring"
    for path in root.rglob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"), str(path), feature_version=(3, 12))


async def test_comfort_waits_for_fire_alarm(hass, full_entry, calls, freezer):  # noqa: F811
    """Komfortplan og nattsenk rører ikke varmepumpen under brann, men tar det igjen."""
    c = full_entry.runtime_data
    comfort = c.load.comfort
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "comfort_enabled": True}
    )
    c.data["smoke_sensors"] = ["binary_sensor.royk"]
    hass.states.async_set("binary_sensor.royk", "on", {"device_class": "smoke"})
    for _ in range(3):
        await tick(hass, freezer, 30)
    assert c.fire
    calls.clear()

    def pump():
        return [x for x in calls if x[1] == comfort.entity]

    await comfort._apply_point_locked(0)
    current = comfort._current(comfort.entity)
    comfort.active = True
    comfort.base = {comfort.entity: current + 2}
    comfort.lowered = {comfort.entity: current}
    await comfort.async_cancel()  # nattsenk slått av under alarmen
    assert pump() == []
    assert comfort.lowered  # huskes til etterpå
    assert comfort.as_dict()["missed"]  # også over en omstart
    comfort.lowered, comfort.base = {}, {}

    hass.states.async_set("binary_sensor.royk", "off", {"device_class": "smoke"})
    await c.async_fire_reset()
    await hass.async_block_till_done()
    assert [x[0] for x in pump()] == ["turn_on", "set_temperature"]
    assert comfort._current(comfort.entity) == comfort.scheduled_temp()
    assert not comfort.as_dict()["missed"]


async def test_no_heat_warning_not_during_fire(hass, full_entry, freezer):  # noqa: F811
    """Pumpen er slått av med vilje: ikke meld at den ikke varmer."""
    c = full_entry.runtime_data
    comfort = c.load.comfort
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "comfort_enabled": True}
    )
    hass.states.async_set(
        comfort.entity, "heat", {"current_temperature": 15.0, "temperature": 22.0}
    )
    c.fire = True
    comfort._check_heating(dt_util.utcnow())
    freezer.tick(timedelta(hours=1))
    comfort._check_heating(dt_util.utcnow())
    assert not comfort._cold_warned
    c.fire = False
    comfort._check_heating(dt_util.utcnow())
    freezer.tick(timedelta(hours=1))
    comfort._check_heating(dt_util.utcnow())
    assert comfort._cold_warned
