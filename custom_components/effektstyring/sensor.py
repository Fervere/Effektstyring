"""Sensorer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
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
from homeassistant.util import dt as dt_util

from . import RotationConfigEntry
from .const import CONF_METER_ENERGY, CONF_SPOT
from .controller import RotationController
from .entity import LoadEntity, RotationEntity, heater_name
from .load import REASONS, LoadController
from .water import REASONS as WATER_REASONS


def _tariff_attrs(load: LoadController) -> dict[str, Any]:
    status = load.tariff_status()
    if status is None:
        return {}
    return {
        "average_kwh": status.average,
        "to_next_kwh": status.to_next,
        "next_cost": status.next_cost,
        "reason": status.reason,
        "days": status.days,
        "likely_tier": status.likely_label,
        "likely_average_kwh": status.likely_average,
        "hour_mode": load.option("hour_mode"),
    }


def _load_level_attrs(load: LoadController) -> dict[str, Any]:
    by_kind = {
        kind: load.label_entities(idx)
        for idx, kind in enumerate(load.order, start=1)
    }
    return {
        "blocked": sorted(load.blocked_entities),
        "order": list(load.order),
        "water": by_kind.get("water", []),
        "low": by_kind.get("low", []),
        "medium": by_kind.get("medium", []),
        "released_w": dict(load.drop),
        "shed_w": dict(load.shed_w),
        "next_out": load.shed_queue()[:8],
    }


@dataclass(frozen=True, kw_only=True)
class RotationSensorDescription(SensorEntityDescription):
    """Beskrivelse med verdifunksjon."""

    object_id: str
    value: Callable[[RotationController], Any]
    attributes: Callable[[RotationController], dict[str, Any]] | None = None


def _uses(c: RotationController, period: str) -> dict[str, Any]:
    """Kostnad per forbruker som attributter, dyreste først."""
    names = {k: name for k, (_s, name) in c.consumers().items()}
    names["rest"] = "Resten av huset"
    uses = c.cost.uses(dt_util.utcnow(), period)
    ordered = sorted(uses.items(), key=lambda kv: -kv[1]["kr"])
    return {names.get(k, k): round(v["kr"], 2) for k, v in ordered}


def _share(c: RotationController) -> float | None:
    heaters, house = c.heater_power, c.house_power
    if heaters is None or not house or house <= 0:
        return None
    return round(min(heaters / house * 100, 100), 1)


def _max_deviation(c: RotationController) -> float | None:
    values = [h.deviation for h in c.heaters.values() if h.deviation is not None]
    return max(values, key=abs) if values else None


def _descriptions(
    c: RotationController, temperature_unit: str
) -> list[RotationSensorDescription]:
    items = [
        RotationSensorDescription(
            key="status",
            object_id="status",
            translation_key="status",
            device_class=SensorDeviceClass.ENUM,
            options=["running", "partial", "disabled"],
            value=lambda c: c.status,
            attributes=lambda c: {
                "command_failures": c.command_failures,
                "unavailable": c.unavailable_heaters,
            },
        ),
        RotationSensorDescription(
            key="heaters_on",
            object_id="ovner_pa",
            translation_key="heaters_on",
            state_class=SensorStateClass.MEASUREMENT,
            value=lambda c: len(c.heaters_on),
            attributes=lambda c: {
                "heaters": c.heaters_on,
                "budget_w": c.heater_list.budget,
                "used_w": round(c.heater_list.used),
                "budget_mode": c.heater_list.budget_mode,
                "boost_w": round(c.heater_list.boost_w),
                "sleeping": c.heater_list.sleeping,
                "learned_pct": c.heater_list.learned_share,
                "cold_hours_today": round(c.heater_list.cold_s / 3600, 2),
                "rated_total_w": round(c.heater_list.total_rated),
                "last_action": c.heater_list.last_action,
            },
        ),
        RotationSensorDescription(
            key="deviation_count",
            object_id="ovner_med_avvik",
            translation_key="deviation_count",
            state_class=SensorStateClass.MEASUREMENT,
            value=lambda c: len(c.alarms),
            attributes=lambda c: {"heaters": [h.entity_id for h in c.alarms]},
        ),
        RotationSensorDescription(
            key="max_deviation",
            object_id="storste_avvik",
            translation_key="max_deviation",
            device_class=SensorDeviceClass.TEMPERATURE_DELTA,
            native_unit_of_measurement=temperature_unit,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
            value=_max_deviation,
        ),
        RotationSensorDescription(
            key="temperature_avg",
            object_id="snittemperatur",
            translation_key="temperature_avg",
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=temperature_unit,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
            value=lambda c: c.average("temperature"),
        ),
        RotationSensorDescription(
            key="deviation_avg",
            object_id="snittavvik",
            translation_key="deviation_avg",
            device_class=SensorDeviceClass.TEMPERATURE_DELTA,
            native_unit_of_measurement=temperature_unit,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
            value=lambda c: c.average("deviation"),
        ),
    ]
    items.append(
        RotationSensorDescription(
            key="cooking_uses",
            object_id="lager_mat_siste_7_dager",
            translation_key="cooking_uses",
            state_class=SensorStateClass.MEASUREMENT,
            value=lambda c: c.cooking.stats.days(dt_util.utcnow(), 7)["count"],
            attributes=lambda c: {
                "last_7_days": c.cooking.stats.days(dt_util.utcnow(), 7),
                "last_30_days": c.cooking.stats.days(dt_util.utcnow(), 30),
                "last_365_days": c.cooking.stats.days(dt_util.utcnow(), 365),
                "last": c.cooking.stats.last,
            },
        )
    )
    if c.has_stove:
        items.append(
            RotationSensorDescription(
                key="stove_power",
                object_id="komfyr_effekt",
                translation_key="stove_power",
                device_class=SensorDeviceClass.POWER,
                native_unit_of_measurement=UnitOfPower.WATT,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=0,
                value=lambda c: c.stove_power,
                attributes=lambda c: {
                    "sources": [s for s, _ in c.stove_sources().values()]
                },
            )
        )
    if c.power_sources:
        items += [
            RotationSensorDescription(
                key="heater_power",
                object_id="ovner_effekt",
                translation_key="heater_power",
                device_class=SensorDeviceClass.POWER,
                native_unit_of_measurement=UnitOfPower.WATT,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=0,
                value=lambda c: c.heater_power,
                attributes=lambda c: {
                    "sources": c.power_sources,
                    "missing": c.missing_power_sources(),
                },
            ),
            RotationSensorDescription(
                key="heater_energy",
                object_id="ovner_energi",
                translation_key="heater_energy",
                device_class=SensorDeviceClass.ENERGY,
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                state_class=SensorStateClass.TOTAL_INCREASING,
                suggested_display_precision=2,
                value=lambda c: round(c.energy_today, 4),
            ),
        ]
    items += [
        RotationSensorDescription(
            key="heaters_starts",
            object_id="ovner_oppstarter",
            translation_key="heaters_starts",
            native_unit_of_measurement="starter",
            state_class=SensorStateClass.TOTAL_INCREASING,
            value=lambda c: c.starts_today,
            attributes=lambda c: _per_heater(c, "starts"),
        ),
        RotationSensorDescription(
            key="heaters_on_time",
            object_id="ovner_tid_pa",
            translation_key="heaters_on_time",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.HOURS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            suggested_display_precision=1,
            value=lambda c: round(c.on_hours_today, 3),
            attributes=lambda c: _per_heater(c, "hours"),
        ),
    ]
    if c.house_source:
        if c.power_sources:
            items.append(
                RotationSensorDescription(
                    key="heater_share",
                    object_id="ovner_andel",
                    translation_key="heater_share",
                    native_unit_of_measurement=PERCENTAGE,
                    state_class=SensorStateClass.MEASUREMENT,
                    value=_share,
                )
            )
        # Ikke energy-klasse: verdiene er anslag og skal ikke i energidashbordet
        items += [
            RotationSensorDescription(
                key="hour_energy",
                object_id="timesforbruk",
                translation_key="hour_energy",
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=2,
                value=lambda c: (
                    None if c.hour_energy is None else round(c.hour_energy, 3)
                ),
                attributes=lambda c: {"partly_estimated": c.hour.estimated},
            ),
            RotationSensorDescription(
                key="hour_projected",
                object_id="timesforbruk_estimat",
                translation_key="hour_projected",
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=2,
                value=lambda c: (
                    None if c.hour_projected is None else round(c.hour_projected, 3)
                ),
            ),
        ]
        # Til energidashbordet: sanntid, og lik måleren over tid
        items.append(
            RotationSensorDescription(
                key="house_energy",
                object_id="husets_energi",
                translation_key="house_energy",
                device_class=SensorDeviceClass.ENERGY,
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                state_class=SensorStateClass.TOTAL_INCREASING,
                suggested_display_precision=2,
                value=lambda c: round(c.energy.total, 4),
                attributes=lambda c: {
                    "meter": c.data.get(CONF_METER_ENERGY),
                    "ahead_kwh": c.energy.deviation,
                    "corrected_kwh": round(c.energy.jumped, 3),
                },
            )
        )
        # Strømpris nå, alt inkludert (kan brukes i Energi-dashbordet)
        for key, object_id, pick in (
            ("price_now", "strompris", lambda p: p.agreement),
            ("price_norgespris", "strompris_norgespris", lambda p: p.norgespris),
            ("price_spot", "strompris_spot", lambda p: p.spot),
        ):
            if key == "price_spot" and not c.data.get(CONF_SPOT):
                continue
            items.append(
                RotationSensorDescription(
                    key=key,
                    object_id=object_id,
                    translation_key=key,
                    native_unit_of_measurement="NOK/kWh",
                    suggested_display_precision=4,
                    value=lambda c, pick=pick: (
                        None if (p := pick(c.prices())) is None else p.total
                    ),
                    attributes=lambda c, pick=pick: (
                        {}
                        if (p := pick(c.prices())) is None
                        else {f"{k}_kr_kwh": v for k, v in p.parts.items()}
                    ),
                )
            )
        # Kostnad: monetary uten state_class, nullstilles ved ny dag/måned
        items += [
            RotationSensorDescription(
                key="cost_today",
                object_id="stromkostnad_i_dag",
                translation_key="cost_today",
                device_class=SensorDeviceClass.MONETARY,
                native_unit_of_measurement="NOK",
                suggested_display_precision=2,
                value=lambda c: c.cost.total(dt_util.utcnow(), "today", "actual"),
                attributes=lambda c: _uses(c, "today"),
            ),
            RotationSensorDescription(
                key="cost_month",
                object_id="stromkostnad_maned",
                translation_key="cost_month",
                device_class=SensorDeviceClass.MONETARY,
                native_unit_of_measurement="NOK",
                suggested_display_precision=0,
                value=lambda c: c.cost.total(dt_util.utcnow(), "month", "actual"),
                attributes=lambda c: _uses(c, "month"),
            ),
        ]
        items.append(
            RotationSensorDescription(
                # Til Energi-dashbordet: «entitet som sporer totalkostnad»
                key="cost_total",
                object_id="stromkostnad_total",
                translation_key="cost_total",
                device_class=SensorDeviceClass.MONETARY,
                state_class=SensorStateClass.TOTAL,
                native_unit_of_measurement="NOK",
                suggested_display_precision=2,
                value=lambda c: round(c.cost.total_cost, 2),
            )
        )
        if c.data.get(CONF_SPOT):
            items += [
                RotationSensorDescription(
                    # Det samme døgnet om du hadde hatt spotpris (med strømstøtte)
                    key="cost_spot_today",
                    object_id="stromkostnad_spot_i_dag",
                    translation_key="cost_spot_today",
                    device_class=SensorDeviceClass.MONETARY,
                    native_unit_of_measurement="NOK",
                    suggested_display_precision=2,
                    value=lambda c: c.cost.total(dt_util.utcnow(), "today", "spot"),
                ),
                RotationSensorDescription(
                    key="saved_today",
                    object_id="spart_norgespris_i_dag",
                    translation_key="saved_today",
                    device_class=SensorDeviceClass.MONETARY,
                    native_unit_of_measurement="NOK",
                    suggested_display_precision=2,
                    value=lambda c: c.cost.total(dt_util.utcnow(), "today", "saved"),
                ),
            ]
            items.append(
                RotationSensorDescription(
                    key="saved_month",
                    object_id="spart_norgespris_maned",
                    translation_key="saved_month",
                    device_class=SensorDeviceClass.MONETARY,
                    native_unit_of_measurement="NOK",
                    suggested_display_precision=0,
                    value=lambda c: c.cost.total(dt_util.utcnow(), "month", "saved"),
                )
            )
    return items


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RotationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Opprett sensorer."""
    controller = entry.runtime_data
    unit = hass.config.units.temperature_unit
    entities: list[SensorEntity] = [
        RotationSensor(controller, description)
        for description in _descriptions(controller, unit)
    ]
    for entity_id in controller.heaters:
        entities += [
            HeaterSensor(hass, controller, entity_id, field, unit)
            for field in ("temperature", "setpoint", "deviation")
        ]
    load = controller.load
    entities.append(LoadSensor(controller, NOTIFICATION_SENSOR))
    if load.active:
        entities += [LoadSensor(controller, d) for d in _load_descriptions(load)]
    async_add_entities(entities)


