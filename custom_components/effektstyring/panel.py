"""Egen side i menyen og websocket-API for den."""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
from typing import Any

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .config_flow import (
    NOTIFY_LISTS,
    OPTION_SECTIONS,
    TIER_FIRST,
    _notify_list,
    tier_options,
)
from .const import (
    CONF_HEATERS,
    CONF_METER_ENERGY,
    CONF_NORGES_SENSOR,
    CONF_OUTDOOR_TEMP,
    CONF_SPOT,
    CONF_VAC_CALENDAR,
    CONF_VAC_EXTRA,
    CONF_VAC_KEYWORD,
    CONF_VAC_PERSONS,
    CONF_VAC_PROXIMITY,
    DEFAULTS,
    DOMAIN,
    HEATER_CONTROLS,
    OPT_AGREEMENT,
    OPT_BATTERY_AUTO,
    OPT_BATTERY_KWH,
    OPT_BUFFER_AUTO,
    OPT_COMFORT_TEMPS,
    OPT_COMFORT_TIMES,
    OPT_FLOOR_ALTERNATE,
    OPT_FLOOR_PEAK,
    OPT_GRID_DAY,
    OPT_GRID_NAME,
    OPT_GRID_NIGHT,
    OPT_HEATER_CONTROL,
    OPT_LIST_FIXED_COUNTS,
    OPT_NORGES_CAP,
    OPT_SLEEP_HEATERS,
    OPT_STABLE_AUTO,
    OPT_STEP_AUTO,
    OPT_SUPPLIER_NAME,
    OPT_TIERS,
    OPT_VAC_DEVICES,
    OPT_WARM_LIMIT,
    OPT_WATER_DAY_END,
    OPT_WATER_HOURS,
    OPT_WATER_MODE,
    OPT_WATER_OFF_WINDOWS,
    PANEL_COMPONENT,
    PANEL_URL,
    STATIC_URL,
    VAC_ACTIONS,
    VAC_TYPES,
)
from .controller import LOSS_MIN_N
from .forecast import MIN_DAYS as FORECAST_MIN_DAYS
from .forecast import day_peaks
from .load import EMERGENCY_FACTOR, FUSE_EMERGENCY_HOLD
from .night_temp import parse_clock
from .notify import receiver_name, tts_available, tts_receivers
from .prices import as_info
from .setup_panel import apply as apply_setup
from .setup_panel import describe as describe_setup
from .tariff import parse_numbers
from .water_plan import profile, profile_days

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
    websocket_api.async_register_command(hass, ws_forget)
    websocket_api.async_register_command(hass, ws_vacation)
    websocket_api.async_register_command(hass, ws_setup)
    websocket_api.async_register_command(hass, ws_heater_control)


def _clock(value: Any) -> str:
    when = parse_clock(value)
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


def _field(key: str, field: Any, entry: Any = None) -> dict[str, Any]:
    """Beskriv et felt fra innstillingene for siden."""
    if key in TIER_FIRST:
        current = {**DEFAULTS, **(entry.options if entry else {})}
        options = tier_options(current.get(OPT_TIERS), key)
        return {
            "key": key,
            "type": "select",
            "options": [o["value"] for o in options],
            "labels": {o["value"]: o["label"] for o in options},
            "translation_key": key,
        }
    if field is None:
        return {"key": key, "type": "receivers"}
    if isinstance(field, selector.NumberSelector):
        c = field.config
        return {
            "key": key,
            "type": "number",
            "min": c.get("min"),
            "max": c.get("max"),
            "step": c.get("step"),
            "unit": c.get("unit_of_measurement", ""),
        }
    if isinstance(field, selector.SelectSelector):
        c = field.config
        return {
            "key": key,
            "type": "multi" if c.get("multiple") else "select",
            "options": [o if isinstance(o, str) else o["value"] for o in c["options"]],
            "translation_key": c.get("translation_key"),
        }
    if isinstance(field, selector.BooleanSelector):
        return {"key": key, "type": "boolean"}
    if isinstance(field, selector.TimeSelector):
        return {"key": key, "type": "time"}
    if key == OPT_SLEEP_HEATERS and entry is not None:
        c = entry.runtime_data
        heaters = list(c.heaters)
        return {
            "key": key,
            "type": "multi",
            "options": heaters,
            "labels": {h: c.load.name(h) if c.load is not None else h for h in heaters},
        }
    if isinstance(field, selector.EntitySelector):
        if field.config.get("multiple"):
            domain = field.config.get("domain")
            return {
                "key": key,
                "type": "entities",
                "domain": domain if isinstance(domain, list) else [domain],
            }
        return {"key": key, "type": "entity", "domain": field.config.get("domain")}
    return {"key": key, "type": "text"}


def _fields() -> dict[str, Any]:
    """Alle felt i innstillingene: nøkkel -> selector (None = mottakerliste)."""
    return {
        str(key): field
        for fields in OPTION_SECTIONS.values()
        for key, field in fields.items()
    }


def _optional(key: str) -> bool:
    return any(
        isinstance(k, vol.Optional) and str(k) == key
        for fields in OPTION_SECTIONS.values()
        for k in fields
    )


