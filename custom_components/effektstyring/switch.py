"""Bryter for automatisk rotasjon."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RotationConfigEntry
from .const import (
    OPT_AUTO_HOUR,
    OPT_COMFORT,
    OPT_DEMAND,
    OPT_SCRIPT_ENABLED,
    OPT_SETBACK,
    OPT_WATER_YIELD,
)
from .controller import RotationController
from .entity import RotationEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RotationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Opprett bryter."""
    controller = entry.runtime_data
    entities: list[SwitchEntity] = [
        RotationSwitch(controller),
        OptionSwitch(
            controller, "notify_script", "bruk_varslingsskript", OPT_SCRIPT_ENABLED
        ),
    ]
    if controller.demand.possible:
        entities.append(DemandSwitch(controller))
    load = controller.load
    if load.active and controller.house_source:
        entities.append(
            OptionSwitch(
                controller, "auto_hour", "automatisk_timesgrense", OPT_AUTO_HOUR
            )
        )
    if load.comfort.entity:
        entities.append(OptionSwitch(controller, "comfort", "komfortplan", OPT_COMFORT))
    if load.water.configured and load.charger:
        entities.append(
            OptionSwitch(
                controller, "water_yield", "bil_foran_bereder", OPT_WATER_YIELD
            )
        )
    if load.active and load.charger and load.comfort.setback_entities:
        entities.append(
            OptionSwitch(controller, "setback", "nattsenk_under_lading", OPT_SETBACK)
        )
    async_add_entities(entities)


class OptionSwitch(RotationEntity, SwitchEntity):
    """Bryter som lagres i innstillingene."""

    def __init__(
        self, controller: RotationController, key: str, object_id: str, option: str
    ) -> None:
        """Opprett."""
        super().__init__(controller, "switch", key, object_id)
        self._attr_translation_key = key
        self._option = option

    @property
    def is_on(self) -> bool:
        """Påslått."""
        return bool(self.controller.load.option(self._option))

    async def _set(self, value: bool) -> None:
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, self._option: value}
        )
        if self._option == OPT_SETBACK and not value:
            await self.controller.load.comfort.async_cancel()
        self.controller.load.request()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """På."""
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Av."""
        await self._set(False)


class DemandSwitch(RotationEntity, SwitchEntity):
    """Behovsstyring av ovnene av/på."""

    _attr_translation_key = "demand"
    _attr_icon = "mdi:thermometer-auto"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "switch", "demand", "behovsstyring")

    @property
    def is_on(self) -> bool:
        """Aktivert."""
        return self.controller.demand.enabled

    async def _set(self, value: bool) -> None:
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_DEMAND: value}
        )
        if not value:
            # Ekstra ovner tas ut når behovsstyringen slås av
            for entity_id in list(self.controller.extras):
                await self.controller.async_set_extra(entity_id, False)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Aktiver."""
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deaktiver."""
        await self._set(False)


class RotationSwitch(RotationEntity, SwitchEntity):
    """Automatisk rotasjon av/på."""

    _attr_translation_key = "enabled"
    _attr_icon = "mdi:autorenew"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "switch", "enabled", "automatikk")

    @property
    def is_on(self) -> bool:
        """Aktivert."""
        return self.controller.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Aktiver."""
        await self.controller.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deaktiver. Ovnene blir stående som de er."""
        await self.controller.async_set_enabled(False)
