"""Panelet tegner hver side og fane uten JavaScript-feil (node og jsdom).

Fanger feil som bare viser seg i nettleseren, som da Innstillinger ikke
åpnet (3.66.0–3.68.0). Hoppes over uten node og jsdom: `npm install jsdom`.
"""

import json
from pathlib import Path
import shutil
import subprocess

from homeassistant.helpers.json import JSONEncoder
import pytest

from .test_extras import full_entry, tick  # noqa: F401 - fikstur
from .test_load import load_entry  # noqa: F401 - fikstur

ROOT = Path(__file__).parent.parent
PANEL = ROOT / "custom_components" / "effektstyring" / "frontend" / "effektstyring-panel.js"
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


async def test_panel_renders_full_setup(hass, full_entry, freezer, hass_ws_client, tmp_path):  # noqa: F811
    for _ in range(3):
        await tick(hass, freezer)
    full_entry.runtime_data.load._send("🚨 Sikring truet", "56 A.", kind="fuse")
    await _render(hass, hass_ws_client, tmp_path)


async def test_panel_renders_load_only(hass, load_entry, hass_ws_client, tmp_path):  # noqa: F811
    await _render(hass, hass_ws_client, tmp_path)


async def test_panel_renders_basic(hass, entry, hass_ws_client, tmp_path):
    await _render(hass, hass_ws_client, tmp_path)
