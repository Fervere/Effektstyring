"""Egen side i menyen og websocket-API for den."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
import voluptuous as vol

from .comfort import parse_time
from .const import (
    DOMAIN,
    OPT_COMFORT_TEMPS,
    OPT_COMFORT_TIMES,
    OPT_TIER_PRICES,
    OPT_TIERS,
    PANEL_COMPONENT,
    PANEL_URL,
    STATIC_URL,
)
from .tariff import parse_numbers

_LOGGER = logging.getLogger(__name__)
FRONTEND_DIR = Path(__file__).parent / "frontend"
PANEL_FILE = "effektstyring-panel.js"
_KEY = f"{DOMAIN}_panel"


async def async_setup_panel(hass: HomeAssistant, version: str) -> None:
    """Registrer filen og siden én gang."""
    if "frontend" not in hass.config.components or hass.http is None:
        # Uten brukergrensesnitt (f.eks. i tester) virker alt annet som før
        _LOGGER.debug("Frontend ikke lastet: siden i menyen registreres ikke")
        return
    state = hass.data.setdefault(_KEY, {"static": False, "panel": False})
    if not state["static"]:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), cache_headers=False)]
        )
        state["static"] = True
    if not state["panel"]:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL,
            webcomponent_name=PANEL_COMPONENT,
            sidebar_title="Effektstyring",
            sidebar_icon="mdi:home-lightning-bolt",
            module_url=f"{STATIC_URL}/{PANEL_FILE}?v={version}",
            require_admin=False,
        )
        state["panel"] = True


@callback
def async_remove_panel_if_unused(hass: HomeAssistant) -> None:
    """Fjern siden når ingen oppsett er lastet."""
    state = hass.data.get(_KEY)
    if not state or not state["panel"]:
        return
    if any(
        e.state is ConfigEntryState.LOADED
        for e in hass.config_entries.async_entries(DOMAIN)
    ):
        return
    frontend.async_remove_panel(hass, PANEL_URL, warn_if_unknown=False)
    state["panel"] = False


@callback
def async_setup_websocket(hass: HomeAssistant) -> None:
    """Registrer websocket-kommandoen."""
    websocket_api.async_register_command(hass, ws_info)
    websocket_api.async_register_command(hass, ws_mark_read)
    websocket_api.async_register_command(hass, ws_set_option)


def _clock(value: Any) -> str:
    when = parse_time(value)
    if when is None:
        raise vol.Invalid("Ugyldig klokkeslett")
    return when.strftime("%H:%M")


def _windows(value: Any) -> str:
    """«03:00-05:00, 17-22» -> «03:00-05:00,17:00-22:00»; tomt er lov."""
    parts = []
    for part in str(value or "").split(","):
        if not part.strip():
            continue
        if "-" not in part:
            raise vol.Invalid(f"Mangler bindestrek: {part.strip()}")
        start, end = (p.strip() for p in part.split("-", 1))
        start = _clock(start if ":" in start else f"{start}:00")
        end = (
            "24:00"
            if end in ("24", "24:00")
            else _clock(end if ":" in end else f"{end}:00")
        )
        parts.append(f"{start}-{end}")
    return ",".join(parts)


def _range(low: float, high: float) -> Any:
    return vol.All(vol.Coerce(float), vol.Range(min=low, max=high))


# Innstillinger som kan endres på siden (resten under «Konfigurer»)
PAGE_OPTIONS: dict[str, Any] = {
    "water_mode": vol.In(["auto", "schedule"]),
    "water_off_windows": _windows,
    **{key: _clock for key in OPT_COMFORT_TIMES},
    **{key: _range(5, 30) for key in OPT_COMFORT_TEMPS},
    "setback_degrees": _range(0.5, 6),
    "setback_kwh": _range(1, 80),
    "setback_until": _clock,
}


def _entry_info(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    c = entry.runtime_data
    load = c.load
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_"
    entities = {
        item.unique_id.removeprefix(prefix): item.entity_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id.startswith(prefix) and not item.disabled
    }
    blocked = load.blocked_entities
    heaters = []
    for heater in c.heaters.values():
        state = hass.states.get(heater.entity_id)
        heaters.append(
            {
                "entity_id": heater.entity_id,
                "name": state.name if state else heater.entity_id,
                "group": heater.group,
                "power_source": heater.power_source,
                "max_power": heater.max_power,
                "extra": heater.entity_id in c.extras,
                "blocked": heater.entity_id in blocked,
                "alarm": heater.alarm,
                "deviation": heater.deviation,
                "temperature": heater.temperature,
                "setpoint": heater.setpoint,
                "power": heater.power,
            }
        )
    status = load.tariff_status()
    comfort_points = []
    for time_key, temp_key in zip(OPT_COMFORT_TIMES, OPT_COMFORT_TEMPS, strict=True):
        when = parse_time(load.option(time_key))
        if when is not None:
            comfort_points.append(
                {"time": when.strftime("%H:%M"), "temp": load.option(temp_key)}
            )
    return {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "entities": entities,
        "heaters": heaters,
        "active_group": c.active_group,
        "groups": c.groups,
        "group_power_sources": c.power_sources,
        "sources": {
            "house": c.house_source,
            "current": load.current_source,
            "voltage": load.voltage_source,
            "charger_power": load.charger_power_source,
            "charger_status": load.charger_status,
            "soc": load.soc_source,
            "price": load.price_source,
            "water_heater": load.water.entity_id,
            "water_temp": load.water.temp_source,
            "water_power": load.water.power_source,
            "comfort": load.comfort.entity,
        },
        "fuse": load.fuse,
        "measured": {
            "amps": load.amps,
            "house_w": load.house,
            "base_w": load.base,
            "allowed_w": load.allowed,
            "car_w": load.car_w,
            "voltage": load.voltage,
            "fault": load.fault,
        },
        "level": load.level,
        "health": load.health.as_list(),
        "charger_failed": load.charger_failed,
        "order": load.order,
        "daily_peaks": dict(sorted(load.daily_peaks.items())),
        "tiers": parse_numbers(load.option(OPT_TIERS)),
        "tier_prices": parse_numbers(load.option(OPT_TIER_PRICES)),
        "tariff": None
        if status is None
        else {
            "label": status.label,
            "cost": status.cost,
            "average": status.average,
            "hour_allows": status.hour_allows,
            "to_next": status.to_next,
            "next_cost": status.next_cost,
            "reason": status.reason,
            "days": status.days,
            "target_label": status.target_label,
            "hour_source": load.hour_source,
            "hour_limit": load.hour_limit_used,
            "buffer": load.option("hour_buffer"),
        },
        "charging": {
            "reason": load.reason,
            "amps": load.charger_amps,
            "wanted": load.charger_wanted,
            "soc": load.soc,
            "kwh_left": load.charge_kwh_left,
            "kw": round(load.charge_kw, 2),
            "finish": load.charge_finish.isoformat() if load.charge_finish else None,
            "cost": load.charge_cost,
            "price": load.price,
            "session_kwh": round(load.session_kwh, 2),
            "plan": load.plan,
            "ready_by_departure": load.ready_by_departure,
            "cheap_now": load.is_cheap_hour(),
        }
        if load.charger
        else None,
        "water": {
            "reason": load.water.reason,
            "hours_today": load.water.hours_today,
            "rated": load.water.rated,
            "temperature": load.water.temperature,
        }
        if load.water.configured
        else None,
        "comfort": {
            "points": comfort_points,
            "setback_active": load.comfort.active,
            "lowered": load.comfort.lowered,
        }
        if load.comfort.configured
        else None,
        "demand": {
            "budget": c.demand.budget,
            "power": round(c.demand.power),
            "last_action": c.demand.last_action,
        }
        if c.demand.possible
        else None,
        "stats": {
            "week": load.stats.week,
            "current": load.stats.current,
            "previous": load.stats.previous,
            "struggling": load.stats.struggling(),
        },
        "notifications": {
            "items": load.notifier.as_list(),
            "unread": load.notifier.unread,
        },
        "options": {
            k: load.option(k)
            for k in (
                "max_current",
                "max_power",
                "hour_limit",
                "charge_mode",
                "target_soc",
                "departure",
                "battery_kwh",
                *PAGE_OPTIONS,
            )
        },
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/info"})
@callback
def ws_info(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Alt siden trenger som ikke står i tilstandene."""
    entries = [
        _entry_info(hass, entry)
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    connection.send_result(msg["id"], {"entries": entries})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/mark_read",
        vol.Optional("entry_id"): str,
    }
)
@callback
def ws_mark_read(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Merk varslene som lest."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        if msg.get("entry_id") not in (None, entry.entry_id):
            continue
        load = entry.runtime_data.load
        load.notifier.mark_read()
        load._notify()
        load._save()
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/set_option",
        vol.Required("entry_id"): str,
        vol.Required("key"): vol.In(list(PAGE_OPTIONS)),
        vol.Required("value"): vol.Any(str, int, float),
    }
)
@websocket_api.require_admin
@callback
def ws_set_option(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Endre én innstilling fra siden."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "Fant ikke oppføringen")
        return
    try:
        value = PAGE_OPTIONS[msg["key"]](msg["value"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, msg["key"]: value}
    )
    connection.send_result(msg["id"], {"value": value})
