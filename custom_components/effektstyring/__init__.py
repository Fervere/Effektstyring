"""Effektstyring: ovner, billading og bereder styrt mot sikring og kapasitetsledd."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_ON, STATE_OFF, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import (
    CONF_HEATERS,
    CONF_WATER_HEATER,
    DOMAIN,
    LEGACY_DATA,
    LEGACY_NOTIFY_OPTIONS,
    LEGACY_OPTIONS,
    OPT_NOTIFY_ACK,
    OPT_NOTIFY_ALARM_TO,
    OPT_NOTIFY_INFO_TO,
    OPT_NOTIFY_KINDS,
    OPT_NOTIFY_MIN,
    OPT_NOTIFY_SPEAKERS,
    OPT_NOTIFY_WARNING_TO,
    ORE_OPTIONS,
)
from .controller import RotationController
from .load import LoadController
from .notify import receiver_list
from .panel import (
    async_remove_panel_if_unused,
    async_setup_panel,
    async_setup_websocket,
)
from .repairs import async_check_heater_power, async_remove_issues

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type RotationConfigEntry = ConfigEntry[RotationController]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Registrer websocket-kommandoene for siden."""
    async_setup_websocket(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RotationConfigEntry) -> bool:
    """Start styringen."""
    controller = RotationController(hass, entry)
    controller.load = LoadController(hass, entry, controller)
    await controller.async_start()
    await controller.load.async_start()
    entry.runtime_data = controller

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        # Ikke la styringen gå videre uten entiteter
        await controller.async_stop()
        await controller.load.async_stop()
        raise
    _remove_stale_entities(hass, entry)
    async_check_heater_power(hass, entry)
    integration = await async_get_integration(hass, DOMAIN)
    await async_setup_panel(hass, str(integration.version))
    entry.async_on_unload(entry.add_update_listener(_async_updated))
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Versjon 1 (to grupper) til 2 (én liste), 2.2: beløp per kWh i øre,
    2.4: varsler med TTS-soner, 2.5: varseltyper for varmepumpen,
    2.6: ovnenes effektgrense uten «Lært», og boost i prosent."""
    if entry.version > 2:
        return False
    if entry.version == 1:
        data = dict(entry.data)
        heaters = [*data.get("group_a", []), *data.get("group_b", [])]
        data[CONF_HEATERS] = list(dict.fromkeys(heaters))
        for key in LEGACY_DATA:
            data.pop(key, None)
        options = dict(entry.options)
        # Eldre timesgrense-bryter og enkeltmottaker for varsler
        if "hour_mode" not in options:
            if options.get("auto_hour_limit"):
                options["hour_mode"] = "tier"
            elif float(options.get("hour_limit") or 0) > 0:
                options["hour_mode"] = "fixed"
            else:
                options["hour_mode"] = "off"
        legacy = str(options.get("notify_service") or "").strip()
        if legacy:
            receivers = list(options.get("notify_all") or [])
            name = legacy.removeprefix("notify.")
            if name not in receivers:
                options["notify_all"] = [*receivers, name]
        for key in LEGACY_OPTIONS:
            options.pop(key, None)
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, version=2, minor_version=1
        )
    if entry.version == 2 and entry.minor_version < 2:
        # Beløp per kWh: kr -> øre
        options = dict(entry.options)
        for key in ORE_OPTIONS:
            if key in options and options[key] not in (None, ""):
                try:
                    options[key] = round(float(options[key]) * 100, 4)
                except (TypeError, ValueError):
                    options.pop(key)
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    if entry.version == 2 and entry.minor_version < 3:
        # Ny varseltype: dør eller vindu åpent (på for de som har valgt typer)
        options = dict(entry.options)
        kinds = options.get(OPT_NOTIFY_KINDS)
        if isinstance(kinds, list) and "door" not in kinds:
            options[OPT_NOTIFY_KINDS] = [*kinds, "door"]
        hass.config_entries.async_update_entry(entry, options=options, minor_version=3)
    if entry.version == 2 and entry.minor_version < 4:
        options = _tts_options(dict(entry.options))
        hass.config_entries.async_update_entry(entry, options=options, minor_version=4)
    if entry.version == 2 and entry.minor_version < 5:
        # Nye varseltyper for varmepumpen (på for de som har valgt typer)
        options = dict(entry.options)
        kinds = options.get(OPT_NOTIFY_KINDS)
        if isinstance(kinds, list):
            new = [k for k in ("setpoint", "noheat") if k not in kinds]
            options[OPT_NOTIFY_KINDS] = [*kinds, *new]
        hass.config_entries.async_update_entry(entry, options=options, minor_version=5)
    if entry.version == 2 and entry.minor_version < 6:
        options = _list_budget_options(dict(entry.options))
        hass.config_entries.async_update_entry(entry, options=options, minor_version=6)
    return True


def _list_budget_options(options: dict) -> dict:
    """«Lært» blir «Automatisk» opp til andelen den startet på. Boost: W -> %."""
    if options.get("list_budget_mode") == "learned":
        options["list_budget_mode"] = "auto"
        options["list_budget_max_pct"] = options.get("list_budget_pct", 50.0)
    for old, new in (
        ("list_boost_w", "list_boost_pct"),
        ("list_boost_away_w", "list_boost_away_pct"),
    ):
        if old in options:
            options[new] = 25.0 if float(options.pop(old) or 0) > 0 else 0.0
    return options


def _tts_options(options: dict) -> dict:
    """Fra egne notify-tjenester, script og faste varsler til TTS-soner.

    Listene «alle», «advarsel og alarm» og «bare alarm» blir mottakere per
    prioritet. Høyttaler ved alarm og faste alarmer blir høyttalere og kvittering.
    """
    if any(key in options for key in LEGACY_NOTIFY_OPTIONS):
        everyone = receiver_list(options.get("notify_all"))
        warning = [*everyone, *receiver_list(options.get("notify_warning"))]
        alarm = [*warning, *receiver_list(options.get("notify_alarm"))]
        new = {
            OPT_NOTIFY_INFO_TO: everyone,
            OPT_NOTIFY_WARNING_TO: list(dict.fromkeys(warning)),
            OPT_NOTIFY_ALARM_TO: list(dict.fromkeys(alarm)),
            OPT_NOTIFY_SPEAKERS: ["alarm"]
            if options.get("notify_tts_alarm", True)
            else [],
            OPT_NOTIFY_ACK: ["alarm"] if options.get("notify_sticky") else [],
        }
        script_used = bool(options.get("notify_script")) and options.get(
            "notify_script_enabled", True
        )
        if not alarm and script_used:
            # Bare scriptet varslet: samme laveste prioritet som det fikk
            new[OPT_NOTIFY_MIN] = options.get("notify_script_min") or "info"
        options.update(new)
    for key in LEGACY_NOTIFY_OPTIONS:
        options.pop(key, None)
    return options


def _remove_stale_entities(hass: HomeAssistant, entry: RotationConfigEntry) -> None:
    """Fjern entiteter for ovner/sensorer som ikke lenger er valgt."""
    registry = er.async_get(hass)
    platforms = hass.data.get("entity_platform", {}).get(DOMAIN, [])
    active = {
        entity.unique_id
        for platform in platforms
        if platform.config_entry and platform.config_entry.entry_id == entry.entry_id
        for entity in platform.entities.values()
    }
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.unique_id not in active and not item.disabled:
            registry.async_remove(item.entity_id)


async def _async_updated(hass: HomeAssistant, entry: RotationConfigEntry) -> None:
    """Last på nytt ved endrede entiteter, ellers bruk innstillingene direkte."""
    controller = entry.runtime_data
    if dict(entry.data) != controller.data:
        hass.config_entries.async_schedule_reload(entry.entry_id)
    else:
        controller.async_options_updated()
        controller.load.async_options_updated()


async def async_unload_entry(hass: HomeAssistant, entry: RotationConfigEntry) -> bool:
    """Stopp styringen."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        controller = entry.runtime_data
        load = controller.load
        water = load.water
        now = dt_util.utcnow()
        water_shed = load.water_level is not None and load.level >= load.water_level
        if (
            water.configured
            and not hass.is_stopping
            and not water.is_on
            and not controller.fire
            and not controller.vacation.away_now(now)
            and not water_shed
        ):
            # Slått av eller fjernet: berederen på, så termostaten holder vannet
            # varmt. Ved omstart, brann, ferie eller utkobling står releet som det er.
            await water.async_set(True, now)
        controller._stopping.set()
        if not hass.is_stopping:
            await load.comfort.async_cancel()
        await controller.heater_list.async_stop()
        await controller.async_stop()
        await load.async_stop()
        async_remove_panel_if_unused(hass)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: RotationConfigEntry) -> None:
    """Rydd opp lagrede data."""
    if (entity_id := entry.data.get(CONF_WATER_HEATER)) and not hass.is_stopping:
        state = hass.states.get(entity_id)
        if state is not None and state.state == STATE_OFF:
            try:
                await hass.services.async_call(
                    entity_id.split(".", 1)[0],
                    SERVICE_TURN_ON,
                    {ATTR_ENTITY_ID: entity_id},
                    blocking=True,
                )
            except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
                _LOGGER.warning(
                    "Kunne ikke slå på bereder %s ved fjerning: %s", entity_id, err
                )
    async_remove_issues(hass, entry.entry_id)
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.load").async_remove()
