"""Oppsettet (ovner, sensorer og enheter) på innstillingssiden.

Samme felt og regler som «Konfigurer på nytt». Siden sender alle endringene
samlet, og en endring i oppsettet laster integrasjonen på nytt.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    config_validation as cv,
)
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers import (
    label_registry as lr,
)
from homeassistant.helpers import (
    selector,
)
import voluptuous as vol

from .config_flow import (
    CHARGER_SCHEMA,
    EXTRAS_SCHEMA,
    LOAD_SCHEMA,
    OPENING,
    SENSOR_SCHEMA,
    SMOKE_SCHEMA,
    VENT_DETAILS,
    VENT_SCHEMA,
    validate_load,
    vent_details_schema,
    vent_suggestions,
)
from .const import (
    CONF_COMFORT,
    CONF_FUSE,
    CONF_HEATER_POWER,
    CONF_HEATERS,
    CONF_OPENINGS,
    CONF_SETBACK_ENTITIES,
    CONF_VAC_CALENDAR,
    CONF_VAC_EXTRA,
    CONF_VAC_KEYWORD,
    CONF_VAC_PERSONS,
    CONF_VAC_PROXIMITY,
    CONF_VENT_FAN,
    CONF_WATER_HEATER,
    CONF_WATER_POWER,
    CONF_WATER_TEMP,
    DOMAIN,
)

HEATERS = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="climate", multiple=True)
)
POWER = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="sensor", device_class="power")
)
ERRORS = {
    "charger_needs_meter": "Billading krever strøm- eller effektmåling for huset",
    "charger_incomplete": "Velg også laderstatus og laderens effekt",
}
WATER = (CONF_WATER_HEATER, CONF_WATER_POWER, CONF_WATER_TEMP)
# Endres noe av dette, må laderen fortsatt ha det den trenger
CHECKED = {
    str(key)
    for schema in (SENSOR_SCHEMA, LOAD_SCHEMA, CHARGER_SCHEMA)
    for key in schema.schema
}
PUMP = (CONF_COMFORT, CONF_SETBACK_ENTITIES)


def _entities(domain: str) -> selector.EntitySelector:
    return selector.EntitySelector(
        selector.EntitySelectorConfig(domain=domain, multiple=True)
    )


# Tegnes på Ferie-fanen, men lagres sammen med resten av oppsettet
VACATION = {
    CONF_VAC_EXTRA: _entities("climate"),
    CONF_VAC_CALENDAR: selector.EntitySelector(
        selector.EntitySelectorConfig(domain="calendar")
    ),
    CONF_VAC_KEYWORD: vol.All(str, vol.Strip),
    CONF_VAC_PERSONS: _entities("person"),
    CONF_VAC_PROXIMITY: _entities("sensor"),
}


def _fan_options(hass: HomeAssistant, fan: str | None) -> list[str]:
    state = hass.states.get(fan) if fan else None
    return list(state.attributes.get("options") or []) if state else []


def _groups(
    hass: HomeAssistant, data: dict[str, Any]
) -> list[tuple[str, str, dict[str, Any]]]:
    """Tema på siden, steget tekstene står under, og feltene."""
    extras = {str(k): f for k, f in EXTRAS_SCHEMA.schema.items()}

    def fields(schema: vol.Schema) -> dict[str, Any]:
        return {str(k): f for k, f in schema.schema.items()}

    groups = [
        ("strom", "re_sensors", fields(SENSOR_SCHEMA)),
        ("grenser", "re_load", fields(LOAD_SCHEMA)),
        ("ovner", "re_heaters", {CONF_HEATERS: HEATERS}),
        (
            "ovner",
            "re_extras",
            {k: f for k, f in extras.items() if k not in (*WATER, *PUMP)},
        ),
        ("bereder", "re_extras", {k: extras[k] for k in WATER}),
        ("varmepumpe", "re_extras", {k: extras[k] for k in PUMP}),
        ("bil", "re_charger", fields(CHARGER_SCHEMA)),
        ("ventilasjon", "re_ventilation", fields(VENT_SCHEMA)),
        ("varsler", "re_safety", fields(SMOKE_SCHEMA)),
    ]
    if fan := data.get(CONF_VENT_FAN):
        details = fields(vent_details_schema(_fan_options(hass, fan)))
        groups.append(("ventilasjon", "re_ventilation_details", details))
    return groups


def _describe(hass: HomeAssistant, field: Any) -> dict[str, Any]:
    """Slik siden tegner feltet."""
    c = field.config
    many = bool(c.get("multiple"))
    if isinstance(field, selector.EntitySelector):
        return {
            "type": "entity",
            "many": many,
            "domain": cv.ensure_list(c.get("domain")),
            "device_class": cv.ensure_list(c.get("device_class")),
        }
    if isinstance(field, selector.NumberSelector):
        return {
            "type": "number",
            "min": c.get("min"),
            "max": c.get("max"),
            "increment": c.get("step"),
            "unit": c.get("unit_of_measurement", ""),
        }
    if isinstance(field, selector.LabelSelector):
        options = [
            (label.label_id, label.name) for label in lr.async_get(hass).labels.values()
        ]
    elif isinstance(field, selector.DeviceSelector):
        options = _devices(hass, c)
    else:
        options = [
            (o, o) if isinstance(o, str) else (o["value"], o["label"])
            for o in c["options"]
        ]
    return {
        "type": "select",
        "many": many,
        "translation_key": c.get("translation_key"),
        "options": sorted(options, key=lambda o: o[1].lower())
        if not isinstance(field, selector.SelectSelector)
        else options,
    }


def _devices(hass: HomeAssistant, config: dict[str, Any]) -> list[tuple[str, str]]:
    """Enhetene feltet kan velge: fra en integrasjon, eller med effektsensor."""
    registry = dr.async_get(hass)
    if integration := config.get("integration"):
        seen: dict[str, dr.DeviceEntry] = {}
        for entry in hass.config_entries.async_entries(integration):
            for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
                seen[device.id] = device
        found = list(seen.values())
    else:
        ids = {
            e.device_id
            for e in er.async_get(hass).entities.values()
            if e.device_id
            and e.domain == "sensor"
            and "power" in (e.device_class, e.original_device_class)
        }
        found = [
            d
            for device_id in ids
            if (d := registry.async_get(device_id)) is not None
        ]
    return [
        (d.id, d.name_by_user or d.name or d.id)
        for d in found
        if not any(domain == DOMAIN for domain, *_ in d.identifiers)
    ]


def describe(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    """Feltene med verdier, for innstillingssiden."""
    data = entry.data
    fields = [
        {
            "key": key,
            "topic": topic,
            "step": step,
            "value": data.get(key),
            **_describe(hass, field),
        }
        for topic, step, group in _groups(hass, data)
        for key, field in group.items()
    ]
    return {
        "fields": fields,
        "heater_power": dict(data.get(CONF_HEATER_POWER) or {}),
        "openings": dict(data.get(CONF_OPENINGS) or {}),
        "opening_classes": OPENING.config["device_class"],
    }


def _per_heater(
    value: Any, field: Any, allowed: list[str]
) -> dict[str, str | list[str]]:
    """{ovn: valg} der tomme valg og ovner som er borte, tas ut."""
    if not isinstance(value, dict):
        raise vol.Invalid("Ugyldig verdi")
    return {k: field(v) for k, v in value.items() if v and k in allowed}


def apply(hass: HomeAssistant, entry: Any, changes: dict[str, Any]) -> dict[str, Any]:
    """Oppsettet med endringene, kontrollert som i «Konfigurer på nytt»."""
    data = {**entry.data}
    changes = dict(changes)
    fan = changes.get(CONF_VENT_FAN, data.get(CONF_VENT_FAN))
    known = {
        key: field
        for _topic, _step, group in _groups(hass, {CONF_VENT_FAN: fan})
        for key, field in group.items()
    } | VACATION
    maps = {CONF_HEATER_POWER: POWER, CONF_OPENINGS: OPENING}
    for key, value in changes.items():
        if key in maps:
            continue
        if key not in known:
            if key in VENT_DETAILS:
                continue  # ventilasjonen er tatt ut
            raise vol.Invalid(f"Ukjent felt: {key}")
        if value in (None, "", []):
            if key == CONF_FUSE:
                raise vol.Invalid("Hovedsikringen må ha en verdi")
            data.pop(key, None)
        else:
            data[key] = known[key](value)

    heaters = data.get(CONF_HEATERS)
    if not heaters:
        raise vol.Invalid("Velg minst én ovn")
    others = {
        heater
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
        for heater in other.data.get(CONF_HEATERS) or []
    }
    if others & set(heaters):
        raise vol.Invalid("En av ovnene brukes allerede av en annen oppføring")
    if set(changes.get(CONF_VAC_EXTRA) or []) & set(heaters):
        raise vol.Invalid("Ovnene i listen er allerede med i ferien")
    if extra := data.get(CONF_VAC_EXTRA):
        # Lagt til som ovn: da styres den der, også i ferien
        data[CONF_VAC_EXTRA] = [e for e in extra if e not in heaters]
    for key, field in maps.items():
        allowed = [*heaters]
        if key == CONF_HEATER_POWER:
            allowed += data.get(CONF_VAC_EXTRA) or []
        value = _per_heater(changes.get(key, data.get(key) or {}), field, allowed)
        if value:
            data[key] = value
        else:
            data.pop(key, None)

    if changes.keys() & CHECKED and (errors := validate_load(data)):
        raise vol.Invalid(ERRORS[errors["base"]])
    if not fan:
        for key in VENT_DETAILS:
            data.pop(key, None)
    elif fan != entry.data.get(CONF_VENT_FAN):
        # Ny vifte: sensorer og trinn foreslås fra samme enhet
        for key in VENT_DETAILS:
            if key not in changes:
                data.pop(key, None)
        data = {**vent_suggestions(hass, fan, _fan_options(hass, fan)), **data}
    return data
