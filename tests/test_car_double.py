"""Laderen og bilens egen måling av ladingen skal ikke telles hver for seg."""

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest

from .test_extras import full_entry  # noqa: F401 - fikstur
from .test_load import load_entry  # noqa: F401 - fikstur


async def test_car_power_is_not_a_second_consumer(hass, full_entry):  # noqa: F811
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=full_entry.entry_id, identifiers={("test", "bil")}
    )
    registry = er.async_get(hass)
    ids = {
        name: registry.async_get_or_create(
            "sensor", "test", name, suggested_object_id=name, device_id=device.id
        ).entity_id
        for name in ("bil_soc", "bil_lading")
    }
    data = {
        **full_entry.data,
        "soc_sensor": ids["bil_soc"],
        "consumers": [ids["bil_lading"], "sensor.vask"],
    }
    hass.config_entries.async_update_entry(full_entry, data=data)
    await hass.async_block_till_done()
    c = full_entry.runtime_data
    assert c.load.charger_power_source
    names = c.consumers()
    assert "charger" in names
    assert "sensor.vask" in names
    assert ids["bil_lading"] not in names
    # Det som alt er talt dobbelt, legges tilbake i resten
    old = {
        "charger": {"kwh": 5.0, "kr": 5.0},
        ids["bil_lading"]: {"kwh": 4.0, "kr": 4.0},
        "rest": {"kwh": 1.0, "kr": 1.0},
    }
    c.cost.use_months = {"2026-12": old}
    c.cost.fold(c.car_doubles())
    assert old == {
        "charger": {"kwh": 5.0, "kr": 5.0},
        "rest": {"kwh": pytest.approx(5.0), "kr": pytest.approx(5.0)},
    }


async def test_car_power_counts_without_charger_power(hass, load_entry):  # noqa: F811
    c = load_entry.runtime_data
    c.load.charger_power_source = None
    assert c.car_doubles() == set()