def _per_heater(c: RotationController, kind: str) -> dict[str, Any]:
    """Tallet per ovn i dag (navn: verdi)."""
    load = c.load
    out: dict[str, Any] = {}
    for h in c.heaters.values():
        name = load.name(h.entity_id) if load else h.entity_id
        if kind == "starts":
            out[name] = h.on_today
        else:
            out[name] = round(h.on_seconds_today / 3600, 2)
    if kind != "starts":
        return {"timer_pa": out}
    door = {
        (load.name(h.entity_id) if load else h.entity_id): h.door_on_today
        for h in c.heaters.values()
        if h.openings
    }
    return {"oppstarter": out, **({"oppstarter_dor": door} if door else {})}


def _likely_tier(load: Any) -> tuple[str | None, dict[str, Any]]:
    """Trinnet måneden ligger an til: prognosen når den er klar, ellers snittet."""
    fc = (load.rotation.forecast() or {}).get("tier")
    if fc:
        return fc["label"], {
            "method": "prognose",
            "probabilities": {p["label"]: p["share"] for p in fc["probabilities"]},
            "average_p50": fc["average_p50"],
            "average_p90": fc["average_p90"],
        }
    status = load.tariff_status()
    if status is None:
        return None, {}
    return status.likely_label, {
        "method": "snitt så langt",
        "average": status.likely_average,
    }


