"""Avreisetid for ladeplanen."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RotationConfigEntry
from .const import OPT_DEPARTURE
from .controller import RotationController
from .entity import LoadEntity
from .night_temp import parse_clock


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RotationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Opprett avreisetid."""
    controller = entry.runtime_data
    if controller.load.active and controller.load.charger:
        async_add_entities([DepartureTime(controller)])


class DepartureTime(LoadEntity, TimeEntity):
    """Når bilen skal være ferdig ladet i planmodus."""

    _attr_translation_key = "departure"
    _attr_icon = "mdi:car-clock"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "time", "departure", "avreise")

    @property
    def native_value(self) -> time | None:
        """Avreise."""
        return parse_clock(self.load.option(OPT_DEPARTURE))

    async def async_set_value(self, value: time) -> None:
        """Lagre."""
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_DEPARTURE: value.strftime("%H:%M")}
        )
