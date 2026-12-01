"""Knapper."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RotationConfigEntry
from .controller import RotationController
from .entity import LoadEntity, RotationEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RotationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Opprett knapper."""
    controller = entry.runtime_data
    entities: list[ButtonEntity] = [AllOnButton(controller)]
    if controller.load.active:
        entities += [RestoreLoadsButton(controller), SummaryButton(controller)]
    # Alltid: brannalarm kan også komme fra romtemperaturen
    entities.append(FireResetButton(controller))
    async_add_entities(entities)


class SummaryButton(LoadEntity, ButtonEntity):
    """Send ukesoppsummeringen nå."""

    _attr_translation_key = "summary"
    _attr_icon = "mdi:email-fast-outline"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "button", "summary", "send_oppsummering")

    async def async_press(self) -> None:
        """Send."""
        self.load.send_summary()


class RestoreLoadsButton(LoadEntity, ButtonEntity):
    """Koble inn alle utkoblede laster nå."""

    _attr_translation_key = "restore_loads"
    _attr_icon = "mdi:restore"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "button", "restore_loads", "gjenopprett_laster")

    async def async_press(self) -> None:
        """Gjenopprett."""
        await self.load.async_restore_all()


class AllOnButton(RotationEntity, ButtonEntity):
    """Slå på alle ovner."""

    _attr_translation_key = "all_on"
    _attr_icon = "mdi:radiator"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "button", "all_on", "alle_pa")

    async def async_press(self) -> None:
        """Slå på."""
        await self.controller.async_all_on()


class FireResetButton(RotationEntity, ButtonEntity):
    """Tilbake til vanlig styring etter brannalarm."""

    _attr_translation_key = "fire_reset"
    _attr_icon = "mdi:fire-off"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "button", "fire_reset", "gjenopprett_brannalarm")

    async def async_press(self) -> None:
        """Gjenopprett når røykvarslerne er stille."""
        await self.controller.async_fire_reset()