@dataclass(frozen=True, kw_only=True)
class LoadSensorDescription(SensorEntityDescription):
    """Sensor for laststyringen."""

    object_id: str
    value: Callable[[LoadController], Any]
    attributes: Callable[[LoadController], dict[str, Any]] | None = None


NOTIFICATION_SENSOR = LoadSensorDescription(
    key="last_notification",
    object_id="siste_varsel",
    translation_key="last_notification",
    value=lambda load: (n := load.notifier.latest) and n["title"][:255],
    attributes=lambda load: {
        "message": (n := load.notifier.latest) and n["message"],
        "priority": n and n["priority"],
        "time": n and n["time"],
        "unread": load.notifier.unread,
    },
)


def _load_descriptions(load: LoadController) -> list[LoadSensorDescription]:
    power = {
        "device_class": SensorDeviceClass.POWER,
        "native_unit_of_measurement": UnitOfPower.WATT,
        "state_class": SensorStateClass.MEASUREMENT,
        "suggested_display_precision": 0,
    }
    items = [
        LoadSensorDescription(
            key="allowed_power",
            object_id="tillatt_effekt",
            translation_key="allowed_power",
            value=lambda load: None if load.allowed is None else round(load.allowed),
            **power,
        ),
        LoadSensorDescription(
            key="free_power",
            object_id="ledig_effekt",
            translation_key="free_power",
            value=lambda load: (
                None
                if load.allowed is None or load.house is None
                else round(load.allowed - load.house)
            ),
            **power,
        ),
        LoadSensorDescription(
            key="load_level",
            object_id="laststyring_trinn",
            translation_key="load_level",
            state_class=SensorStateClass.MEASUREMENT,
            value=lambda load: load.level,
            attributes=_load_level_attrs,
        ),
    ]
    if load.rotation.house_source:
        items += [
            LoadSensorDescription(
                key="capacity_tier",
                object_id="kapasitetstrinn",
                translation_key="capacity_tier",
                value=lambda load: (s := load.tariff_status()) and s.label,
                attributes=lambda load: _tariff_attrs(load),
            ),
            LoadSensorDescription(
                key="likely_tier",
                object_id="ligger_an_til_trinn",
                translation_key="likely_tier",
                value=lambda load: _likely_tier(load)[0],
                attributes=lambda load: _likely_tier(load)[1],
            ),
            LoadSensorDescription(
                key="bill_forecast",
                object_id="stromregning_prognose",
                translation_key="bill_forecast",
                device_class=SensorDeviceClass.MONETARY,
                native_unit_of_measurement="NOK",
                suggested_display_precision=0,
                value=lambda load: load.rotation.bill_forecast()[0],
                attributes=lambda load: load.rotation.bill_forecast()[1],
            ),
            LoadSensorDescription(
                key="capacity_cost",
                object_id="kapasitetsledd_kostnad",
                translation_key="capacity_cost",
                device_class=SensorDeviceClass.MONETARY,
                native_unit_of_measurement="NOK",
                value=lambda load: (s := load.tariff_status()) and s.cost,
            ),
            LoadSensorDescription(
                key="hour_allows",
                object_id="timen_taler",
                translation_key="hour_allows",
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=2,
                value=lambda load: (s := load.tariff_status()) and s.hour_allows,
                attributes=lambda load: _tariff_attrs(load),
            ),
            LoadSensorDescription(
                key="week_stats",
                object_id="ukestatistikk",
                translation_key="week_stats",
                state_class=SensorStateClass.MEASUREMENT,
                value=lambda load: load.stats.current.get("sheds", 0),
                attributes=lambda load: {
                    "week": load.stats.week,
                    **load.stats.current,
                    "struggling": load.stats.struggling(),
                    "previous_week": load.stats.previous,
                },
            ),
        ]
        items += [
            LoadSensorDescription(
                key="tier_limit",
                object_id="trinngrense",
                translation_key="tier_limit",
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                suggested_display_precision=1,
                value=lambda load: load.tier_limit,
                attributes=lambda load: {
                    "tier": (s := load.tariff_status()) and s.target_label,
                    "current_tier": s and s.label,
                    "buffer_kwh": load.hour_buffer_kwh,
                    "hour_allows_kwh": s and s.hour_allows,
                    "max_tier": load.option("max_tier"),
                },
            ),
            LoadSensorDescription(
                key="last_month",
                object_id="kapasitetsledd_forrige_maned",
                translation_key="last_month",
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                suggested_display_precision=2,
                value=lambda load: (m := load.last_month) and m["average"],
                attributes=lambda load: dict(load.last_month or {}),
            ),
        ]
        items.append(
            LoadSensorDescription(
                key="capacity",
                object_id="kapasitetsledd",
                translation_key="capacity",
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=2,
                value=lambda load: load.capacity,
                attributes=lambda load: {
                    "top_days": [
                        {"date": d, "kwh": v, "hour": load.peak_hours.get(d)}
                        for d, v in load.top_peaks
                    ]
                },
            )
        )
    if load.water.configured:
        items += [
            LoadSensorDescription(
                key="water_status",
                object_id="bereder_status",
                translation_key="water_status",
                device_class=SensorDeviceClass.ENUM,
                options=WATER_REASONS,
                value=lambda load: load.water.reason,
                attributes=lambda load: {
                    "temperature": load.water.temperature,
                    "rated_w": load.water.rated,
                    "running": load.water.running,
                },
            ),
            LoadSensorDescription(
                key="water_hours",
                object_id="bereder_timer",
                translation_key="water_hours",
                device_class=SensorDeviceClass.DURATION,
                native_unit_of_measurement=UnitOfTime.HOURS,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=1,
                value=lambda load: load.water.hours_today,
            ),
        ]
    if load.charger:
        items += [
            LoadSensorDescription(
                key="charge_adjustments",
                object_id="ladejusteringer",
                translation_key="charge_adjustments",
                native_unit_of_measurement="per time",
                state_class=SensorStateClass.MEASUREMENT,
                value=lambda load: load.charge_stats.per_hour(dt_util.utcnow()),
                attributes=lambda load: {
                    k: v
                    for k, v in load.charge_stats.summary(dt_util.utcnow()).items()
                    if k != "hourly"
                },
            ),
            LoadSensorDescription(
                key="charger_commands",
                object_id="kommandoer_til_laderen",
                translation_key="charger_commands",
                native_unit_of_measurement="kall/t",
                state_class=SensorStateClass.MEASUREMENT,
                entity_category=EntityCategory.DIAGNOSTIC,
                value=lambda load: load.commands_last_hour(),
                attributes=lambda load: {
                    "soft_limit": 30,
                    "raises_held": load.raises_held,
                    "paused_until": load.charger_paused_until,
                },
            ),
            LoadSensorDescription(
                key="charge_finish",
                object_id="ferdig_ladet",
                translation_key="charge_finish",
                device_class=SensorDeviceClass.TIMESTAMP,
                value=lambda load: load.charge_finish,
                attributes=lambda load: {
                    "charge_kw": round(load.charge_kw, 2),
                    "ready_by_departure": load.ready_by_departure,
                },
            ),
            LoadSensorDescription(
                key="charge_kwh_left",
                object_id="lading_kwh_igjen",
                translation_key="charge_kwh_left",
                device_class=SensorDeviceClass.ENERGY,
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                suggested_display_precision=1,
                value=lambda load: load.charge_kwh_left,
            ),
            LoadSensorDescription(
                key="charge_cost",
                object_id="lading_kostnad",
                translation_key="charge_cost",
                device_class=SensorDeviceClass.MONETARY,
                native_unit_of_measurement="NOK",
                suggested_display_precision=0,
                value=lambda load: load.charge_cost,
                attributes=lambda load: {"price": load.price},
            ),
            LoadSensorDescription(
                key="charge_plan",
                object_id="ladeplan",
                translation_key="charge_plan",
                native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                suggested_display_precision=1,
                value=lambda load: load.plan.get("need_kwh"),
                attributes=lambda load: {
                    **load.plan,
                    "session_kwh": round(load.session_kwh, 2),
                },
            ),
            LoadSensorDescription(
                key="charger_current",
                object_id="ladestrom",
                translation_key="charger_current",
                device_class=SensorDeviceClass.CURRENT,
                native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                state_class=SensorStateClass.MEASUREMENT,
                value=lambda load: load.charger_amps,
                attributes=lambda load: {
                    "wanted": load.charger_wanted,
                    "possible": load.charger_possible,
                    "cheap_hour": load.is_cheap_hour(),
                    "command_failed": load.charger_failed,
                },
            ),
            LoadSensorDescription(
                key="charge_status",
                object_id="ladestatus",
                translation_key="charge_status",
                device_class=SensorDeviceClass.ENUM,
                options=REASONS,
                value=lambda load: load.reason,
            ),
        ]
    return items


