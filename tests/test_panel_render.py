"""Panelet tegner hver side og fane uten JavaScript-feil (node og jsdom).

Fanger feil som bare viser seg i nettleseren, som da Innstillinger ikke
åpnet (3.66.0–3.68.0). Hoppes over uten node og jsdom: `npm install jsdom`.
"""

from datetime import timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess

from homeassistant.helpers.json import JSONEncoder
from homeassistant.util import dt as dt_util
import pytest

from .test_extras import full_entry, tick  # noqa: F401 - fikstur
from .test_load import load_entry  # noqa: F401 - fikstur

ROOT = Path(__file__).parent.parent
PANEL = (
    ROOT / "custom_components" / "effektstyring" / "frontend" / "effektstyring-panel.js"
)
SCRIPT = Path(__file__).parent / "panel" / "render.mjs"


def _node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node mangler")
    found = subprocess.run(
        [node, "-e", "require.resolve('jsdom')"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if found.returncode:
        pytest.skip("jsdom mangler (npm install jsdom)")
    return node


async def _render(hass, hass_ws_client, tmp_path: Path) -> None:
    node = _node()
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "effektstyring/info"})
    msg = await client.receive_json()
    assert msg["success"]
    states = {s.entity_id: s.as_dict() for s in hass.states.async_all()}
    data = tmp_path / "data.json"
    data.write_text(
        json.dumps({"info": msg["result"], "states": states}, cls=JSONEncoder)
    )
    result = subprocess.run(
        [node, str(SCRIPT), str(PANEL), str(data)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


async def test_panel_renders_full_setup(
    hass,
    full_entry,  # noqa: F811
    freezer,
    hass_ws_client,
    tmp_path,
):
    for _ in range(3):
        await tick(hass, freezer)
    full_entry.runtime_data.load._send("🚨 Sikring truet", "56 A.", kind="fuse")
    # «Lager mat» har vært brukt: kortet med statistikk vises
    now = dt_util.utcnow()
    full_entry.runtime_data.cooking.stats.sessions = [
        {
            "start": (now - timedelta(days=d, hours=2)).isoformat(),
            "seconds": seconds,
            "automatic": auto,
            "peak_w": 9800,
            "stove_kwh": kwh,
            "charger_s": 0.0,
            "water_s": water,
            "heaters_s": water / 2,
        }
        for d, seconds, auto, kwh, water in (
            (9, 3600, False, None, 0.0),
            (2, 5400, True, 3.2, 2400.0),
            (0, 2700, True, 1.4, 0.0),
        )
    ]
    await _render(hass, hass_ws_client, tmp_path)


async def test_panel_renders_load_only(hass, load_entry, hass_ws_client, tmp_path):  # noqa: F811
    await _render(hass, hass_ws_client, tmp_path)


async def test_panel_renders_basic(hass, entry, hass_ws_client, tmp_path):
    await _render(hass, hass_ws_client, tmp_path)


async def test_panel_renders_vacation(
    hass,
    full_entry,  # noqa: F811
    freezer,
    hass_ws_client,
    tmp_path,
):
    """Ferie-fanen med en tur som pågår og en som er ferdig."""
    hass.config_entries.async_update_entry(
        full_entry,
        options={
            **full_entry.options,
            "vacation_water": "cheap",
            "price_agreement": "spot",
            "vacation_devices": {
                "climate.stue": {"type": "pump"},
                "climate.gang": {"type": "heater", "pumped": True},
            },
        },
    )
    vac = full_entry.runtime_data.vacation
    now = dt_util.utcnow()
    trip = vac.add_trip("Hytta", now - timedelta(days=2), now + timedelta(days=3))
    day = {"normal": 48.0, "used": 20.0, "kr": 28.0}
    vac.saving = {
        "id": trip.id,
        "base": {},
        "until": now.isoformat(),
        "days": {"2026-12-01": day, "2026-12-02": day},
        "by": {"water": 9.0, "charger": -2.0},
        "priced": True,
    }
    vac.history = [
        {
            "id": "a",
            "name": "Høstferie",
            "start": (now - timedelta(days=60)).isoformat(),
            "end": (now - timedelta(days=55)).isoformat(),
            "days": 5.0,
            "saved_kwh": 90.0,
            "counting": True,
            "saved_kr": None,
            "devices": {},
        }
    ]
    await tick(hass, freezer)
    if keep := os.environ.get("PANEL_DATA"):  # data for å se på siden i en nettleser
        tmp_path = Path(keep)
    await _render(hass, hass_ws_client, tmp_path)
