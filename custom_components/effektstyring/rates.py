"""Satser som bytter på en dato: nye priser fra nettselskapet og staten.

De nye satsene ligger i egne felt med en dato. Fra den datoen gjelder de med en
gang. Like etter midnatt flyttes de over i de vanlige feltene, så det bare er ett
sted å endre dem senere. De gamle huskes, så måneden som er over, regnes med dem.

Satsene fra staten gjelder fra sin egen dato, også når nettleien endres en annen dag.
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
HISTORY = 3  # så mange bytter huskes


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


def _history(options: Mapping[str, Any]) -> list[tuple[date, dict[str, Any]]]:
    """Byttene som er gjort, eldste først: datoen og satsene som gjaldt før den."""
    out = []
    block = options.get(OPT_RATES_BEFORE)
    while block:
        if (start := _date(block.get("from"))) is not None:
            out.append((start, block.get("values") or {}))
        block = block.get("before")
    return sorted(out, key=lambda change: change[0])


def _known(options: Mapping[str, Any]) -> dict[str, Any]:
    """De innebygde satsene som passer for oppsettet, til de er tatt i bruk."""
    if any(start >= KNOWN_FROM for start, _values in _history(options)):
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


def _filled(value: Any) -> bool:
    return value not in ("", None)


def _changes(options: Mapping[str, Any]) -> list[tuple[date, dict[str, Any]]]:
    """Byttene som venter, i rekkefølge. Tomme felt endres ikke.

    Datofeltet gjelder nettleien og det du selv har fylt inn. De kjente satsene
    fra staten gjelder fra KNOWN_FROM, uansett hva som står i datofeltet.
    """
    fields = shown(options)
    start = _date(fields[OPT_NEW_FROM])
    own: dict[str, Any] = {}
    state: dict[str, Any] = {}
    known = _known(options)
    for key, new in NEW.items():
        fixed = key in KNOWN_STATE and key in known
        if _filled(fields[new]) and (new in options or not fixed):
            own[key] = fields[new]
        if not fixed or (new in options and not _filled(options[new])):
            continue  # ukjent, eller tømt av deg: ingen endring
        if key not in own or start is None or start > KNOWN_FROM:
            state[key] = known[key]
    if start == KNOWN_FROM:
        return [(start, {**state, **own})] if state or own else []
    changes = []
    if state:
        changes.append((KNOWN_FROM, state))
    if own and start is not None:
        changes.append((start, own))
    return sorted(changes, key=lambda change: change[0])


def rate(options: Mapping[str, Any], key: str, day: date) -> Any:
    """Innstillingen slik den gjelder på en dato."""
    value = _ordinary(options, key)
    if key not in NEW:
        return value
    for changed, before in _history(options):
        if day < changed and key in before:
            return before[key]
    for start, values in _changes(options):
        if day >= start and key in values:
            value = values[key]
    return value


def _remembered(block: Mapping[str, Any] | None, count: int) -> dict[str, Any] | None:
    """De siste byttene, uten de eldste."""
    if not block or count < 1:
        return None
    kept = {k: v for k, v in block.items() if k != "before"}
    if older := _remembered(block.get("before"), count - 1):
        kept["before"] = older
    return kept


def take_over(options: Mapping[str, Any], today: date) -> dict[str, Any] | None:
    """Innstillingene med de nye satsene i de vanlige feltene, når datoen er nådd."""
    due = [change for change in _changes(options) if today >= change[0]]
    if not due:
        return None
    fields = shown(options)
    result = {k: v for k, v in options.items() if k not in NEW_KEYS}
    for start, values in due:
        block = {
            "from": start.isoformat(),
            "values": {key: _ordinary(result, key) for key in values},
        }
        if older := _remembered(result.get(OPT_RATES_BEFORE), HISTORY - 1):
            block["before"] = older
        result.update(values)
        result[OPT_RATES_BEFORE] = block
    start = _date(fields[OPT_NEW_FROM])
    if start is None or start > today:
        # Bare statens satser er tatt i bruk: det som gjelder fra en senere dato
        # (eller venter på en dato), blir stående, også nettleien som var fylt inn
        waiting = {
            new: fields[new]
            for key, new in NEW.items()
            if _filled(fields[new]) and (new in options or key not in KNOWN_STATE)
        }
        if waiting:
            result.update(waiting)
            result[OPT_NEW_FROM] = fields[OPT_NEW_FROM]
    return result


def local_day(now: Any = None) -> date:
    """Datoen hjemme."""
    return dt_util.as_local(now or dt_util.utcnow()).date()
