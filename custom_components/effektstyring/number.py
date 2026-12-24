"""Grenser som kan endres fra dashbordet."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RotationConfigEntry
from .const import (
    COOKING_MAX,
    COOKING_MIN,
    COOKING_STEP,
    OPT_CAR_MAX,
    OPT_COOKING_MINUTES,
    OPT_HEATER_RATED,
    OPT_HOUR_BUFFER,
    OPT_HOUR_LIMIT,
    OPT_MAX_CURRENT,
    OPT_MAX_POWER,
    OPT_MIN_SOC,
    OPT_TARGET_SOC,
)
from .controller import RotationController
from .entity import LoadEntity, RotationEntity, heater_name


@dataclass(frozen=True, kw_only=True)
class LimitDescription(NumberEntityDescription):
    """Grense lagret i innstillingene."""

    object_id: str
    option: str


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RotationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Opprett grenser."""
    controller = entry.runtime_data
    load = controller.load
    async_add_entities(
        HeaterRatedNumber(hass, controller, entity_id)
        for entity_id in controller.heaters
    )
    async_add_entities([CookingNumber(controller)])
    if not load.active:
        return
    items = [
        LimitDescription(
            key="max_current",
            object_id="maks_strom",
            option=OPT_MAX_CURRENT,
            translation_key="max_current",
            device_class=NumberDeviceClass.CURRENT,
            native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            native_min_value=10,
            native_max_value=load.fuse,
            native_step=1,
        ),
        LimitDescription(
            key="max_power",
            object_id="effektgrense",
            option=OPT_MAX_POWER,
            translation_key="max_power",
            device_class=NumberDeviceClass.POWER,
            native_unit_of_measurement=UnitOfPower.WATT,
            native_min_value=0,
            native_max_value=round(load.fuse * 260, -2),
            native_step=100,
        ),
    ]
    if controller.house_source:
        items.append(
            LimitDescription(
                key="hour_limit",
                object_id="timesgrense",
                option=OPT_HOUR_LIMIT,
                translation_key="hour_limit",
                device_class=NumberDeviceClass.ENERGY,
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                native_min_value=0,
                native_max_value=50,
                native_step=0.5,
            )
        )
        items.append(
            LimitDescription(
                key="hour_buffer",
                object_id="buffer_timesgrense",
                option=OPT_HOUR_BUFFER,
                translation_key="hour_buffer",
                device_class=NumberDeviceClass.ENERGY,
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                native_min_value=0,
                native_max_value=5,
                native_step=0.1,
            )
        )
    if load.charger:
        items += [
            LimitDescription(
                key="car_max_amps",
                object_id="maks_ladestrom",
                option=OPT_CAR_MAX,
                translation_key="car_max_amps",
                device_class=NumberDeviceClass.CURRENT,
                native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                native_min_value=6,
                native_max_value=32,
                native_step=1,
            ),
            LimitDescription(
                key="target_soc",
                object_id="lade_til",
                option=OPT_TARGET_SOC,
                translation_key="target_soc",
                device_class=NumberDeviceClass.BATTERY,
                native_unit_of_measurement=PERCENTAGE,
                native_min_value=20,
                native_max_value=100,
                native_step=5,
            ),
            LimitDescription(
                key="min_soc",
                object_id="min_batteri",
                option=OPT_MIN_SOC,
                translation_key="min_soc",
                device_class=NumberDeviceClass.BATTERY,
                native_unit_of_measurement=PERCENTAGE,
                native_min_value=0,
                native_max_value=100,
                native_step=5,
            ),
        ]
    async_add_entities(LimitNumber(controller, d) for d in items)


class LimitNumber(LoadEntity, NumberEntity):
    """Grense som gjelder straks."""

    entity_description: LimitDescription
    _attr_mode = NumberMode.BOX

    def __init__(
        self, controller: RotationController, description: LimitDescription
    ) -> None:
        """Opprett."""
        super().__init__(controller, "number", description.key, description.object_id)
        self.entity_description = description

    @property
    def native_value(self) -> float:
        """Gjeldende verdi."""
        return float(self.load.option(self.entity_description.option))

    async def async_set_native_value(self, value: float) -> None:
        """Lagre."""
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, self.entity_description.option: value}
        )


class HeaterRatedNumber(RotationEntity, NumberEntity):
    """Merkeeffekt for én ovn. 0 = lær fra effektsensoren."""

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_native_min_value = 0
    _attr_native_max_value = 5000
    _attr_native_step = 50
    _attr_translation_key = "heater_rated"

    def __init__(
        self, hass: HomeAssistant, controller: RotationController, heater_id: str
    ) -> None:
        """Opprett."""
        object_id = heater_id.split(".", 1)[1]
        super().__init__(
            controller, "number", f"{heater_id}_rated", f"{object_id}_merkeeffekt"
        )
        self._heater_id = heater_id
        self._attr_translation_placeholders = {"heater": heater_name(hass, heater_id)}

    @property
    def native_value(self) -> float:
        """Satt verdi, 0 når den læres."""
        return float(self.controller.heaters[self._heater_id].manual_power or 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Lært verdi."""
        return {"learned_w": self.controller.heaters[self._heater_id].learned_power}

    async def async_set_native_value(self, value: float) -> None:
        """Lagre."""
        entry = self.controller.entry
        rated = {**(entry.options.get(OPT_HEATER_RATED) or {}), self._heater_id: value}
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_HEATER_RATED: rated}
        )


class CookingNumber(RotationEntity, NumberEntity):
    """Hvor lenge «Lager mat» varer. Endres den underveis, flyttes slutten."""

    _attr_translation_key = "cooking_minutes"
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = COOKING_MIN
    _attr_native_max_value = COOKING_MAX
    _attr_native_step = COOKING_STEP

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "number", "cooking_minutes", "lager_mat_tid")

    @property
    def native_value(self) -> float:
        """Valgt tid."""
        return float(self.controller.option(OPT_COOKING_MINUTES))

    async def async_set_native_value(self, value: float) -> None:
        """Lagre."""
        entry = self.controller.entry
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_COOKING_MINUTES: value}
        )
