"""Valg."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RotationConfigEntry
from .const import (
    CHARGE_MODES,
    HEATER_MODES,
    OPT_CHARGE_MODE,
    OPT_MAX_TIER,
    OPT_TIERS,
    OPT_WATER_ORDER,
    WATER_ORDERS,
)
from .controller import RotationController
from .entity import LoadEntity, RotationEntity, heater_name
from .tariff import parse_numbers, tier_label


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RotationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Opprett valg."""
    controller = entry.runtime_data
    entities: list[SelectEntity] = [
        HeaterModeSelect(hass, controller, entity_id)
        for entity_id in controller.heaters
    ]
    if controller.load.charger:
        entities.append(ChargeModeSelect(controller))
    if controller.load.water.configured:
        entities.append(WaterOrderSelect(controller))
    if controller.load.active and controller.house_source:
        entities.append(MaxTierSelect(controller))
    async_add_entities(entities)


class MaxTierSelect(LoadEntity, SelectEntity):
    """Høyeste kapasitetstrinn timesgrensen skal holde seg innenfor."""

    _attr_translation_key = "max_tier"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "select", "max_tier", "maks_kapasitetstrinn")

    def _labels(self) -> list[str]:
        tiers = parse_numbers(self.load.option(OPT_TIERS))
        return [tier_label(i, tiers) for i in range(len(tiers) + 1)]

    @property
    def options(self) -> list[str]:
        """Automatisk og trinnene."""
        return ["auto", *self._labels()]

    @property
    def current_option(self) -> str:
        """Gjeldende."""
        index = self.load.max_tier
        labels = self._labels()
        return labels[index] if index is not None and index < len(labels) else "auto"

    async def async_select_option(self, option: str) -> None:
        """Lagre som trinnindeks."""
        labels = self._labels()
        value = str(labels.index(option)) if option in labels else "auto"
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_MAX_TIER: value}
        )
        self.load.request()


class WaterOrderSelect(LoadEntity, SelectEntity):
    """Om berederen kobles ut før eller etter ovnene."""

    _attr_translation_key = "water_order"
    _attr_icon = "mdi:sort"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = WATER_ORDERS

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "select", "water_order", "bereder_rekkefolge")

    @property
    def current_option(self) -> str:
        """Gjeldende."""
        return str(self.load.option(OPT_WATER_ORDER))

    async def async_select_option(self, option: str) -> None:
        """Lagre. Tas i bruk når ingenting er koblet ut."""
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_WATER_ORDER: option}
        )


class ChargeModeSelect(LoadEntity, SelectEntity):
    """Av, smart (billige timer) eller lad nå."""

    _attr_translation_key = "charge_mode"
    _attr_icon = "mdi:ev-station"
    _attr_options = CHARGE_MODES

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "select", "charge_mode", "lademodus")

    @property
    def current_option(self) -> str:
        """Gjeldende modus."""
        return str(self.load.option(OPT_CHARGE_MODE))

    async def async_select_option(self, option: str) -> None:
        """Lagre."""
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_CHARGE_MODE: option}
        )


class HeaterModeSelect(RotationEntity, SelectEntity):
    """Auto, alltid på eller alltid av for én ovn."""

    _attr_translation_key = "heater_mode"
    _attr_options = list(HEATER_MODES)

    def __init__(
        self, hass: HomeAssistant, controller: RotationController, heater_id: str
    ) -> None:
        """Opprett."""
        object_id = heater_id.split(".", 1)[1]
        super().__init__(
            controller, "select", f"{heater_id}_mode", f"{object_id}_styring"
        )
        self._heater_id = heater_id
        self._attr_translation_placeholders = {"heater": heater_name(hass, heater_id)}

    @property
    def current_option(self) -> str:
        """Gjeldende."""
        return self.controller.heaters[self._heater_id].mode

    async def async_select_option(self, option: str) -> None:
        """Lagre og bruk straks."""
        await self.controller.async_set_mode(self._heater_id, option)
