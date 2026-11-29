"""Handlinger (tjenester)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util.yaml import dump
import voluptuous as vol

from .const import DOMAIN, GROUPS
from .controller import RotationController, other_group
from .dashboard import build_dashboard

ATTR_ENTRY = "config_entry_id"
ATTR_GROUP = "group"
ATTR_APEX = "apexcharts"

BASE_SCHEMA = {vol.Optional(ATTR_ENTRY): cv.string}


def _controller(hass: HomeAssistant, call: ServiceCall) -> RotationController:
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    if entry_id := call.data.get(ATTR_ENTRY):
        entries = [e for e in entries if e.entry_id == entry_id]
    if len(entries) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_required" if entries else "entry_not_found",
        )
    return entries[0].runtime_data


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Registrer handlingene."""

    async def rotate_now(call: ServiceCall) -> None:
        controller = _controller(hass, call)
        await controller.async_switch_to(other_group(controller.active_group))

    async def set_active_group(call: ServiceCall) -> None:
        await _controller(hass, call).async_switch_to(call.data[ATTR_GROUP])

    async def generate_dashboard(call: ServiceCall) -> ServiceResponse:
        config = build_dashboard(_controller(hass, call), call.data[ATTR_APEX])
        return {"yaml": dump(config)}

    hass.services.async_register(
        DOMAIN, "rotate_now", rotate_now, schema=vol.Schema(BASE_SCHEMA)
    )
    hass.services.async_register(
        DOMAIN,
        "set_active_group",
        set_active_group,
        schema=vol.Schema({**BASE_SCHEMA, vol.Required(ATTR_GROUP): vol.In(GROUPS)}),
    )
    hass.services.async_register(
        DOMAIN,
        "generate_dashboard",
        generate_dashboard,
        schema=vol.Schema(
            {**BASE_SCHEMA, vol.Optional(ATTR_APEX, default=True): cv.boolean}
        ),
        supports_response=SupportsResponse.ONLY,
    )
