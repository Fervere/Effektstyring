"""Planlegging for berederen: når den skal varme.

Rene funksjoner uten Home Assistant, så de er lette å teste:
- husprofil: snittforbruk per klokketime uten berederen, fra timeloggen
- beste blokk: sammenhengende tid i et vindu der huset ellers bruker minst
- billigste timer: fra spotpriser, med straff for timer som gir høy topp
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

STEP = timedelta(minutes=15)


def profile(
    hourly: dict[str, dict[str, float]],
    now: datetime,
    exclude: str | tuple[str, ...] = "water",
    days: int = 14,
    workday: bool | None = None,
    workdays: dict[date, bool] | None = None,
) -> dict[int, float]:
    """Snitt kWh per klokketime (lokal tid) uten berederen, siste døgn.

    workday: bare arbeidsdager (True), bare fridager (False) eller alle (None).
    Faller tilbake til alle døgn når det er for lite data for typen.
    workdays: arbeidsdagene fra kalenderen (helligdager), ellers mandag–fredag.
    """
    since = now - timedelta(days=days)
    sums: dict[int, list[float]] = {}
    for key, values in hourly.items():
        start = dt_util.parse_datetime(key)
        if start is None or start < since or start >= now - timedelta(hours=1):
            continue
        local = dt_util.as_local(start)
        if workday is not None:
            day = local.date()
            if (workdays or {}).get(day, day.weekday() < 5) != workday:
                continue
        keys = (exclude,) if isinstance(exclude, str) else exclude
        house = values.get("house", 0.0) - sum(values.get(k, 0.0) for k in keys)
        sums.setdefault(local.hour, []).append(max(0.0, house))
    result = {h: sum(v) / len(v) for h, v in sums.items() if v}
    if workday is not None and len(result) < 12:
        return profile(hourly, now, exclude, days, None)
    if len(result) < 12 and days < 31:
        # Nettopp hjemme fra en lang ferie: ferietimene er holdt utenfor
        return profile(hourly, now, exclude, 31, None)
    return result


def profile_days(hourly: dict[str, dict[str, float]]) -> int:
    """Hvor mange døgn timeloggen dekker."""
    return len({key[:10] for key in hourly})


def hours_between(start: datetime, end: datetime) -> list[int]:
    """Klokketimene (lokal tid) fra start til end."""
    out = []
    hour = dt_util.as_local(start).replace(minute=0, second=0, microsecond=0)
    while hour < end:
        out.append(hour.hour)
        hour += timedelta(hours=1)
    return out


def _overlap(start: datetime, end: datetime, hour: datetime) -> float:
    """Andel av timen [hour, hour+1t) som er innenfor [start, end)."""
    a = max(start, hour)
    b = min(end, hour + timedelta(hours=1))
    return max(0.0, (b - a).total_seconds() / 3600)


def predicted_peak(
    start: datetime, end: datetime, prof: dict[int, float], rated_kw: float
) -> float:
    """Høyeste time (kWh) med berederen på fra start til end."""
    peak = 0.0
    hour = dt_util.as_local(start).replace(minute=0, second=0, microsecond=0)
    while hour < end:
        base = prof.get(hour.hour, 0.0)
        peak = max(peak, base + rated_kw * _overlap(start, end, hour))
        hour += timedelta(hours=1)
    return peak


def best_block(
    window_start: datetime,
    window_end: datetime,
    length: timedelta,
    prof: dict[int, float],
    rated_kw: float,
) -> tuple[datetime, datetime]:
    """Blokken i vinduet med lavest topp; ved likt valg den seneste.

    Senest mulig gir varmt vann når dagen starter og minst varmetap.
    """
    length = min(length, window_end - window_start)
    best: tuple[float, datetime] | None = None
    start = window_end - length
    while start >= window_start:
        peak = round(predicted_peak(start, start + length, prof, rated_kw), 2)
        if best is None or peak < best[0] - 0.05:
            best = (peak, start)
        start -= STEP
    chosen = best[1] if best else window_start
    return chosen, chosen + length


def spot_prices(attributes: dict[str, Any]) -> list[tuple[datetime, datetime, float]]:
    """Timepriser fra Nord Pool-sensoren (raw_today / raw_tomorrow)."""
    out = []
    for key in ("raw_today", "raw_tomorrow"):
        for item in attributes.get(key) or []:
            try:
                start = dt_util.parse_datetime(str(item["start"]))
                end = dt_util.parse_datetime(str(item["end"]))
                value = float(item["value"])
            except (KeyError, TypeError, ValueError):
                continue
            if start and end:
                out.append((dt_util.as_utc(start), dt_util.as_utc(end), value))
    return sorted(out)


def cheapest_hours(
    prices: list[tuple[datetime, datetime, float]],
    now: datetime,
    need: timedelta,
    prof: dict[int, float],
    rated_kw: float,
    limit_kwh: float | None,
    horizon: timedelta = timedelta(hours=24),
) -> list[tuple[datetime, datetime]]:
    """Billigste perioder fremover som dekker behovet.

    Perioder der huset pluss berederen ville gått over timesgrensen straffes,
    så de velges bare hvis det ikke finnes andre.
    """
    candidates = []
    for start, end, price in prices:
        if end <= now or start >= now + horizon:
            continue
        hours = (end - start).total_seconds() / 3600
        base = prof.get(dt_util.as_local(start).hour, 0.0) * hours
        over = limit_kwh is not None and base + rated_kw * hours > limit_kwh * hours
        candidates.append((price + (100 if over else 0), start, end))
    chosen: list[tuple[datetime, datetime]] = []
    left = need
    for _price, start, end in sorted(candidates):
        if left <= timedelta(0):
            break
        chosen.append((max(start, now), end))
        left -= end - max(start, now)
    return sorted(chosen)
