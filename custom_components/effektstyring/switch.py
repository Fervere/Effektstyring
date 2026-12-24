"""Brytere."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import RotationConfigEntry
from .const import (
    DOMAIN,
    GROUPS,
    OPT_COMFORT,
    OPT_COOKING_AUTO,
    OPT_NOTIFY_ENABLED,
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
        VacationSwitch(controller),
        CookingSwitch(controller),
        OptionSwitch(controller, "notify", "varsler_til_tts_soner", OPT_NOTIFY_ENABLED),
    ]
    if controller.has_stove:
        entities.append(
            OptionSwitch(
                controller, "cooking_auto", "lager_mat_automatisk", OPT_COOKING_AUTO
            )
        )
    present = controller.present_groups
    entities.extend(GroupSwitch(controller, g) for g in GROUPS if g in present)
    load = controller.load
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


class RotationSwitch(RotationEntity, SwitchEntity):
    """Automatikk for alle grupper: på når minst én står på."""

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
        """Alle grupper av. Enhetene styrer seg selv igjen."""
        await self.controller.async_set_enabled(False)


GROUP_IDS = {
    "heaters": "ovner",
    "floors": "gulvvarme",
    "water": "bereder",
    "charger": "billader",
    "shed": "laststyring",
}
GROUP_ICONS = {
    "heaters": "mdi:radiator",
    "floors": "mdi:heating-coil",
    "water": "mdi:water-boiler",
    "charger": "mdi:ev-station",
    "shed": "mdi:transmission-tower-off",
}


class GroupSwitch(RotationEntity, SwitchEntity):
    """Automatikk for én gruppe. Av: enhetene styrer seg selv."""

    def __init__(self, controller: RotationController, group: str) -> None:
        """Opprett."""
        super().__init__(
            controller, "switch", f"auto_{group}", f"automatikk_{GROUP_IDS[group]}"
        )
        self._attr_translation_key = f"auto_{group}"
        self._attr_icon = GROUP_ICONS[group]
        self._group = group

    @property
    def is_on(self) -> bool:
        """Automatikken styrer gruppen."""
        return self.controller.auto(self._group)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """På."""
        await self.controller.async_set_group(self._group, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Av."""
        await self.controller.async_set_group(self._group, False)


class VacationSwitch(RotationEntity, SwitchEntity):
    """Ferie nå: på = borte til noen kommer hjem eller den slås av."""

    _attr_translation_key = "vacation"
    _attr_icon = "mdi:island"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "switch", "vacation", "ferie")

    @property
    def is_on(self) -> bool:
        """Ferien står på."""
        return self.controller.vacation.away_now(dt_util.utcnow())

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Borte nå."""
        if not self.is_on:
            self.controller.vacation.start_now()
            await self.controller.vacation.async_step(dt_util.utcnow())
        self.controller.refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Avslutt ferien og sett varmen tilbake."""
        self.controller.vacation.stop_now()
        await self.controller.vacation.async_step(dt_util.utcnow())
        self.controller.refresh()


class CookingSwitch(RotationEntity, SwitchEntity):
    """Lager mat: bil, bereder og ovner viker for komfyren i den valgte tiden."""

    _attr_translation_key = "cooking"
    _live_attributes = True  # slutten og det som viker skal vises straks

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "switch", "cooking", "lager_mat")

    @property
    def is_on(self) -> bool:
        """I gang."""
        return self.controller.cooking.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Når den er over, og hva som viker nå."""
        cooking = self.controller.cooking
        active = cooking.active
        return {
            "until": cooking.until if active else None,
            "paused": cooking.paused,
            # Startet av komfyren: varer til den er av (da er «until» tom til den er det)
            "automatic": cooking.automatic,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start (eller begynn tiden på nytt)."""
        if self.controller.fire:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="fire_active"
            )
        self.controller.cooking.start()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Avslutt nå."""
        self.controller.cooking.end()
