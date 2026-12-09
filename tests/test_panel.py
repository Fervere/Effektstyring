"""Tester for siden i menyen og websocket-API-et."""

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.effektstyring.const import DOMAIN

from .test_extras import full_entry, tick  # noqa: F401
from .test_load import meter

P = "effektstyring"


async def test_ws_info(hass, full_entry, freezer):  # noqa: F811
    from custom_components.effektstyring.panel import ws_info

    await tick(hass, freezer, 10, 3000, 16)
    connection = MagicMock()
    ws_info(hass, connection, {"id": 1, "type": f"{DOMAIN}/info"})
    connection.send_result.assert_called_once()
    msg_id, result = connection.send_result.call_args.args
    assert msg_id == 1
    # Svaret må kunne sendes som JSON
    json.dumps(result)
    entry = result["entries"][0]
    assert entry["title"] == "Effektstyring"
    e = entry["entities"]
    assert e["allowed_power"] == f"sensor.{P}_tillatt_effekt"
    assert e["charge_finish"] == f"sensor.{P}_ferdig_ladet"
    assert e["climate.stue_deviation"] == f"sensor.{P}_stue_avvik"
    # Alle entiteter i kartet finnes
    assert all(hass.states.get(x) is not None for x in e.values())
    assert {h["entity_id"] for h in entry["heaters"]} == {
        "climate.stue",
        "climate.kjokken",
        "climate.gang",
    }
    c = entry["charging"]
    assert c["kwh_left"] is not None and c["kw"] > 0
    assert c["finish"] is not None
    assert entry["water"]["reason"]
    assert entry["comfort"]["points"][0]["time"] == "05:00"
    assert entry["tariff"]["label"]
    # Hva bruker strøm nå: grupper og resten av huset
    now = entry["power_now"]
    assert now["house"] > 0
    assert now["rest"] is not None and now["rest"] >= 0
    keys = {g["key"] for g in now["groups"]}
    assert "charger" in keys
    assert sum(g["w"] for g in now["groups"]) + now["rest"] >= now["house"] - 1
    if path := os.environ.get("PANEL_FIXTURE"):
        states = {
            s.entity_id: {"state": s.state, "attributes": dict(s.attributes)}
            for s in hass.states.async_all()
        }
        Path(path).write_text(
            json.dumps({"info": result, "states": states}, default=str, indent=1)
        )


async def test_charge_finish_and_cost(hass, full_entry, freezer):  # noqa: F811
    hass.states.async_set("sensor.pris", "1.25")
    load = full_entry.runtime_data.load
    load.price_source = "sensor.pris"
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, "target_soc": 80}
    )
    await meter(hass, 3000, 16)
    await tick(hass, freezer, 10, 3000, 16)
    # 30 % av 78 kWh / 0,9 = 26 kWh; 16 A * 230 V = 3,68 kW -> ca. 7 t
    assert load.charge_kwh_left == 26.0
    assert load.charge_cost == 32.5
    finish = load.charge_finish
    hours = (finish - freezer_now()).total_seconds() / 3600
    assert 7.0 <= hours <= 7.2
    assert finish.minute % 5 == 0


def freezer_now():
    from homeassistant.util import dt as dt_util

    return dt_util.utcnow()


async def test_panel_registered_once_and_removed(hass):
    from custom_components.effektstyring import panel

    hass.config.components.add("frontend")
    hass.http = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    with (
        patch.object(panel.panel_custom, "async_register_panel", AsyncMock()) as reg,
        patch.object(panel.frontend, "async_remove_panel") as remove,
    ):
        await panel.async_setup_panel(hass, "2.3.0")
        await panel.async_setup_panel(hass, "2.3.0")
        assert reg.await_count == 1
        kwargs = reg.await_args.kwargs
        assert kwargs["frontend_url_path"] == "effektstyring"
        assert kwargs["module_url"].endswith("effektstyring-panel.js?v=2.3.0")
        assert hass.http.async_register_static_paths.await_count == 1
        panel.async_remove_panel_if_unused(hass)
        remove.assert_called_once()
    assert (panel.FRONTEND_DIR / panel.PANEL_FILE).is_file()


