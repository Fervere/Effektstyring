"""Tester for veiviseren."""

from homeassistant.data_entry_flow import FlowResultType, InvalidData
import pytest

from custom_components.effektstyring.config_flow import OPTION_SECTIONS
from custom_components.effektstyring.const import DEFAULTS, DOMAIN

from .conftest import A, B


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})


async def groups(hass, name, group_a, group_b):
    """Steg 1 (navn og gruppe A) og steg 2 (gruppe B)."""
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": name, "group_a": group_a}
    )
    assert result["step_id"] == "group_b"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"group_b": group_b}
    )


async def test_full_flow(hass, calls):
    result = await groups(hass, "Hytta", A, B)
    assert result["step_id"] == "sensors"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "heater_power"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "load"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"fuse_amps": 50}
    )
    assert result["step_id"] == "charger"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "extras"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Hytta"
    await hass.async_block_till_done()
    assert hass.states.get("sensor.hytta_status").state == "running"
    assert hass.states.get("binary_sensor.hytta_effekttopp_fare") is None


async def test_validation(hass, entry):
    # Gruppe A: tom, eller ovner fra en annen oppføring (finnes ikke i listen)
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "To", "group_a": []}
    )
    assert result["errors"] == {"base": "empty_group"}
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": "To", "group_a": [A[0]]}
        )
    # Gruppe B: ovnene i A og i andre oppføringer er tatt ut av listen
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "To", "group_a": ["climate.x"]}
    )
    selector = result["data_schema"].schema["group_b"]
    assert set(selector.config["exclude_entities"]) == {"climate.x", *A, *B}
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"group_b": ["climate.x"]}
        )
    # Tom gruppe B er lov: alle ovnene styres som én liste
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"group_b": []}
    )
    assert result["step_id"] == "sensors"


async def test_options(hass, entry):
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "charge_mode": "on",
            "notify_service": "notify.mobile_app_gammel",
        },
    )
    result = await hass.config_entries.options.async_init(entry.entry_id)
    # Gammel enkeltmottaker foreslås i «Alle varsler»
    notify = next(
        v for k, v in result["data_schema"].schema.items() if str(k) == "notify"
    ).schema.schema
    suggested = {str(k): (k.description or {}).get("suggested_value") for k in notify}
    assert suggested["notify_all"] == ["mobile_app_gammel"]
    values = {
        name: {
            str(k): DEFAULTS[str(k)]
            for k in fields
            if str(k) in DEFAULTS and DEFAULTS[str(k)] != ""
        }
        for name, fields in OPTION_SECTIONS.items()
    }
    values["rotation"]["interval"] = "20"
    values["limits"]["max_power"] = 8000
    values["comfort"]["setback_until"] = "04:15:00"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.option("interval") == "20"
    assert entry.runtime_data.load.option("max_power") == 8000
    assert entry.options["setback_until"] == "04:15"
    assert entry.options["notify_service"] == ""
    assert entry.options["notify_all"] == []
    # Verdier som styres fra entiteter blir ikke nullstilt
    assert entry.options["charge_mode"] == "on"


async def test_charger_validation(hass, calls):
    result = await groups(hass, "Bil", A, B)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"fuse_amps": 50}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"charger_device": "abc"}
    )
    assert result["errors"] == {"base": "charger_needs_meter"}


async def test_heater_power_found_automatically(hass, calls):
    """Alle ovner har sensor på samme enhet: steget hoppes over."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    owner = MockConfigEntry(domain="test")
    owner.add_to_hass(hass)
    devices, entities = dr.async_get(hass), er.async_get(hass)
    ga, gb = ["climate.auto1", "climate.auto2"], ["climate.auto3"]
    for heater in (*ga, *gb):
        name = heater.split(".")[1]
        device = devices.async_get_or_create(
            config_entry_id=owner.entry_id, identifiers={("test", name)}
        )
        entities.async_get_or_create(
            "climate", "test", name, device_id=device.id, suggested_object_id=name
        )
        entities.async_get_or_create(
            "sensor",
            "test",
            f"{name}_w",
            device_id=device.id,
            suggested_object_id=f"{name}_w",
            original_device_class="power",
        )
    for heater in (*ga, *gb):
        hass.states.async_set(heater, "heat", {"temperature": 21})
    result = await groups(hass, "Auto", ga, gb)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "load"
    flow = hass.config_entries.flow._progress[result["flow_id"]]
    assert flow._data["heater_power"] == {
        h: f"sensor.{h.split('.')[1]}_w" for h in (*ga, *gb)
    }


async def test_missing_power_repair(hass, entry):
    from homeassistant.components.repairs import DOMAIN as REPAIRS
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.setup import async_setup_component

    from custom_components.effektstyring.repairs import async_create_fix_flow

    issue_id = f"missing_heater_power_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.is_fixable
    assert await async_setup_component(hass, REPAIRS, {})
    flow = await async_create_fix_flow(hass, issue_id, issue.data)
    flow.hass = hass
    result = await flow.async_step_init()
    assert result["step_id"] == "confirm"
    fields = [str(k) for k in result["data_schema"].schema]
    assert set(fields) == {*A, *B}
    hass.states.async_set("sensor.stue_w", 500, {"device_class": "power"})
    result = await flow.async_step_confirm({A[0]: "sensor.stue_w"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.data["heater_power"][A[0]] == "sensor.stue_w"
    # Fortsatt noen uten: varselet står, og spør bare om de andre
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    flow = await async_create_fix_flow(hass, issue_id, issue.data)
    flow.hass = hass
    result = await flow.async_step_init()
    assert {str(k) for k in result["data_schema"].schema} == {A[1], *B}
    # Alle får sensor: varselet forsvinner
    await flow.async_step_confirm({h: "sensor.stue_w" for h in (A[1], *B)})
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
