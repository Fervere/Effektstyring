"""Enhetstester for revisjonsfikser: SensorHealth, brannstopp og load_level."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.effektstyring.const import DOMAIN
from custom_components.effektstyring.health import Missing, SensorHealth
from custom_components.effektstyring.sensor import _load_level_attrs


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
        new, back = health.check(dt_util.utcnow())
        assert [m.entity_id for m in new] == ["sensor.midlertidig"]
        assert back == []
        assert "binary_sensor.royk_kjeller" not in health.active

        # Fjern kilden fra oppsettet: skal ryddes uten å meldes som «tilbake».
        health.load.soc_source = None
        new2, back2 = health.check(dt_util.utcnow())
        assert new2 == []
        assert back2 == []
        assert "sensor.midlertidig" not in health.active


async def test_fire_stop_turns_off_floors_and_comfort(hass, full_entry, freezer):
    """Brannalarm slår av gulvvarme og varmepumpe i tillegg til ovner, bereder og bil."""
    entry = full_entry
    rotation = entry.runtime_data
    load = rotation.load

    hass.states.async_set("climate.gulv_bad", "heat", {"current_temperature": 21.0})
    hass.states.async_set("climate.vp", "heat", {"current_temperature": 21.0})
    rotation.floors = {"climate.gulv_bad": "sensor.gulv_w"}
    load.water._last_switch = None

    turned_off = []
    original_switch = load._switch

    async def capture_switch(service, entity_ids):
        if service == "turn_off":
            turned_off.extend(entity_ids)
        await original_switch(service, entity_ids)

    load._switch = capture_switch
    rotation.fire = True
    await load._fire_stop(dt_util.utcnow())

    assert "climate.gulv_bad" in turned_off
    assert "climate.vp" in turned_off
    assert load.charger_amps == 0


async def test_load_level_attrs_respect_water_order_first(hass, full_entry):
    """_load_level_attrs eksponerer trinnene i load.order når water_order er first."""
    load = full_entry.runtime_data.load
    load._order_first = True
    load.shed = {1: ["input_boolean.bereder"]}
    load.shed_w = {"input_boolean.bereder": 2000.0}
    load.level = 1

    with patch.object(
        load,
        "label_entities",
        side_effect=lambda idx: {
            1: ["input_boolean.bereder"],
            2: ["climate.stue"],
            3: ["climate.kjokken"],
        }.get(idx, []),
    ):
        attrs = _load_level_attrs(load)

    assert attrs["order"] == ["water", "low", "medium"]
    assert attrs["water"] == ["input_boolean.bereder"]
    assert attrs["low"] == ["climate.stue"]
    assert attrs["medium"] == ["climate.kjokken"]
    assert attrs["shed_w"] == {"input_boolean.bereder": 2000.0}