class LoadSensor(LoadEntity, SensorEntity):
    """Sensor for laststyringen."""

    entity_description: LoadSensorDescription

    def __init__(
        self, controller: RotationController, description: LoadSensorDescription
    ) -> None:
        """Opprett."""
        super().__init__(controller, "sensor", description.key, description.object_id)
        self.entity_description = description
        # Varselteksten ligger i attributtene, og hvert varsel skal frem
        self._live_attributes = description is NOTIFICATION_SENSOR

    @property
    def native_value(self) -> Any:
        """Verdi."""
        return self.entity_description.value(self.load)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Tilleggsdata."""
        if self.entity_description.attributes is None:
            return None
        return self.entity_description.attributes(self.load)


class RotationSensor(RotationEntity, SensorEntity):
    """Sensor for hele rotasjonen."""

    entity_description: RotationSensorDescription

    def __init__(
        self, controller: RotationController, description: RotationSensorDescription
    ) -> None:
        """Opprett sensor."""
        super().__init__(controller, "sensor", description.key, description.object_id)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Verdi."""
        return self.entity_description.value(self.controller)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Tilleggsdata."""
        if self.entity_description.attributes is None:
            return None
        return self.entity_description.attributes(self.controller)


class HeaterSensor(RotationEntity, SensorEntity):
    """Temperatur, settpunkt eller avvik for én ovn."""

    _SUFFIX = {
        "temperature": "temperatur",
        "setpoint": "settpunkt",
        "deviation": "avvik",
    }

    def __init__(
        self,
        hass: HomeAssistant,
        controller: RotationController,
        heater_id: str,
        field: str,
        unit: str,
    ) -> None:
        """Opprett sensor."""
        object_id = heater_id.split(".", 1)[1]
        super().__init__(
            controller,
            "sensor",
            f"{heater_id}_{field}",
            f"{object_id}_{self._SUFFIX[field]}",
        )
        self._heater = controller.heaters[heater_id]
        self._field = field
        self._attr_translation_key = f"heater_{field}"
        self._attr_translation_placeholders = {"heater": heater_name(hass, heater_id)}
        self._attr_device_class = (
            SensorDeviceClass.TEMPERATURE_DELTA
            if field == "deviation"
            else SensorDeviceClass.TEMPERATURE
        )
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_suggested_display_precision = 1
        if field != "deviation":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> float | None:
        """Verdi."""
        if not self._heater.available:
            return None
        return getattr(self._heater, self._field)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Hvilken ovn dette gjelder."""
        h = self._heater
        return {
            "heater": h.entity_id,
            # Hele 50 W: effektmålingen skifter litt hele tiden, og hver
            # endring blir en rad i databasen (for alle tre sensorene per ovn)
            "power_w": None if h.power is None else round(h.power / 50) * 50,
            "rated_w": h.max_power,
            "learned_w": h.learned_power,
            "on_today": h.on_today,
            "controlled_on_today": h.extra_today,
        }
