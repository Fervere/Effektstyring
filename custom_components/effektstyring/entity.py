"""Felles grunnklasse."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.util import slugify

from .const import DOMAIN
from .controller import RotationController
from .load import LoadController


def heater_name(hass: HomeAssistant, entity_id: str) -> str:
    """Visningsnavn for en ovn, også før den er lastet."""
    if state := hass.states.get(entity_id):
        return state.name
    return entity_id.split(".", 1)[1].replace("_", " ").title()


class RotationEntity(Entity):
    """Entitet knyttet til en rotasjon."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        controller: RotationController,
        platform: str,
        key: str,
        object_id: str,
    ) -> None:
        """Sett unik ID og forutsigbar entity_id."""
        self.controller = controller
        entry = controller.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self.entity_id = f"{platform}.{slugify(entry.title)}_{object_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Effektstyring",
            model="Ovner, lading og bereder",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Abonner på oppdateringer."""
        self.async_on_remove(
            self.controller.async_add_listener(self.async_write_ha_state)
        )


class LoadEntity(RotationEntity):
    """Entitet for laststyringen."""

    @property
    def load(self) -> LoadController:
        """Laststyringen."""
        return self.controller.load

    async def async_added_to_hass(self) -> None:
        """Abonner på laststyringen."""
        self.async_on_remove(self.load.async_add_listener(self.async_write_ha_state))
