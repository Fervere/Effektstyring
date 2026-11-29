"""Reparasjon: ovner uten effektsensor."""

from __future__ import annotations

from typing import Any

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import selector
import voluptuous as vol

from .const import CONF_HEATER_POWER, DOMAIN

ISSUE_MISSING_POWER = "missing_heater_power"


def _issue_id(entry_id: str) -> str:
    return f"{ISSUE_MISSING_POWER}_{entry_id}"


def _name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return state.name if state else entity_id


@callback
def async_check_heater_power(hass: HomeAssistant, entry: Any) -> None:
    """Opprett eller fjern varselet om ovner uten effektsensor."""
    controller = entry.runtime_data
    missing = [h.entity_id for h in controller.heaters.values() if not h.power_source]
    issue_id = _issue_id(entry.entry_id)
    if not missing:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_MISSING_POWER,
        translation_placeholders={
            "title": entry.title,
            "heaters": ", ".join(_name(hass, h) for h in missing),
        },
        data={"entry_id": entry.entry_id},
    )


@callback
def async_remove_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Fjern varsler for en fjernet oppføring."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry_id))


class MissingPowerFlow(RepairsFlow):
    """Spør om effektsensor for ovnene som mangler."""

    def __init__(self, entry_id: str) -> None:
        """Knytt til oppføringen."""
        self.entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        """Første steg."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        """Velg sensorer."""
        entry = self.hass.config_entries.async_get_entry(self.entry_id)
        if entry is None or not hasattr(entry, "runtime_data"):
            return self.async_abort(reason="not_loaded")
        controller = entry.runtime_data
        missing = [
            h.entity_id for h in controller.heaters.values() if not h.power_source
        ]
        if user_input is not None:
            chosen = {k: v for k, v in user_input.items() if k in missing and v}
            if chosen:
                power = {**(entry.data.get(CONF_HEATER_POWER) or {}), **chosen}
                # Endrede data laster integrasjonen på nytt
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_HEATER_POWER: power}
                )
            return self.async_create_entry(data={})
        schema = vol.Schema(
            {
                vol.Optional(heater): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor", device_class="power")
                )
                for heater in missing
            }
        )
        return self.async_show_form(
            step_id="confirm",
            data_schema=schema,
            description_placeholders={
                "heaters": ", ".join(_name(self.hass, h) for h in missing)
            },
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Lag fiks-flyten."""
    return MissingPowerFlow(str((data or {}).get("entry_id")))
