"""Satser som bytter på en dato: nye priser fra nettselskapet og staten.

De nye satsene ligger i egne felt med en dato. Fra den datoen gjelder de med en
gang. Like etter midnatt flyttes de over i de vanlige feltene, så det bare er ett
sted å endre dem senere. De gamle huskes, så måneden som er over, regnes med dem.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    DEFAULTS,
    OPT_CONSUMPTION_TAX,
    OPT_GRID_DAY,
    OPT_GRID_NAME,
    OPT_GRID_NIGHT,
    OPT_GRID_VAT,
    OPT_NEW_FROM,
    OPT_NORGES_EX,
    OPT_NORGESPRIS,
    OPT_RATES_BEFORE,
    OPT_SUPPORT_THRESHOLD,
    OPT_TIER_PRICES,
    OPT_TIERS,
    OPT_VAT,
)
from .tariff import parse_numbers

# Vanlig innstilling -> feltet med den nye satsen
NEW = {
    OPT_TIER_PRICES: "new_tier_prices",
    OPT_GRID_DAY: "new_grid_day",
    OPT_GRID_NIGHT: "new_grid_night",
    OPT_NORGES_EX: "new_norgespris_ex",
    OPT_CONSUMPTION_TAX: "new_consumption_tax",
    OPT_SUPPORT_THRESHOLD: "new_support_threshold",
}
NEW_KEYS = (OPT_NEW_FROM, *NEW.values())

# Kjente satser for neste år, brukt til noe annet er fylt inn.
# Staten: uten mva. L-nett: med mva, og bare når nettselskapet er L-nett.
KNOWN_FROM = date(2027, 1, 1)
KNOWN_STATE = {
    OPT_NORGES_EX: 45.0,
    OPT_CONSUMPTION_TAX: 7.32,
    OPT_SUPPORT_THRESHOLD: 79.0,
}
KNOWN_LNETT = {
    OPT_TIER_PRICES: "165,275,440,715,990,1265",
    OPT_GRID_DAY: 34.5,
    OPT_GRID_NIGHT: 19.5,
}
LNETT_TIERS = [2, 5, 10, 15, 20]


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _ordinary(options: Mapping[str, Any], key: str) -> Any:
    """Den vanlige innstillingen."""
    if key == OPT_NORGES_EX and key not in options and OPT_NORGESPRIS in options:
        # Eldre innstilling var i kr og med mva
        vat = 1 + float(options.get(OPT_VAT, DEFAULTS[OPT_VAT])) / 100
        return float(options[OPT_NORGESPRIS]) / vat * 100
    return options.get(key, DEFAULTS[key])


def _known(options: Mapping[str, Any]) -> dict[str, Any]:
    """De innebygde satsene som passer for oppsettet, til de er tatt i bruk."""
    done = _date((options.get(OPT_RATES_BEFORE) or {}).get("from"))
    if done is not None and done >= KNOWN_FROM:
        return {}
    known = dict(KNOWN_STATE)
    name = str(options.get(OPT_GRID_NAME, DEFAULTS[OPT_GRID_NAME]) or "")
    if "".join(c for c in name.lower() if c.isalpha()) != "lnett":
        return known
    scale = 1.0
    if not options.get(OPT_GRID_VAT, DEFAULTS[OPT_GRID_VAT]):
        scale = 1 + float(options.get(OPT_VAT, DEFAULTS[OPT_VAT])) / 100
    for key in (OPT_GRID_DAY, OPT_GRID_NIGHT):
        known[key] = round(KNOWN_LNETT[key] / scale, 2)
    if parse_numbers(options.get(OPT_TIERS, DEFAULTS[OPT_TIERS])) == LNETT_TIERS:
        known[OPT_TIER_PRICES] = ",".join(
            f"{p / scale:g}" for p in parse_numbers(KNOWN_LNETT[OPT_TIER_PRICES])
        )
    return known


def shown(options: Mapping[str, Any]) -> dict[str, Any]:
    """Feltene for nye satser slik de vises: det du har fylt inn, ellers de kjente."""
    known = _known(options)
    out: dict[str, Any] = {
        OPT_NEW_FROM: options.get(
            OPT_NEW_FROM, KNOWN_FROM.isoformat() if known else ""
        )
    }
    for key, new in NEW.items():
        out[new] = options.get(new, known.get(key, ""))
    return out


def upcoming(options: Mapping[str, Any]) -> tuple[date | None, dict[str, Any]]:
    """Datoen de nye satsene gjelder fra, og satsene. Tomme felt endres ikke."""
    fields = shown(options)
    values = {
        key: fields[new] for key, new in NEW.items() if fields[new] not in ("", None)
    }
    return (_date(fields[OPT_NEW_FROM]) if values else None), values


def rate(options: Mapping[str, Any], key: str, day: date) -> Any:
    """Innstillingen slik den gjelder på en dato."""
    if key in NEW:
        before = options.get(OPT_RATES_BEFORE) or {}
        changed = _date(before.get("from"))
        if changed is not None and day < changed:
            return (before.get("values") or {}).get(key, _ordinary(options, key))
        start, values = upcoming(options)
        if start is not None and day >= start and key in values:
            return values[key]
    return _ordinary(options, key)


def take_over(options: Mapping[str, Any], today: date) -> dict[str, Any] | None:
    """Innstillingene med de nye satsene i de vanlige feltene, når datoen er nådd."""
    start, values = upcoming(options)
    if start is None or today < start:
        return None
    result = {k: v for k, v in options.items() if k not in NEW_KEYS}
    result.update(values)
    result[OPT_RATES_BEFORE] = {
        "from": start.isoformat(),
        "values": {key: _ordinary(options, key) for key in values},
    }
    return result


def local_day(now: Any = None) -> date:
    """Datoen hjemme."""
    return dt_util.as_local(now or dt_util.utcnow()).date()
