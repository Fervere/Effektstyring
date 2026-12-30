"""Varsler."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RotationConfigEntry
from .controller import RotationController
from .entity import LoadEntity, RotationEntity, heater_name


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RotationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Opprett varsler."""
    controller = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        ProblemSensor(controller),
        *(HeaterAlarm(hass, controller, heater) for heater in controller.heaters),
    ]
    if controller.house_source:
        entities += [PeakRisk(controller), GoodTime(controller)]
    if controller.load.active:
        entities += [
            MeasurementFault(controller),
            LoadActive(controller),
            SensorAlarm(controller),
        ]
        if controller.load.comfort.setback_entities and controller.load.charger:
            entities.append(SetbackActive(controller))
    async_add_entities(entities)


class SetbackActive(LoadEntity, BinarySensorEntity):
    """Temperaturen er senket mens bilen lader."""

    _attr_translation_key = "setback_active"
    _attr_icon = "mdi:weather-night"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "binary_sensor", "setback_active", "nattsenk")

    @property
    def is_on(self) -> bool:
        """Senket nå."""
        return self.load.comfort.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Detaljer."""
        comfort = self.load.comfort
        return {
            "lowered": comfort.lowered,
            "base": comfort.base,
            "car_kwh_since_start": round(self.load.session_kwh - comfort.start_kwh, 2)
            if comfort.active
            else None,
            "last_end_reason": comfort.ended_reason,
        }


class SensorAlarm(LoadEntity, BinarySensorEntity):
    """En eller flere valgte sensorer eller enheter mangler."""

    _attr_translation_key = "sensor_alarm"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "binary_sensor", "sensor_alarm", "sensoralarm")

    @property
    def is_on(self) -> bool:
        """Noe mangler."""
        return bool(self.load.health.active)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Hva som mangler og hva det betyr."""
        missing = self.load.health.as_list()
        return {
            "missing": [m["entity_id"] for m in missing],
            "details": missing,
            "charger_unreachable": self.load.charger_failed,
        }


class MeasurementFault(LoadEntity, BinarySensorEntity):
    """Strømmåleren svarer ikke."""

    _attr_translation_key = "measurement_fault"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "binary_sensor", "measurement_fault", "malefeil")

    @property
    def is_on(self) -> bool:
        """Ingen gyldig måling."""
        return self.load.fault


class LoadActive(LoadEntity, BinarySensorEntity):
    """Laster er koblet ut eller bilen er strupet."""

    _attr_translation_key = "load_active"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(
            controller, "binary_sensor", "load_active", "laststyring_aktiv"
        )

    @property
    def is_on(self) -> bool:
        """Styring pågår."""
        load = self.load
        return load.level > 0 or load.reason in ("limited", "no_capacity", "emergency")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Hvorfor."""
        load = self.load
        return {
            "level": load.level,
            "charge_status": load.reason,
            "current_a": None if load.amps is None else round(load.amps),
            "fuse_a": load.fuse,
        }


class ProblemSensor(RotationEntity, BinarySensorEntity):
    """På når noe trenger tilsyn."""

    _attr_translation_key = "problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "binary_sensor", "problem", "problem")

    @property
    def is_on(self) -> bool:
        """Avvik, kommandofeil eller ovn uten kontakt."""
        c = self.controller
        return bool(
            c.alarms or c.command_failures or c.unavailable_heaters or c.hot_rooms()
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Hva som er galt."""
        c = self.controller
        return {
            "deviations": [h.entity_id for h in c.alarms],
            "command_failures": c.command_failures,
            "unavailable": c.unavailable_heaters,
            "hot_rooms": [
                {"entity_id": e, "temperature": t} for e, t in c.hot_rooms()
            ],
        }


class HeaterAlarm(RotationEntity, BinarySensorEntity):
    """Temperaturavvik som har vart lenger enn forsinkelsen."""

    _attr_translation_key = "heater_alarm"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(
        self, hass: HomeAssistant, controller: RotationController, heater_id: str
    ) -> None:
        """Opprett."""
        object_id = heater_id.split(".", 1)[1]
        super().__init__(
            controller,
            "binary_sensor",
            f"{heater_id}_alarm",
            f"{object_id}_avviksvarsel",
        )
        self._heater = controller.heaters[heater_id]
        self._attr_translation_placeholders = {"heater": heater_name(hass, heater_id)}

    @property
    def available(self) -> bool:
        """Utilgjengelig når ovnen er det."""
        return self._heater.available

    @property
    def is_on(self) -> bool:
        """Aktivt avvik."""
        return self._heater.alarm

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Detaljer."""
        h = self._heater
        return {
            "heater": h.entity_id,
            "temperature": h.temperature,
            "setpoint": h.setpoint,
            "deviation": h.deviation,
            "type": h.kind,
            "since": h.since.isoformat() if h.since else None,
        }


class GoodTime(RotationEntity, BinarySensorEntity):
    """God tid for å bruke strøm: billig nettleie og plass i timen."""

    _attr_translation_key = "good_time"

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "binary_sensor", "good_time", "god_tid_for_strom")

    @property
    def is_on(self) -> bool:
        """Billig nettleie, plass i timen og ingen utkobling."""
        return self.controller.good_time()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Hvorfor."""
        return self.controller.good_time()[1]


class PeakRisk(RotationEntity, BinarySensorEntity):
    """På når timen lenge nok ser ut til å passere grensen."""

    _attr_translation_key = "peak_risk"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, controller: RotationController) -> None:
        """Opprett."""
        super().__init__(controller, "binary_sensor", "peak_risk", "effekttopp_fare")

    @property
    def is_on(self) -> bool | None:
        """Estimat over grensen."""
        return self.controller.peak_risk

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Grense og estimat."""
        return {
            "limit_kwh": round(self.controller.peak_limit, 2),
            "projected_kwh": None
            if (projected := self.controller.hour_projected) is None
            else round(projected, 1),
        }
