"""Oppsettet på innstillingssiden: samme felt og regler som «Konfigurer på nytt»."""

import json
from pathlib import Path

from .conftest import set_heater
from .test_extras import full_entry  # noqa: F401 - fikstur
from .test_load import load_entry  # noqa: F401 - fikstur

NB = json.loads(
    (
        Path(__file__).parent.parent
        / "custom_components/effektstyring/translations/nb.json"
    ).read_text()
)


async def info(client):
    await client.send_json_auto_id({"type": "effektstyring/info"})
    reply = await client.receive_json()
    assert reply["success"], reply
    return reply["result"]["entries"][0]["settings"]["setup"]


async def save(hass, client, entry, **changes):
    await client.send_json_auto_id(
        {"type": "effektstyring/setup", "entry_id": entry.entry_id, "changes": changes}
    )
    reply = await client.receive_json()
    await hass.async_block_till_done()
    return reply


async def test_fields_have_values_and_texts(
    hass,
    full_entry,  # noqa: F811
    hass_ws_client,
):
    client = await hass_ws_client(hass)
    hass.states.async_set(
        "select.vifte", "Trinn 1", {"options": ["Trinn 1", "Trinn 2"]}
    )
    reply = await save(hass, client, full_entry, vent_fan="select.vifte")
    assert reply["success"], reply
    setup = await info(client)
    fields = {f["key"]: f for f in setup["fields"]}
    assert fields["heaters"]["value"] == full_entry.data["heaters"]
    assert fields["house_power"]["device_class"] == ["power"]
    assert fields["fuse_amps"]["value"] == 50
    assert fields["comfort_entity"]["topic"] == "varmepumpe"
    # Trinnene er foreslått fra viften
    assert fields["vent_home_option"]["value"] == "Trinn 2"
    for field in setup["fields"]:
        assert field["key"] in NB["config"]["step"][field["step"]]["data"], field["key"]
    # Alt i oppsettet kan endres her eller på Ferie-fanen
    asked = {
        key
        for name, step in NB["config"]["step"].items()
        if name.startswith("re_") and name != "re_vacation"
        for key in step.get("data", {})
    }
    assert asked == set(fields)


async def test_change_add_and_remove(
    hass,
    full_entry,  # noqa: F811
    hass_ws_client,
):
    client = await hass_ws_client(hass)
    heaters = full_entry.data["heaters"]
    set_heater(hass, "climate.ny", "heat", current=20.0, target=21.0)
    reply = await save(
        hass,
        client,
        full_entry,
        heaters=[*heaters[1:], "climate.ny"],
        heater_power={"climate.ny": "sensor.ny_w", heaters[0]: "sensor.borte"},
        openings={"climate.ny": ["binary_sensor.dor"]},
        fuse_amps=63,
        soc_sensor=None,
    )
    assert reply["success"], reply
    data = full_entry.data
    assert data["heaters"] == [*heaters[1:], "climate.ny"]
    assert data["heater_power"] == {"climate.ny": "sensor.ny_w"}
    assert data["openings"] == {"climate.ny": ["binary_sensor.dor"]}
    assert data["fuse_amps"] == 63
    assert "soc_sensor" not in data
    # Lastet på nytt med det nye oppsettet, og resten er urørt
    assert "climate.ny" in full_entry.runtime_data.heaters
    assert data["house_power"] == "sensor.hus"


async def test_bad_changes_are_refused(
    hass,
    full_entry,  # noqa: F811
    hass_ws_client,
):
    client = await hass_ws_client(hass)
    before = dict(full_entry.data)
    for changes in (
        {"heaters": []},
        {"heaters": ["light.stue"]},
        {"charger_status": None},
        {"fuse_amps": 500},
        {"fuse_amps": None},
        {"finnes_ikke": 1},
        {"openings": ["binary_sensor.dor"]},
    ):
        reply = await save(hass, client, full_entry, **changes)
        assert not reply["success"], changes
        assert dict(full_entry.data) == before


async def test_removing_the_fan_removes_its_details(
    hass,
    full_entry,  # noqa: F811
    hass_ws_client,
):
    client = await hass_ws_client(hass)
    hass.states.async_set("select.vifte", "1", {"options": ["1", "2"]})
    await save(hass, client, full_entry, vent_fan="select.vifte")
    assert full_entry.data["vent_away_option"] == "1"
    assert (await save(hass, client, full_entry, vent_fan=None))["success"]
    assert not [
        k for k in full_entry.data if k.startswith("vent_") and k != "vent_power"
    ]
