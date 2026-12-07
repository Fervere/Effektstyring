"""Felles grunnklasse."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import DOMAIN
from .controller import RotationController
from .load import LoadController


def heater_name(hass: HomeAssistant, entity_id: str) -> str:
    """Visningsnavn for en ovn, også før den er lastet."""
    if state := hass.states.get(entity_id):
        return state.name
    return entity_id.split(".", 1)[1].replace("_", " ").title()


# Bare attributtene endret: skriv høyst så ofte. Styringen kjører hvert tiende
# sekund, og hver skriving blir en rad i databasen. Selve verdien skrives straks,
# unntatt for summer (energi, kostnad, driftstid), der minuttet holder.
ATTRIBUTES_EVERY = timedelta(seconds=60)
SLOW_STATE_CLASSES = ("total", "total_increasing")
SLOW_DEVICE_CLASSES = ("monetary",)


class RotationEntity(Entity):
    """Entitet knyttet til en rotasjon."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _last_write: datetime | None = None
    _live_attributes = False  # attributtene er selve innholdet: skriv alltid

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
        self.async_on_remove(self.controller.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        """Skriv ny tilstand, men ikke hver gang bare et attributt har endret seg."""
        now = dt_util.utcnow()
        if (
            not self._live_attributes
            and self._last_write is not None
            and now - self._last_write < ATTRIBUTES_EVERY
            and (self._slow or self._same_state())
        ):
            return
        self._last_write = now
        self.async_write_ha_state()

    @property
    def _slow(self) -> bool:
        """En sum som teller jevnt oppover: holder å skrive hvert minutt."""
        state_class = getattr(self, "state_class", None)
        device_class = getattr(self, "device_class", None)
        return state_class in SLOW_STATE_CLASSES or device_class in SLOW_DEVICE_CLASSES

    def _same_state(self) -> bool:
        """Verdien (ikke attributtene) er den samme som sist skrevet."""
        current = self.hass.states.get(self.entity_id) if self.hass else None
        if current is None:
            return False
        try:
            return current.state == self._stringify_state(self.available)
        except Exception:  # noqa: BLE001 - usikker: skriv heller
            return False


class LoadEntity(RotationEntity):
    """Entitet for laststyringen."""

    @property
    def load(self) -> LoadController:
        """Laststyringen."""
        return self.controller.load

    async def async_added_to_hass(self) -> None:
        """Abonner på laststyringen."""
        self.async_on_remove(self.load.async_add_listener(self._handle_update))