async def test_set_option_from_page(hass, entry, hass_ws_client):
    import pytest
    import voluptuous as vol

    from custom_components.effektstyring.panel import (
        _entry_info,
        _validate_option,
        _windows,
    )

    assert _windows("3-5, 17:00-24") == "03:00-05:00,17:00-24:00"
    assert _windows("") == ""
    with pytest.raises(vol.Invalid):
        _windows("17:00")
    # Samme regler som innstillingsdialogen
    assert _validate_option("setback_kwh", "12") == 12.0
    assert _validate_option("max_current", "40,5") == 40.5
    with pytest.raises(vol.Invalid):
        _validate_option("comfort_1_temp", 40)
    with pytest.raises(vol.Invalid):
        _validate_option("list_swap", "7")
    with pytest.raises(vol.Invalid):
        _validate_option("finnes_ikke", 1)
    assert _validate_option("comfort_1_time", "6:30") == "06:30"
    assert _validate_option("notify_to_info", ["notify.a", "b"]) == ["a", "b"]
    assert _validate_option("notify_repeat", "") == ""
    assert _validate_option("notify_enabled", False) is False
    assert _validate_option("notify_speakers", ["advarsel"]) == ["advarsel"]
    with pytest.raises(vol.Invalid):
        _validate_option("notify_alarm_speakers", "tull")

    # Siden får seksjoner, felt og verdier
    settings = _entry_info(hass, entry)["settings"]
    names = [s["name"] for s in settings["sections"]]
    assert names[0] == "rotation" and "notify" in names
    assert settings["tts_soner"] is False  # TTS-soner er ikke satt opp her
    assert settings["receivers"] == []
    assert "car" not in names  # ingen lader i dette oppsettet
    limits = next(s for s in settings["sections"] if s["name"] == "limits")
    field = next(f for f in limits["fields"] if f["key"] == "max_current")
    assert field["type"] == "number" and field["unit"] == "A"
    assert settings["values"]["max_current"] == 45.0

    client = await hass_ws_client(hass)

    async def send(key, value):
        await client.send_json_auto_id(
            {
                "type": f"{DOMAIN}/set_option",
                "entry_id": entry.entry_id,
                "key": key,
                "value": value,
            }
        )
        return await client.receive_json()

    result = await send("water_off_windows", "4-6")
    assert result["success"], result
    assert entry.options["water_off_windows"] == "04:00-06:00"
    assert (await send("max_current", 40))["success"]
    assert entry.runtime_data.load.option("max_current") == 40
    assert (await send("notify_to_advarsel", ["mobile_app_x"]))["success"]
    assert entry.options["notify_to_advarsel"] == ["mobile_app_x"]
    assert not (await send("max_current", 500))["success"]
    assert not (await send("finnes_ikke", 1))["success"]


async def test_settings_list_tts_soner_receivers(hass, full_entry):  # noqa: F811
    from homeassistant.config_entries import ConfigEntryState
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.effektstyring.panel import _entry_info

    MockConfigEntry(
        domain="tts_soner",
        options={"mottakere": ["mobile_app_kjell_vegar_mobil", "mobile_app_sarah"]},
        state=ConfigEntryState.LOADED,
    ).add_to_hass(hass)
    settings = _entry_info(hass, full_entry)["settings"]
    assert settings["tts_soner"] is True
    # Valgte som ikke lenger finnes i TTS-soner, vises fortsatt
    assert settings["receivers"] == [
        {"id": "mobile_app_kjell_vegar_mobil", "name": "Kjell vegar mobil"},
        {"id": "mobile_app_sarah", "name": "Sarah"},
        {"id": "mobile_app_test", "name": "Test"},
    ]