def _settings(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    """Innstillingene til siden: seksjoner, felt, verdier og valg."""
    c = entry.runtime_data
    load = c.load
    shown = {
        "rotation": True,
        "limits": load.active,
        "tariff": bool(c.house_source),
        "price": bool(c.house_source),
        "supplier": bool(c.house_source),
        "car": bool(load.charger),
        "water": load.water.configured,
        "comfort": load.comfort.configured,
        "notify": True,
        "vacation": True,
    }
    sections = []
    for name, fields in OPTION_SECTIONS.items():
        if not shown[name]:
            continue
        items = []
        for key, field in fields.items():
            key = str(key)
            if (
                key in (*OPT_COMFORT_TIMES, *OPT_COMFORT_TEMPS)
                and not load.comfort.entity
            ):
                continue
            if key.startswith("setback_") and not load.comfort.setback_entities:
                continue
            items.append(_field(key, field, entry))
        sections.append({"name": name, "fields": items})
    current = {**DEFAULTS, **entry.options}
    values = {f["key"]: current.get(f["key"]) for s in sections for f in s["fields"]}
    chosen = [n for k in NOTIFY_LISTS for n in _notify_list(values.get(k))]
    receivers = [*tts_receivers(hass), *(n for n in chosen if n)]
    return {
        "sections": sections,
        "values": values,
        "receivers": [
            {"id": r, "name": receiver_name(r)} for r in dict.fromkeys(receivers)
        ],
        "tts_soner": tts_available(hass),
        "setup": describe_setup(hass, entry),
    }


def _validate_option(key: str, value: Any) -> Any:
    """Kontroller en verdi med samme regler som innstillingsdialogen."""
    fields = _fields()
    if key not in fields:
        raise vol.Invalid("Ukjent innstilling")
    field = fields[key]
    if key in TIER_FIRST:
        first = TIER_FIRST[key][0]
        value = str(value if value not in (None, "") else first)
        if value != first and not (value.isdigit() and int(value) <= 20):
            raise vol.Invalid("Ugyldig trinn")
        return value
    if field is None or key in NOTIFY_LISTS:
        if not isinstance(value, (list, str)):
            raise vol.Invalid("Forventet en liste")
        return _notify_list(value)
    if value in ("", None) and _optional(key):
        return ""
    if key == OPT_WATER_OFF_WINDOWS:
        return _windows(value)
    if isinstance(field, selector.TimeSelector):
        return _clock(value)
    if (
        isinstance(field, selector.EntitySelector)
        and field.config.get("multiple")
        and isinstance(value, str)
    ):
        value = [v.strip() for v in value.replace(";", ",").split(",") if v.strip()]
    if isinstance(field, selector.NumberSelector) and isinstance(value, str):
        value = value.replace(",", ".").strip()
    result = field(value)
    if isinstance(field, selector.TextSelector):
        result = str(result).strip()
    return result


def _heat_info(c: Any) -> dict[str, Any]:
    """Varme nå mot mest mulig, og snittet."""
    now = c.heat_now()
    local = dt_util.now()
    hours = (local - dt_util.start_of_local_day()).total_seconds() / 3600
    days = list(c.heat_days.values())[-7:]
    return {
        "now": {k: round(v) for k, v in now.items()},
        "max": {k: round(v) for k, v in c.heat_max().items()},
        "avg_today": round(c.heat_kwh_today / hours * 1000) if hours > 0.25 else None,
        "avg_7d": round(sum(days) / len(days) / 24 * 1000) if days else None,
        "days": len(days),
    }


def _prices_info(c: Any) -> dict[str, Any]:
    """Prisene nå, alt inkludert, med oppdeling."""
    p = c.prices()
    return {
        "agreement": as_info(p.agreement),
        "norgespris": as_info(p.norgespris),
        "spot": as_info(p.spot),
        "spot_raw": as_info(p.over_cap),
        "night": p.night,
    }


def _learn_items(c: Any, events: list[dict[str, Any]], now: datetime) -> list[dict]:
    """Alt som læres, med fase: første læring, lærer underveis, satt av deg, mangler."""
    load = c.load
    last: dict[str, dict[str, Any]] = {}
    for event in events:  # nyest først
        last.setdefault(event["name"], event)
    items: list[dict[str, Any]] = []

    def add(
        key: str,
        area: str,
        name: str,
        value: float | None,
        unit: str,
        n: int,
        need: int,
        *,
        event: str | None = None,
        start: float | None = None,
        phase: str | None = None,
        note: str = "",
        spark: str | None = None,
    ) -> None:
        if phase is None:
            phase = "ongoing" if n >= need else "first"
        items.append(
            {
                "key": key,
                "area": area,
                "name": name,
                "value": value,
                "unit": unit,
                "n": n,
                "need": need,
                "start": start,
                "phase": phase,
                "note": note,
                "spark": spark,
                "changed": last.get(event or name),
            }
        )

    water = load.water
    if water.configured:
        mode = water.option(OPT_WATER_MODE)
        names = {
            "night": "natt",
            "day": "dagpåfylling",
            "spot": "behov per døgn",
            "morning": "påfylling før kl. 06",
        }
        blocks = {
            "spot": ["spot"],
            "smart": ["night", "day"],
            "learned": ["night", "morning"],
        }.get(mode, [])
        for block in blocks:
            n = len(water.needs.get(block) or [])
            add(
                f"water_{block}",
                "water",
                f"Bereder: {names[block]}",
                round(water.need(block).total_seconds() / 60),
                "min",
                n,
                3,
                event=f"Bereder {names[block]}",
                start=float(water.option(OPT_WATER_HOURS)) * 60
                if block == "night"
                else None,
                spark=f"water_{block}",
            )
        add(
            "water_power",
            "water",
            "Bereder: effekt",
            round(water.learned_power) if water.learned_power else None,
            "W",
            1 if water.learned_power else 0,
            1,
            phase=None if water.power_source else "missing",
            note="" if water.power_source else "mangler effektsensor",
            spark="water_power",
        )
        if water.power_source and not (
            water.temp_source and water.temperature is not None
        ):
            add(
                "water_check",
                "water",
                "Bereder: sjekkrunder",
                water.check_interval,
                "t",
                len(water.checks),
                3,
                event="Bereder sjekkrunde",
                start=3.0,
                note="hvor ofte den trenger varme utenfor blokkene",
                spark="water_check",
            )
            if mode == "learned":
                add(
                    "water_evening",
                    "water",
                    "Bereder: av før kl. 22",
                    water.evening_off,
                    "t",
                    len(water.needs.get("night") or []),
                    3,
                    event="Bereder av før kl. 22",
                    start=5.0,
                    note="hverdager; kortere når den må varme lenge kl. 22",
                )
            else:
                add(
                    "water_quiet",
                    "water",
                    "Bereder: sjekk i av-tid",
                    water.quiet_after,
                    "t",
                    sum(1 for c in water.checks if c.get("quiet")),
                    3,
                    event="Bereder sjekk i av-tid",
                    start=5.0,
                    note="timer uten varme før den sjekkes i av-perioder og travle timer",
                    spark="water_quiet",
                )
        if water.full_temp is not None:
            add(
                "water_full_temp",
                "water",
                "Bereder: temperatur ved full tank",
                water.full_temp,
                "°C",
                1,
                1,
                spark="water_full_temp",
            )
    for h in c.heaters.values():
        name = load.name(h.entity_id)
        if h.manual_power:
            add(
                f"heater:{h.entity_id}",
                "heaters",
                f"{name}: effekt",
                h.manual_power,
                "W",
                1,
                1,
                phase="manual",
                note="satt av deg",
            )
        elif h.power_source:
            add(
                f"heater:{h.entity_id}",
                "heaters",
                f"{name}: effekt",
                round(h.learned_power) if h.learned_power else None,
                "W",
                1 if h.learned_power else 0,
                1,
                event=name,
                note="" if h.learned_power else "venter på at ovnen trekker strøm",
                spark=f"heater:{h.entity_id}",
            )
        add(
            f"cool:{h.entity_id}",
            "cooling",
            f"{name}: nedkjøling",
            h.cool_rate,
            "°/t",
            h.cool_n,
            3,
            event=f"{name}: nedkjøling",
            spark=f"cool:{h.entity_id}",
        )
        if c.outdoor_source:
            add(
                f"loss:{h.entity_id}",
                "cooling",
                f"{name}: varmetap mot ute",
                h.loss_k,
                "°/t per °C",
                h.loss_n,
                LOSS_MIN_N,
                event=f"{name}: varmetap",
                note="hvor fort rommet faller per grad forskjell inne–ute",
            )
    for f in c.floor_alt.floors.values():
        name = load.name(f.entity_id)
        add(
            f"floor:{f.entity_id}",
            "floors",
            f"{name}: varmetid",
            round(f.expected_run),
            "min",
            len(f.runs),
            3,
            event=f"{name}: varmetid",
            start=50.0,
            note="hvor lenge gulvvarmen varmer per gang",
            spark=f"floor:{f.entity_id}",
        )
        off = f.expected_off
        add(
            f"floor_off:{f.entity_id}",
            "floors",
            f"{name}: hviletid",
            round(off) if off is not None else None,
            "min",
            len(f.offs),
            3,
            note="hvor lenge gulvet står av mellom periodene",
        )
        add(
            f"floor_cool:{f.entity_id}",
            "floors",
            f"{name}: nedkjøling",
            f.cool_rate,
            "°/t",
            len(f.cools),
            3,
            note=f"venter høyst {round(f.max_wait.total_seconds() / 60)} min på tur"
            if f.cool_rate
            else "venter høyst 30 min på tur til det er lært",
        )
    vac = c.vacation
    if vac.configured:
        for entity_id in vac.entities():
            dev = vac.device(entity_id)
            if dev["action"] == "keep":
                continue
            item = vac.learned.get(entity_id, {})
            name = vac.name(entity_id)
            add(
                f"vac_heat:{entity_id}",
                "vacation",
                f"{name}: oppvarming etter ferie",
                item.get("heat") or vac._rate(entity_id),
                "°/t",
                int(item.get("heat_n", 0)),
                1,
                event=f"{name}: oppvarming",
                note="fra innstillingene til den har varmet opp etter en ferie"
                if not item.get("heat")
                else "",
                spark=f"vac_heat:{entity_id}",
            )
            add(
                f"vac_cool:{entity_id}",
                "vacation",
                f"{name}: nedkjøling før ferie",
                item.get("cool"),
                "°/t",
                int(item.get("cool_n", 0)),
                1,
                event=f"{name}: nedkjøling",
                note="hvor tidlig den senkes før dere reiser",
                spark=f"vac_cool:{entity_id}",
            )
    if load.charger:
        auto = {
            "stable": bool(load.option(OPT_STABLE_AUTO)),
            "buffer": bool(load.option(OPT_BUFFER_AUTO)),
            "step": bool(load.option(OPT_STEP_AUTO)),
        }
        labels = {
            "stable": ("Stabiliseringsbuffer", "kWh"),
            "buffer": ("Buffer timesgrense", "kWh"),
            "step": ("Minste endring", "A"),
        }
        for kind, (label, unit) in labels.items():
            add(
                f"tune_{kind}",
                "charging",
                f"Lading: {label.lower()}",
                getattr(load.tuner, kind),
                unit,
                0 if getattr(load.tuner, kind) is None else 1,
                1,
                event=label,
                phase=None if auto[kind] else "manual",
                note="" if auto[kind] else "fast verdi",
                spark=f"tune_{kind}",
            )
        add(
            "car_ramp",
            "charging",
            "Lading: tid til bilen er i gang",
            round(load.car_ramp_s),
            "s",
            load.car_ramp_n,
            3,
            start=60.0,
            note=f"så lenge regnes en ny start med før den er målt: {round(load.start_window)} s",
        )
        add(
            "car_ratio",
            "charging",
            "Lading: andel av grensen bilen trekker",
            round(load.car_ratio * 100),
            "%",
            load.car_ratio_n,
            5,
            start=100.0,
            note="brukes når bilen nettopp har startet eller fått ny grense",
        )
        used = [s for s in load.battery.sessions if s.get("used")]
        add(
            "battery",
            "charging",
            "Lading: batteristørrelse",
            load.battery_kwh,
            "kWh",
            len(used),
            1,
            event="Batteristørrelse",
            phase=None if load.option(OPT_BATTERY_AUTO) else "manual",
            note="lærer av ladinger med minst 20 % økning"
            if load.option(OPT_BATTERY_AUTO)
            else "satt av deg",
            spark="battery",
        )
    if load.active:
        names = {
            "low": "lav prioritet",
            "medium": "medium prioritet",
            "water": "bereder",
        }
        for level, kind in enumerate(load.order, start=1):
            value = load.drop.get(level)
            add(
                f"drop_{level}",
                "shed",
                f"Trinn {level} ({names.get(kind, kind)}): frigjort effekt",
                value,
                "W",
                1 if value is not None else 0,
                1,
                event=f"Utkobling trinn {level}: frigjort",
                note="måles når trinnet kobles ut; trinnet kobles inn igjen når det er så mye ledig",
            )
    normal_hours = c.normal_hourly(now)
    days = profile_days(normal_hours)
    add(
        "profile",
        "house",
        "Husprofil (forbruk per klokketime)",
        days,
        "døgn",
        days,
        7,
        note="brukes av berederen og prognosene",
    )
    history = len(day_peaks(normal_hours, dt_util.as_local(now).date()))
    add(
        "forecast",
        "house",
        "Prognoser: trinn og forbruk",
        history,
        "døgn",
        history,
        FORECAST_MIN_DAYS,
        note="vises når det er nok hele døgn",
    )
    return items


def _learning_info(c: Any) -> dict[str, Any]:
    """Alt som læres, til Læring-fanen."""
    load = c.load
    now = dt_util.utcnow()
    normal_hours = c.normal_hourly(now)
    water = load.water
    events = list(c.learn.events)
    # Eldre justeringer av ladingen (før den samlede loggen fantes)
    first_charging = min(
        (e["time"] for e in events if e["area"] == "charging"), default=None
    )
    for item in load.tuner.log:
        if first_charging is None or item["time"] < first_charging:
            events.append(
                {
                    "time": item["time"],
                    "area": "charging",
                    "name": {
                        "stable": "Stabiliseringsbuffer",
                        "buffer": "Buffer timesgrense",
                        "step": "Minste endring",
                    }.get(item["kind"], item["kind"]),
                    "from": item["from"],
                    "to": item["to"],
                    "unit": item["unit"],
                    "why": item["why"],
                }
            )
    events.sort(key=lambda e: e["time"], reverse=True)
    return {
        "items": _learn_items(c, events, now),
        "floor_alt": {
            **c.floor_alt.info(),
            "names": {e: load.name(e) for e in c.floor_alt.floors},
            "enabled": bool(c.option(OPT_FLOOR_ALTERNATE)),
            "peak_enabled": bool(c.option(OPT_FLOOR_PEAK)),
        },
        "events": events[:200],
        "plan_log": load.plan_log.summary() if load.charger else None,
        "days": c.learn.days,
        "meter_days": {
            d: [round(v[0], 2), round(v[1], 2)] for d, v in c.learn.meter_days.items()
        },
        "meter_deviation": c.learn.meter_deviation(),
        "meter_corrected": round(c.energy.jumped, 2),
        "meter_ahead": c.energy.deviation,
        "profile": {
            "workday": profile(normal_hours, now, workday=True),
            "offday": profile(normal_hours, now, workday=False),
            "days": profile_days(normal_hours),
        },
        "heaters": [
            {
                "entity_id": h.entity_id,
                "name": load.name(h.entity_id),
                "learned": round(h.learned_power) if h.learned_power else None,
                "manual": h.manual_power,
                "power_source": h.power_source,
            }
            for h in c.heaters.values()
        ],
        "water": {
            "configured": water.configured,
            "mode": water.option(OPT_WATER_MODE),
            "power": round(water.learned_power) if water.learned_power else None,
            "needs": {
                k: round(water.need(k).total_seconds() / 60)
                for k in ("night", "day", "spot", "morning")
            },
            "counts": {k: len(v) for k, v in water.needs.items()},
            "history": water.history,
            "plan": water.plan,
            "reason": water.plan_reason,
            "full_temp": water.full_temp,
            "start_hours": float(water.option(OPT_WATER_HOURS)),
            "check_interval": water.check_interval,
            "quiet_after": water.quiet_after,
            "evening_off": water.evening_off,
            "next_check": water.next_check.isoformat() if water.next_check else None,
            "checks": water.checks[-14:],
            "checks_on": bool(water.power_source)
            and not (water.temp_source and water.temperature is not None),
        }
        if water.configured
        else None,
        "charging": {
            "stable": load.tuner.stable,
            "buffer": load.tuner.buffer,
            "step": load.tuner.step,
            "auto": {
                "stable": bool(load.option(OPT_STABLE_AUTO)),
                "buffer": bool(load.option(OPT_BUFFER_AUTO)),
                "step": bool(load.option(OPT_STEP_AUTO)),
            },
            "battery": {
                "learned": load.battery.learned,
                "set": float(load.option(OPT_BATTERY_KWH)),
                "auto": bool(load.option(OPT_BATTERY_AUTO)),
                "used": load.battery_kwh,
                "sessions": list(reversed(load.battery.sessions)),
            },
        }
        if load.charger
        else None,
    }


def _name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return state.name if state else entity_id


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
                "power_source": heater.power_source,
                "max_power": heater.max_power,
                "blocked": heater.entity_id in blocked,
                "alarm": heater.alarm,
                "deviation": heater.deviation,
                "warm_off": heater.deviation is not None
                and heater.deviation >= float(c.option(OPT_WARM_LIMIT))
                and not c._heating(heater),
                "temperature": heater.temperature,
                "setpoint": heater.setpoint,
                "power": heater.power,
                "learned_power": heater.learned_power,
                "manual_power": heater.manual_power,
                "mode": heater.mode,
                "on_today": heater.on_today,
                "cool_rate": heater.cool_rate,
                "cool_n": heater.cool_n,
                "loss_k": heater.loss_k,
                "loss_n": heater.loss_n,
                "open_suspect": heater.open_suspect is not None,
                "cool_now": heater.cool_at(c.outdoor_temp),
                "cool_cold": heater.cool_at(-10.0)
                if heater.loss_n >= LOSS_MIN_N
                else None,
                "controlled_today": heater.extra_today,
                "door": heater.paused,
                "hot": heater.hot,
                "control": heater.control,
                "lower": heater.lower,
                "boost": heater.boost,
                "temp_sensor": heater.temp_sensor,
                "normal": heater.normal,
                "lowered": heater.lowered,
                "door_open": heater.open_since is not None,
                "has_openings": bool(heater.openings),
                "openings": heater.openings,
                "door_mode": heater.door_mode,
                "sleep": c.heater_list.sleep_signals(heater.entity_id),
                "sleep_priority": c.heater_list.priority(heater),
                **c.night_info(heater.entity_id),
                "door_on_today": heater.door_on_today,
                "opened_today": heater.opened_today,
                "open_minutes": round(heater.open_seconds_today / 60),
            }
        )
    floors = []
    for entity_id, source in c.floors.items():
        state = hass.states.get(entity_id)
        attrs = state.attributes if state else {}
        floors.append(
            {
                "entity_id": entity_id,
                "name": state.name if state else entity_id,
                "power_source": source,
                "temperature": attrs.get("current_temperature"),
                "setpoint": attrs.get("temperature"),
                "action": attrs.get("hvac_action"),
                "vacation": entity_id in c.vacation.applied,
                # Den faste temperaturen (også mens den venter, senket 2 grader)
                "normal": c.floor_alt.normal(entity_id),
                "waiting": c.floor_alt.waiting(entity_id),
            }
        )
    status = load.tariff_status()
    comfort_points = []
    for time_key, temp_key in zip(OPT_COMFORT_TIMES, OPT_COMFORT_TEMPS, strict=True):
        when = parse_clock(load.option(time_key))
        if when is not None:
            comfort_points.append(
                {"time": when.strftime("%H:%M"), "temp": load.option(temp_key)}
            )
    return {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "entities": entities,
        "heaters": heaters,
        "floors": floors,
        "floor_alt": {
            **c.floor_alt.info(),
            "enabled": bool(c.option(OPT_FLOOR_ALTERNATE)),
            "peak_enabled": bool(c.option(OPT_FLOOR_PEAK)),
        },
        "heat": _heat_info(c),
        "outdoor": {
            "temperature": c.outdoor_temp,
            "source": c.outdoor_source,
            "chosen": bool(c.data.get(CONF_OUTDOOR_TEMP)),
        },
        "ventilation": c.ventilation.info() if c.ventilation.configured else None,
        "problems": {
            "deviations": [
                {
                    "entity_id": h.entity_id,
                    "name": load.name(h.entity_id),
                    "kind": h.kind,
                    "deviation": h.deviation,
                    "since": h.since.isoformat() if h.since else None,
                }
                for h in c.alarms
            ],
            "failed": [load.name(e) for e in c.command_failures],
            "unavailable": [load.name(e) for e in c.unavailable_heaters],
            "hot": [{"name": c._where(e), "temp": t} for e, t in c.hot_rooms()],
        },
        "fire": {
            "active": c.fire,
            "since": c.fire_since.isoformat() if c.fire_since else None,
            "sensors": [c._where(e) for e in c.smoke_active()],
            "count": len(c.smoke_sensors),
        },
        "list": {
            "budget": c.heater_list.budget,
            "used": round(c.heater_list.used),
            "budget_mode": c.heater_list.budget_mode,
            "boost": round(c.heater_list.boost_w),
            "mode": c.heater_list.limit_mode,
            "max_count": c.heater_list.max_count,
            "count": len(
                [
                    e
                    for e in c.heater_list.on
                    if c.heaters[e].mode == "auto" or c.option(OPT_LIST_FIXED_COUNTS)
                ]
            ),
            "last_action": c.heater_list.last_action,
        },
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
        "fuse_over": {
            "now": load.fuse_over,
            "emergency_a": round(load.fuse * EMERGENCY_FACTOR, 1),
            "emergency_after_s": FUSE_EMERGENCY_HOLD,
            "week": {
                key: load.stats.current.get(key, 0)
                for key in (
                    "fuse_over",
                    "fuse_over_s",
                    "fuse_over_max_a",
                    "fuse_over_longest_s",
                )
            },
            "log": list(reversed(load.fuse_log))[:20],
        },
        "measured": {
            "amps": load.amps,
            "house_w": load.house,
            "base_w": load.base,
            "allowed_w": load.allowed,
            "car_w": load.car_w,
            "voltage": load.voltage,
            "fault": load.fault,
            "hour_rate_w": load.hour_rate,
            "day_max": load.day_max
            if load.day_max.get("day") == dt_util.now().date().isoformat()
            else {},
        },
        "cost": {
            **c.cost.summary(dt_util.now()),
            "has_spot": bool(c.data.get(CONF_SPOT)),
            "prices": _prices_info(c),
            "agreement": c.option(OPT_AGREEMENT),
            "norges_sensor": bool(c.data.get(CONF_NORGES_SENSOR)),
            "cap": float(c.option(OPT_NORGES_CAP)),
            "fixed_fee": c.monthly_fees()["grid"],
            "supplier_monthly": c.monthly_fees()["supplier"],
            "supplier_name": c.option(OPT_SUPPLIER_NAME) or "Strømselskap",
            "grid_name": c.option(OPT_GRID_NAME) or "Nettselskap",
            "grid_set": bool(
                float(c.option(OPT_GRID_DAY)) or float(c.option(OPT_GRID_NIGHT))
            ),
            "names": {
                **{k: name for k, (_s, name) in c.consumers().items()},
                "rest": "Resten av huset",
            },
        }
        if c.house_source
        else None,
        "level": load.level,
        "health": load.health.as_list(),
        "charger_failed": load.charger_failed,
        "order": load.order,
        "shed_out": [_name(hass, e) for e in sorted(load.blocked_entities)],
        "shed_queue": [_name(hass, e) for e in load.shed_queue()[:8]],
        "daily_peaks": dict(sorted(load.daily_peaks.items())),
        "power_now": c.power_now(),
        "peak_measured": load.peak_measured,
        "peak_hours": load.peak_hours,
        "tips": c.tips(),
        "forecast": c.forecast(),
        "vacation": c.vacation.summary(dt_util.utcnow()),
        "learning": _learning_info(c),
        "meter": bool(c.data.get(CONF_METER_ENERGY)),
        "tiers": parse_numbers(load.option(OPT_TIERS)),
        "tier_prices": load.tier_prices(),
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
            "likely_label": status.likely_label,
            "likely_average": status.likely_average,
            "likely_tier": status.likely_tier,
            "tier": status.tier,
            "hours": {
                day: {h: [v[0], bool(v[1])] for h, v in hours.items()}
                for day, hours in load.hour_log.items()
            },
            "hour_source": load.hour_source,
            "hour_limit": load.hour_limit_used,
            "buffer": load.hour_buffer_kwh,
        },
        "tuning": {
            **load.tuner.summary(),
            "stable_now": load.stable_kwh,
            "buffer_now": load.hour_buffer_kwh,
            "step_now": load.car_step,
        }
        if load.charger
        else None,
        "charge_stats": {
            **load.charge_stats.summary(dt_util.utcnow()),
            "log": load.charge_stats.as_list(),
        }
        if load.charger
        else None,
        "charging": {
            "base_avg_w": load.base_avg_w,
            "settling": load.settling,
            "hour_estimate": load.hour_estimate,
            "adjust_cause": load.adjust_cause,
            "commands_last_hour": load.commands_last_hour(),
            "raises_held": load.raises_held,
            "paused_until": load.charger_paused_until.isoformat()
            if load.charger_paused_until
            else None,
            "reason": load.reason,
            "amps": load.charger_amps,
            "wanted": load.charger_wanted,
            "possible": load.charger_possible,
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
            "mode": load.water.option(OPT_WATER_MODE),
            "plan": load.water.plan,
            "plan_reason": load.water.plan_reason,
            "needs": {
                k: round(load.water.need(k).total_seconds() / 60)
                for k in ("night", "day", "spot", "morning")
            },
            "learned": {k: len(v) for k, v in load.water.needs.items()},
            "last_full": load.water.last_full.isoformat()
            if load.water.last_full
            else None,
            "full_temp": load.water.full_temp,
            "day_end": float(load.water.option(OPT_WATER_DAY_END)),
            "evening_off": load.water.evening_off,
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
        "stats": {
            "week": load.stats.week,
            "current": load.stats.current,
            "previous": load.stats.previous,
            "struggling": load.stats.struggling(),
        },
        "cooking": {
            "active": c.cooking.active,
            "week": c.cooking.stats.week(dt_util.utcnow()),
            "month": c.cooking.stats.days(dt_util.utcnow(), 30),
            "sessions": c.cooking.stats.sessions[-10:][::-1],
        },
        "settings": _settings(hass, entry),
        "timeline": load.timeline.as_list(),
        "last_month": load.last_month,
        "tier_limit": load.tier_limit if status is not None else None,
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
        load._save(urgent=True)
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/forget",
        vol.Required("entry_id"): str,
        vol.Required("area"): vol.In(
            ["water", "heaters", "charging", "battery", "floors"]
        ),
    }
)
@websocket_api.require_admin
@callback
def ws_forget(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Glem det lærte for et område (ny bereder, ny ovn, ny bil)."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
    ):
        connection.send_error(msg["id"], "not_found", "Fant ikke oppføringen")
        return
    c = entry.runtime_data
    area = msg["area"]
    if area == "water":
        c.load.water.forget()
        c.learn.note(
            "water", "Bereder", None, None, "", "glemt: starter læringen på nytt"
        )
    elif area == "heaters":
        for heater in c.heaters.values():
            heater.learned_power = None
        c._learners.clear()
        c.learn.noted = {
            k: v for k, v in c.learn.noted.items() if not k.startswith("heater:")
        }
        c.learn.note(
            "heaters", "Ovner", None, None, "", "glemt: merkeeffekten læres på nytt"
        )
    elif area == "floors":
        for f in c.floor_alt.floors.values():
            f.runs = []
        c.learn.noted = {
            k: v for k, v in c.learn.noted.items() if not k.startswith("floor:")
        }
        c.learn.note(
            "floors", "Gulvvarme", None, None, "", "glemt: varmetiden læres på nytt"
        )
    elif area == "battery":
        c.load.battery.forget()
        c.learn.note(
            "charging", "Batteristørrelse", None, None, "", "glemt: læres på nytt"
        )
    else:
        for kind in ("stable", "buffer", "step"):
            c.load.tuner.reset(kind)
        c.learn.note(
            "charging",
            "Lading",
            None,
            None,
            "",
            "glemt: bufferne starter fra innstillingene",
        )
    c._save()
    c.load._save(urgent=True)
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/set_option",
        vol.Required("entry_id"): str,
        vol.Required("key"): str,
        vol.Required("value"): vol.Any(str, int, float, bool, list, None),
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
        value = _validate_option(msg["key"], msg["value"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    options = {**entry.options, msg["key"]: value}
    hass.config_entries.async_update_entry(entry, options=options)
    connection.send_result(msg["id"], {"value": value})


def _when(value: Any) -> datetime | None:
    parsed = dt_util.parse_datetime(str(value or ""))
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
    return dt_util.as_utc(parsed)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/setup",
        vol.Required("entry_id"): str,
        vol.Required("changes"): dict,
    }
)
@websocket_api.require_admin
@callback
def ws_setup(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Lagre endringer i oppsettet. Integrasjonen lastes på nytt."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "Fant ikke oppføringen")
        return
    try:
        data = apply_setup(hass, entry, msg["changes"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], "invalid_format", str(err))
        return
    hass.config_entries.async_update_entry(entry, data=data)
    connection.send_result(msg["id"], {})


# Feltene på Ferie-fanen som ligger i oppsettet: domene, og om det er en liste
VAC_SETUP = {
    CONF_VAC_EXTRA: ("climate", True),
    CONF_VAC_CALENDAR: ("calendar", False),
    CONF_VAC_KEYWORD: (None, False),
    CONF_VAC_PERSONS: ("person", True),
    CONF_VAC_PROXIMITY: ("sensor", True),
}


def _vacation_setup(entry: Any, field: str | None, value: Any) -> dict[str, Any]:
    """Oppsettet med det nye valget. Tomt valg fjerner feltet."""
    if field not in VAC_SETUP:
        raise vol.Invalid("Ukjent felt")
    domain, many = VAC_SETUP[field]
    if many != isinstance(value, list) and value is not None:
        raise vol.Invalid("Ugyldig verdi")
    if domain is not None and value:
        for entity_id in value if many else [value]:
            if not cv.entity_domain(domain)(entity_id):
                raise vol.Invalid("Ugyldig verdi")
    if field == CONF_VAC_EXTRA and set(value or []) & set(
        entry.data.get(CONF_HEATERS) or []
    ):
        raise vol.Invalid("Ovnene i listen er allerede med")
    data = {k: v for k, v in entry.data.items() if k != field}
    if isinstance(value, str):
        value = value.strip()
    return {**data, field: value} if value else data


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/vacation",
        vol.Required("entry_id"): str,
        vol.Required("action"): vol.In(
            ["add", "delete", "now", "stop", "device", "setup"]
        ),
        vol.Optional("trip_id"): str,
        vol.Optional("name"): str,
        vol.Optional("start"): str,
        vol.Optional("end"): vol.Any(str, None),
        vol.Optional("entity_id"): str,
        vol.Optional("device_type"): vol.In(VAC_TYPES),
        vol.Optional("device_action"): vol.In(VAC_ACTIONS),
        vol.Optional("temp"): vol.All(vol.Coerce(float), vol.Range(min=5, max=30)),
        vol.Optional("field"): vol.In(list(VAC_SETUP)),
        vol.Optional("value"): vol.Any([str], str, None),
    }
)
@websocket_api.require_admin
@callback
def ws_vacation(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Ferie: legg til og fjern turer, borte nå, og innstilling per termostat."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
    ):
        connection.send_error(msg["id"], "not_found", "Fant ikke oppføringen")
        return
    c = entry.runtime_data
    vac = c.vacation
    action = msg["action"]
    if action == "add":
        start, end = _when(msg.get("start")), _when(msg.get("end"))
        if start is None or end is None or end <= start:
            connection.send_error(
                msg["id"], "invalid_format", "Hjemkomst må være etter avreise"
            )
            return
        vac.add_trip(msg.get("name") or "Ferie", start, end)
    elif action == "delete":
        vac.delete_trip(msg.get("trip_id") or "")
    elif action == "now":
        vac.start_now(_when(msg.get("end")))
    elif action == "stop":
        vac.stop_now()
    elif action == "setup":
        # Entitetene ligger i oppsettet: endringen laster integrasjonen på nytt
        try:
            data = _vacation_setup(entry, msg.get("field"), msg.get("value"))
        except vol.Invalid as err:
            connection.send_error(msg["id"], "invalid_format", str(err))
            return
        hass.config_entries.async_update_entry(entry, data=data)
        connection.send_result(msg["id"], {})
        return
    else:
        entity_id = msg.get("entity_id")
        if entity_id not in vac.entities():
            connection.send_error(msg["id"], "not_found", "Ukjent termostat")
            return
        current = vac.device(entity_id)
        devices = dict(entry.options.get(OPT_VAC_DEVICES) or {})
        stored = devices.get(entity_id) or {}
        kind = msg.get("device_type", current["type"])
        # Bytter type uten egen temperatur: standard for den nye typen (20° gulvvarme)
        temp = msg.get("temp", stored.get("temp"))
        devices[entity_id] = {
            "type": kind,
            "action": msg.get("device_action", current["action"]),
            **({"temp": temp} if temp is not None else {}),
        }
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, OPT_VAC_DEVICES: devices}
        )
        if entity_id not in c.heaters and (kind == "pump") != (
            current["type"] == "pump"
        ):
            # Varmepumper er ikke med i gulvvarmens veksling
            hass.config_entries.async_schedule_reload(entry.entry_id)
    c.refresh()
    entry.async_create_background_task(
        hass, vac.async_step(dt_util.utcnow()), f"{DOMAIN} ferie"
    )
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/heater_control",
        vol.Required("entry_id"): str,
        vol.Required("entity_id"): str,
        vol.Optional("mode"): vol.In(HEATER_CONTROLS),
        vol.Optional("lower"): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=10)),
        vol.Optional("boost"): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=10)),
        vol.Optional("sensor"): vol.Any(str, None),
        vol.Optional("normal"): vol.All(vol.Coerce(float), vol.Range(min=5, max=35)),
        vol.Optional("door"): vol.In(("off", "log", "warn")),
        vol.Optional("sleep"): [str],
        vol.Optional("night"): vol.Any(
            None, vol.All(vol.Coerce(float), vol.Range(min=5, max=35))
        ),
        vol.Optional("day"): vol.All(vol.Coerce(float), vol.Range(min=5, max=35)),
        vol.Optional("night_from"): vol.Any(None, str),
        vol.Optional("night_to"): vol.Any(None, str),
    }
)
@websocket_api.require_admin
@callback
def ws_heater_control(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Styring per ovn: av og på eller senk settpunkt, og ekstern sensor."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
    ):
        connection.send_error(msg["id"], "not_found", "Fant ikke oppføringen")
        return
    entity_id = msg["entity_id"]
    c = entry.runtime_data
    if entity_id in c.floors and "normal" in msg:
        # Gulvvarme: vanlig settpunkt, også mens den venter på tur
        entry.async_create_background_task(
            hass,
            c.floor_alt.async_set_normal(entity_id, msg["normal"]),
            f"{DOMAIN} gulvvarme settpunkt",
        )
        connection.send_result(msg["id"], {})
        return
    if entity_id not in c.heaters:
        connection.send_error(msg["id"], "not_found", "Ukjent ovn")
        return
    if "day" in msg:
        entry.async_create_background_task(
            hass,
            entry.runtime_data.async_set_day(entity_id, msg["day"]),
            f"{DOMAIN} dagtemperatur",
        )
        if len(msg) <= 5:
            connection.send_result(msg["id"], {})
            return
    if "normal" in msg:
        entry.async_create_background_task(
            hass,
            entry.runtime_data.async_set_normal(entity_id, msg["normal"]),
            f"{DOMAIN} settpunkt",
        )
        if len(msg) <= 5:  # bare temperaturen: ingen endring i styringen
            connection.send_result(msg["id"], {})
            return
    sensor = msg.get("sensor", ...)
    if sensor not in (..., None, "") and hass.states.get(sensor) is None:
        connection.send_error(msg["id"], "not_found", "Fant ikke sensoren")
        return
    settings = dict(entry.options.get(OPT_HEATER_CONTROL) or {})
    item = dict(settings.get(entity_id) or {})
    for key in ("mode", "lower", "boost", "door"):
        if key in msg:
            item[key] = msg[key]
    if "sleep" in msg:
        signals = list(dict.fromkeys(e for e in msg["sleep"] if hass.states.get(e)))
        if signals:
            item["sleep"] = signals
        else:
            item.pop("sleep", None)
    for key in ("night", "night_from", "night_to"):
        if key not in msg:
            continue
        value = msg[key]
        if key != "night" and value not in (None, ""):
            clock = parse_clock(value)
            if clock is None:
                connection.send_error(
                    msg["id"], "invalid_format", "Ugyldig klokkeslett"
                )
                return
            value = clock.strftime("%H:%M")
        if value in (None, ""):
            item.pop(key, None)
        else:
            item[key] = value
    if sensor is not ...:
        if sensor:
            item["sensor"] = sensor
        else:
            item.pop("sensor", None)
    if item.get("door") == "off":
        item.pop("door")
    if (
        item.get("mode", "switch") == "switch"
        and not item.get("sensor")
        and not item.get("door")
        and not item.get("sleep")
        and not any(k in item for k in ("night", "night_from", "night_to"))
    ):
        settings.pop(entity_id, None)  # som før: ingenting lagret
    else:
        settings[entity_id] = item
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, OPT_HEATER_CONTROL: settings}
    )
    connection.send_result(msg["id"], {})
