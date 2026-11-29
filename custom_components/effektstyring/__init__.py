"""Effektstyring: roterer to grupper varmeovner for å jevne ut effekttopper."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .const import DOMAIN, OPT_AUTO_HOUR, OPT_HOUR_LIMIT, OPT_HOUR_MODE
from .controller import RotationController
from .demand import DemandController
from .load import LoadController
from .panel import (
    async_remove_panel_if_unused,
    async_setup_panel,
    async_setup_websocket,
)
from .repairs import async_check_heater_power, async_remove_issues
from .services import async_setup_services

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
    """Registrer tjenester."""
    async_setup_services(hass)
    async_setup_websocket(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RotationConfigEntry) -> bool:
    """Start en rotasjon."""
    _migrate_options(hass, entry)
    controller = RotationController(hass, entry)
    controller.load = LoadController(hass, entry, controller)
    controller.demand = DemandController(controller)
    await controller.async_start()
    await controller.load.async_start()
    entry.runtime_data = controller

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        # Ikke la styringen gå videre uten entiteter
        await controller.load.async_stop()
        await controller.async_stop()
        raise
    _remove_stale_entities(hass, entry)
    async_check_heater_power(hass, entry)
    integration = await async_get_integration(hass, DOMAIN)
    await async_setup_panel(hass, str(integration.version))
    entry.async_on_unload(entry.add_update_listener(_async_updated))
    return True


def _migrate_options(hass: HomeAssistant, entry: RotationConfigEntry) -> None:
    """Bryteren «Timesgrense etter kapasitetstrinn» er blitt valget «Timesgrense»."""
    options = dict(entry.options)
    if OPT_HOUR_MODE in options:
        return
    if options.pop(OPT_AUTO_HOUR, False):
        options[OPT_HOUR_MODE] = "tier"
    elif float(options.get(OPT_HOUR_LIMIT) or 0) > 0:
        options[OPT_HOUR_MODE] = "fixed"
    else:
        options[OPT_HOUR_MODE] = "off"
    hass.config_entries.async_update_entry(entry, options=options)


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
        controller.demand.request()


async def async_unload_entry(hass: HomeAssistant, entry: RotationConfigEntry) -> bool:
    """Stopp en rotasjon."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.load.comfort.async_cancel()
        await entry.runtime_data.demand.async_stop()
        await entry.runtime_data.heater_list.async_stop()
        await entry.runtime_data.load.async_stop()
        await entry.runtime_data.async_stop()
        async_remove_panel_if_unused(hass)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: RotationConfigEntry) -> None:
    """Rydd opp lagrede data."""
    async_remove_issues(hass, entry.entry_id)
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.load").async_remove()
