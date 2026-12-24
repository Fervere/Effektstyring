"""Tester for veiviseren."""

from homeassistant.data_entry_flow import FlowResultType, InvalidData
import pytest

from custom_components.effektstyring.config_flow import OPTION_SECTIONS
from custom_components.effektstyring.const import DEFAULTS, DOMAIN

from .conftest import A, B


async def start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})


async def heaters(hass, name, *groups):
    """Steg 1: navn og ovner."""
    result = await start(hass)
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": name, "heaters": [h for g in groups for h in g]}
    )


async def test_full_flow(hass, calls):
    result = await heaters(hass, "Hytta", A, B)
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
    # Tom liste, eller ovner fra en annen oppføring (finnes ikke i listen)
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "To", "heaters": []}
    )
    assert result["errors"] == {"base": "empty_group"}
    selector = result["data_schema"].schema["heaters"]
    assert set(selector.config["exclude_entities"]) == {*A, *B}
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"name": "To", "heaters": [A[0]]}
        )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "To", "heaters": ["climate.x"]}
    )
    assert result["step_id"] == "sensors"


async def test_migrate_groups_to_heaters(hass, calls):
    """Versjon 1 med to grupper blir én liste med ovner."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    old = MockConfigEntry(
        domain=DOMAIN,
        data={
            "group_a": A,
            "group_b": [*B, A[0]],
            "power_a": ["sensor.a"],
            "power_b": ["sensor.b"],
            "blockers": ["input_boolean.sperre"],
            "house_power": "sensor.hus",
        },
        options={
            **DEFAULTS,
            "interval": "60",
            "pause": 30,
            "heater_mode": "groups",
            "demand": True,
            "water_power_w": 2000,
            "notify_service": "notify.mobile_app_gammel",
        },
    )
    old.add_to_hass(hass)
    assert await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done()
    assert old.version == 2
    assert old.data["heaters"] == [*A, *B]
    for key in ("group_a", "group_b", "power_a", "power_b", "blockers"):
        assert key not in old.data
    for key in ("interval", "pause", "heater_mode", "demand", "water_power_w"):
        assert key not in old.options
    assert "notify_service" not in old.options
    assert "mobile_app_gammel" in old.options["notify_to_info"]
    assert "notify_all" not in old.options
    assert old.data["house_power"] == "sensor.hus"


async def test_options(hass, entry):
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "charge_mode": "on",
        },
    )
    result = await hass.config_entries.options.async_init(entry.entry_id)
    values = {
        name: {
            str(k): DEFAULTS[str(k)]
            for k in fields
            if str(k) in DEFAULTS and DEFAULTS[str(k)] != ""
        }
        for name, fields in OPTION_SECTIONS.items()
    }
    values["rotation"]["list_budget_w"] = 2500
    values["limits"]["max_power"] = 8000
    values["comfort"]["setback_until"] = "04:15:00"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.option("list_budget_w") == 2500
    assert entry.runtime_data.load.option("max_power") == 8000
    assert entry.options["setback_until"] == "04:15"
    assert entry.options["notify_to_info"] == []
    # Verdier som styres fra entiteter blir ikke nullstilt
    assert entry.options["charge_mode"] == "on"


async def test_charger_validation(hass, calls):
    result = await heaters(hass, "Bil", A, B)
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
    result = await heaters(hass, "Auto", ga, gb)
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


async def test_reconfigure_menu(hass, entry):
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] == "menu"
    assert "re_sensors" in result["menu_options"]
    # Måling: legg til målerens teller, fjern ingenting annet
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_sensors"}
    )
    assert result["step_id"] == "re_sensors"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "house_power": "sensor.hus",
            "meter_energy": "sensor.han",
            "meter_mode": "hourly",
            "stove_power": ["sensor.platetopp"],
            "stove_devices": ["enhet"],
        },
    )
    assert result["type"] == "menu"
    # Ovner: fjern én, så effektsensorer, tilbake til menyen
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_heaters"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"heaters": A}
    )
    assert result["step_id"] == "heater_power"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "menu"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_save"}
    )
    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["meter_energy"] == "sensor.han"
    assert entry.data["stove_power"] == ["sensor.platetopp"]
    assert entry.data["stove_devices"] == ["enhet"]
    assert entry.data["heaters"] == A
    assert entry.data["house_power"] == "sensor.hus"


async def test_reconfigure_safety(hass, entry):
    hass.states.async_set("binary_sensor.royk", "off", {"device_class": "smoke"})
    hass.states.async_set("binary_sensor.dor", "off", {"device_class": "door"})
    result = await entry.start_reconfigure_flow(hass)
    assert "re_safety" in result["menu_options"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_safety"}
    )
    assert result["step_id"] == "re_safety"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"smoke_sensors": ["binary_sensor.royk"], A[0]: ["binary_sensor.dor"]},
    )
    assert result["type"] == "menu"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_save"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["smoke_sensors"] == ["binary_sensor.royk"]
    assert entry.data["openings"] == {A[0]: ["binary_sensor.dor"]}


async def test_reconfigure_vacation(hass, entry):
    result = await entry.start_reconfigure_flow(hass)
    assert "re_vacation" in result["menu_options"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_vacation"}
    )
    assert result["step_id"] == "re_vacation"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"vacation_calendar": "calendar.familie", "vacation_keyword": "ferie"},
    )
    assert result["type"] == "menu"


async def test_reconfigure_vacation_floor_asks_power(hass, entry):
    hass.states.async_set("climate.bad_gulv", "heat")
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_vacation"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"vacation_extra": ["climate.bad_gulv"]}
    )
    assert result["step_id"] == "heater_power"
    assert "climate.bad_gulv" in result["data_schema"].schema
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"climate.bad_gulv": "sensor.gulv_effekt"}
    )
    assert result["type"] == "menu"


async def test_reconfigure_ventilation_suggests_siblings(hass, entry):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    other = MockConfigEntry(domain="ahu")
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("ahu", "1")}
    )
    reg = er.async_get(hass)
    for domain, uid in [
        ("select", "ahu_viftevalg"),
        ("sensor", "ahu_varmer_kapasitet"),
        ("sensor", "ahu_t8_ute"),
        ("sensor", "ahu_tilluft_etter_varmer"),
        ("sensor", "ahu_t3_avtrekk"),
        ("binary_sensor", "ahu_filteralarm"),
    ]:
        reg.async_get_or_create(
            domain, "ahu", uid, device_id=device.id, suggested_object_id=uid
        )
    hass.states.async_set(
        "select.ahu_viftevalg",
        "Trinn 2",
        {"options": ["Trinn 1", "Trinn 2", "Trinn 3"]},
    )
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "re_ventilation"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"vent_fan": "select.ahu_viftevalg"}
    )
    assert result["step_id"] == "re_ventilation_details"
    schema = result["data_schema"].schema
    suggested = {str(k): (k.description or {}).get("suggested_value") for k in schema}
    assert suggested["vent_away_option"] == "Trinn 1"
    assert suggested["vent_home_option"] == "Trinn 2"
    assert suggested["vent_heater"] == "sensor.ahu_varmer_kapasitet"
    assert suggested["vent_outdoor"] == "sensor.ahu_t8_ute"
    assert suggested["vent_supply"] == "sensor.ahu_tilluft_etter_varmer"
    assert suggested["vent_extract"] == "sensor.ahu_t3_avtrekk"
    assert suggested["vent_filter"] == "binary_sensor.ahu_filteralarm"


async def test_migrate_notifications_to_tts_soner(hass, calls):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    old = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=3,
        data={"heaters": A, "house_power": "sensor.hus"},
        options={
            "notify_all": ["mobile_app_kv"],
            "notify_warning": ["notify.mobile_app_jobb"],
            "notify_alarm": ["mobile_app_kv", "mobile_app_sarah"],
            "notify_script": "script.smart_varsling_master",
            "notify_script_enabled": True,
            "notify_script_min": "info",
            "notify_script_fields": {"info": {"notify_sarah": True}},
            "notify_tts_alarm": True,
            "notify_persistent": "info",
            "notify_sticky": True,
        },
    )
    old.add_to_hass(hass)
    assert await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done()
    assert old.minor_version == 5
    o = old.options
    assert o["notify_to_info"] == ["mobile_app_kv"]
    assert o["notify_to_advarsel"] == ["mobile_app_kv", "mobile_app_jobb"]
    assert o["notify_to_alarm"] == [
        "mobile_app_kv",
        "mobile_app_jobb",
        "mobile_app_sarah",
    ]
    assert o["notify_speakers"] == ["alarm"]
    assert o["notify_ack"] == ["alarm"]
    for key in (
        "notify_all",
        "notify_warning",
        "notify_alarm",
        "notify_script",
        "notify_script_enabled",
        "notify_script_min",
        "notify_script_fields",
        "notify_tts_alarm",
        "notify_persistent",
        "notify_sticky",
    ):
        assert key not in o
    assert "notify_min" not in o  # mottakerlistene var i bruk


async def test_migrate_script_only_keeps_min_priority(hass, calls):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    old = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=3,
        data={"heaters": A, "house_power": "sensor.hus"},
        options={
            "notify_script": "script.min",
            "notify_script_min": "advarsel",
            "notify_tts_alarm": False,
        },
    )
    old.add_to_hass(hass)
    assert await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done()
    assert old.options["notify_min"] == "advarsel"
    assert old.options["notify_speakers"] == []
    assert old.options["notify_ack"] == []
    assert old.options["notify_to_alarm"] == []
