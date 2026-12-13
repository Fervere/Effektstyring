"""Natt-temperatur per ovn: eget settpunkt i et eget tidsvindu.

Ved starten av vinduet huskes det vanlige settpunktet (komfort) og ovnen får
natt-temperaturen. Ved slutten settes komforttemperaturen tilbake. Endrer
noen temperaturen underveis, gjelder det til neste bytte.
"""

from __future__ import annotations

from datetime import time
from typing import Any

PHASE_NIGHT = "night"
PHASE_DAY = "day"


def parse_clock(value: object) -> time | None:
    """«22:00» eller «22:00:00» -> time, ellers None."""
    try:
        parts = [int(x) for x in str(value).split(":")[:2]]
        return time(parts[0], parts[1] if len(parts) > 1 else 0)
    except (ValueError, IndexError):
        return None


def in_window(now: time, start: time, end: time) -> bool:
    """Innenfor vinduet, også over midnatt. Lik start og slutt: aldri."""
    if start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


def night_plan(item: dict[str, Any]) -> tuple[float, time, time] | None:
    """Natt-temperatur og vindu for en ovn, None hvis ikke satt opp (helt)."""
    temp = item.get("night")
    start = parse_clock(item.get("night_from"))
    end = parse_clock(item.get("night_to"))
    if temp is None or start is None or end is None or start == end:
        return None
    try:
        return float(temp), start, end
    except (TypeError, ValueError):
        return None


def wanted_phase(item: dict[str, Any], now: time) -> str | None:
    """Natt eller dag for ovnen nå. None: ingen natt-temperatur."""
    plan = night_plan(item)
    if plan is None:
        return None
    _, start, end = plan
    return PHASE_NIGHT if in_window(now, start, end) else PHASE_DAY
