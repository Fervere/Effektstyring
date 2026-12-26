"""Prognoser ut fra det som er målt: trinnet, resten av dagen og regningen.

Rene funksjoner uten Home Assistant-tilstand, så de er lette å teste:
- døgntopper per dagtype fra timeloggen (31 døgn)
- trinnet ved månedsslutt: resten av måneden simuleres med døgntopper trukket
  fra døgn av samme type (arbeidsdag / fridag)
- resten av dagen: snitt per klokketime for dagtypen
- regningen: forbruket så langt pluss resten av måneden time for time, med
  prisen du har hatt samme klokkeslett og dagtype
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import math
import random
from typing import Any

from homeassistant.util import dt as dt_util

from .tariff import tier_label, tier_of

RUNS = 2000
MIN_DAYS = 7  # døgn med historikk før prognosen vises
SEED = 7


Workdays = dict[date, bool] | None


def _workday(day: date, workdays: Workdays = None) -> bool:
    """Arbeidsdag fra arbeidsdag-sensoren (helligdager), ellers mandag–fredag."""
    if workdays and day in workdays:
        return workdays[day]
    return day.weekday() < 5


def _parsed(hourly: dict[str, dict[str, float]]) -> list[tuple[datetime, dict]]:
    out = []
    for key, values in hourly.items():
        start = dt_util.parse_datetime(key)
        if start is not None:
            out.append((dt_util.as_local(start), values))
    return out


def day_peaks(hourly: dict[str, dict[str, float]], today: date) -> dict[date, float]:
    """Høyeste time per hele døgn før i dag (døgn med minst 20 timer logget)."""
    hours: dict[date, list[float]] = {}
    for local, values in _parsed(hourly):
        if local.date() < today:
            hours.setdefault(local.date(), []).append(values.get("house", 0.0))
    return {d: max(v) for d, v in hours.items() if len(v) >= 20}


def day_totals(hourly: dict[str, dict[str, float]], today: date) -> dict[date, float]:
    """kWh per hele døgn før i dag."""
    hours: dict[date, list[float]] = {}
    for local, values in _parsed(hourly):
        if local.date() < today:
            hours.setdefault(local.date(), []).append(values.get("house", 0.0))
    return {d: sum(v) for d, v in hours.items() if len(v) >= 20}


def hour_profile(
    hourly: dict[str, dict[str, float]], today: date, workdays: Workdays = None
) -> dict[bool, dict[int, tuple[float, float | None]]]:
    """Snitt kWh og pris per klokketime, for arbeidsdag (True) og fridag (False).

    Faller tilbake til alle døgn for en dagtype med for lite data.
    """
    sums: dict[bool | None, dict[int, list[tuple[float, float | None]]]] = {
        True: {},
        False: {},
        None: {},
    }
    for local, values in _parsed(hourly):
        if local.date() >= today:
            continue
        item = (values.get("house", 0.0), values.get("price"))
        for key in (_workday(local.date(), workdays), None):
            sums[key].setdefault(local.hour, []).append(item)

    def average(rows: dict[int, list]) -> dict[int, tuple[float, float | None]]:
        out = {}
        for hour, items in rows.items():
            kwh = sum(i[0] for i in items) / len(items)
            priced = [(i[0], i[1]) for i in items if i[1] is not None]
            weight = sum(k for k, _ in priced)
            price = (
                sum(k * p for k, p in priced) / weight
                if weight > 0
                else (sum(p for _, p in priced) / len(priced) if priced else None)
            )
            out[hour] = (kwh, price)
        return out

    every = average(sums[None])
    result = {}
    for key in (True, False):
        own = average(sums[key])
        result[key] = own if len(own) >= 20 else every
    return result


@dataclass
class Away:
    """Huset står tomt til «until» (None: hjemkomsten er ikke kjent)."""

    until: datetime | None
    rows: dict[int, tuple[float, float | None]]  # klokketime: kWh og pris

    def covers(self, hour: datetime) -> bool:
        """Timen er før hjemkomst."""
        return self.until is None or hour < self.until

    def covers_day(self, day: date) -> bool:
        """Hele døgnet er før hjemkomst."""
        return self.until is None or day < dt_util.as_local(self.until).date()

    @property
    def peak(self) -> float:
        """Høyeste vanlige time mens huset står tomt."""
        return max(row[0] for row in self.rows.values())


def away_rows(
    hourly: dict[str, dict[str, float]], start: datetime, now: datetime
) -> dict[int, tuple[float, float | None]] | None:
    """Snitt per klokketime siden avreise. None til det er seks hele timer."""
    hours: dict[int, list[tuple[float, float | None]]] = {}
    for local, values in _parsed(hourly):
        if start <= local and local + timedelta(hours=1) <= now:
            hours.setdefault(local.hour, []).append(
                (values.get("house", 0.0), values.get("price"))
            )
    every = [item for items in hours.values() for item in items]
    if len(every) < 6:
        return None

    def average(items: list) -> tuple[float, float | None]:
        prices = [p for _, p in items if p is not None]
        return _mean([k for k, _ in items]), _mean(prices) if prices else None

    # Klokketimer som ikke er målt ennå får snittet av dem som er
    rest = average(every)
    return {h: average(hours[h]) if h in hours else rest for h in range(24)}


@dataclass
class TierForecast:
    """Trinnet ved månedsslutt."""

    tier: int  # mest sannsynlige
    label: str
    probabilities: dict[int, float]  # trinn: andel
    average_p50: float
    average_p90: float
    expected_cost: float | None  # kr, veid etter sannsynlighet
    cost_low: float | None  # 10 %
    cost_high: float | None  # 90 %
    history_days: int

    def as_dict(self, tiers: list[float]) -> dict[str, Any]:
        """Til siden."""
        return {
            "tier": self.tier,
            "label": self.label,
            "probabilities": [
                {"tier": t, "label": tier_label(t, tiers), "share": round(p, 3)}
                for t, p in sorted(self.probabilities.items())
            ],
            "average_p50": round(self.average_p50, 2),
            "average_p90": round(self.average_p90, 2),
            "expected_cost": None
            if self.expected_cost is None
            else round(self.expected_cost),
            "cost_low": self.cost_low,
            "cost_high": self.cost_high,
            "history_days": self.history_days,
        }


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def tier_forecast(
    month_peaks: dict[str, float],
    today_peak: float,
    now: datetime,
    history: dict[date, float],
    tiers: list[float],
    prices: list[float],
    today_rest: float | None = None,
    workdays: Workdays = None,
    away: Away | None = None,
) -> TierForecast | None:
    """Simuler resten av måneden.

    month_peaks: døgntoppene så langt i måneden (uten i dag).
    today_peak: dagens høyeste time så langt; today_rest: forventet høyeste
    time resten av dagen (fra profilen). Døgn før hjemkomst får toppen huset
    har mens det står tomt.
    """
    if len(history) < MIN_DAYS or not tiers:
        return None
    local = dt_util.as_local(now)
    today = local.date()
    by_type: dict[bool, list[float]] = {True: [], False: []}
    for day, peak in history.items():
        by_type[_workday(day, workdays)].append(peak)
    every = [*by_type[True], *by_type[False]]
    for key in (True, False):
        if len(by_type[key]) < 3:
            by_type[key] = every
    last_day = monthrange(today.year, today.month)[1]
    remaining = [today + timedelta(days=n) for n in range(1, last_day - today.day + 1)]
    known = [v for d, v in month_peaks.items() if d != today.isoformat()]
    rng = random.Random(SEED)
    type_mean = _mean(by_type[_workday(today, workdays)])
    counts: dict[int, int] = {}
    averages: list[float] = []
    costs: list[float] = []
    for _ in range(RUNS):
        # I dag: det høyeste av det som har vært og resten av dagen fra
        # profilen, variert like mye som døgntoppene varierer
        if today_rest is None:
            today_final = today_peak
        else:
            factor = rng.choice(by_type[_workday(today, workdays)]) / max(
                type_mean, 0.01
            )
            today_final = max(today_peak, today_rest * factor)
        peaks = [*known, today_final]
        peaks += [
            away.peak
            if away is not None and away.covers_day(d)
            else rng.choice(by_type[_workday(d, workdays)])
            for d in remaining
        ]
        top = sorted(peaks, reverse=True)[:3]
        average = sum(top) / 3
        tier = tier_of(average, tiers)
        counts[tier] = counts.get(tier, 0) + 1
        averages.append(average)
        if tier < len(prices):
            costs.append(prices[tier])
    probabilities = {t: c / RUNS for t, c in counts.items()}
    likely = max(probabilities, key=lambda t: (probabilities[t], -t))
    expected = sum(costs) / len(costs) if len(costs) == RUNS else None
    return TierForecast(
        tier=likely,
        label=tier_label(likely, tiers),
        probabilities=probabilities,
        average_p50=_quantile(averages, 0.5),
        average_p90=_quantile(averages, 0.9),
        expected_cost=expected,
        cost_low=_quantile(costs, 0.1) if expected is not None else None,
        cost_high=_quantile(costs, 0.9) if expected is not None else None,
        history_days=len(history),
    )


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


@dataclass
class DayForecast:
    """Resten av dagen."""

    hours: dict[int, float] = field(default_factory=dict)  # klokketime: kWh
    peak: float | None = None
    peak_hour: int | None = None


def rest_of_day(
    profile: dict[bool, dict[int, tuple[float, float | None]]],
    now: datetime,
    workdays: Workdays = None,
    away: Away | None = None,
) -> DayForecast:
    """Forventet kWh for timene etter denne i dag."""
    local = dt_util.as_local(now)
    prof = profile.get(_workday(local.date(), workdays), {})
    hours = {}
    for h in range(local.hour + 1, 24):
        start = local.replace(hour=h, minute=0, second=0, microsecond=0)
        row = away.rows[h] if away is not None and away.covers(start) else prof.get(h)
        if row is not None:
            hours[h] = round(row[0], 3)
    if not hours:
        return DayForecast()
    peak_hour = max(hours, key=hours.get)
    return DayForecast(hours=hours, peak=hours[peak_hour], peak_hour=peak_hour)


@dataclass
class EnergyForecast:
    """Forbruk og strømkostnad for hele måneden."""

    kwh: float  # hele måneden
    kwh_low: float
    kwh_high: float
    cost: float | None  # strøm med avtalen, kr, hele måneden
    cost_low: float | None
    cost_high: float | None


def month_energy(
    profile: dict[bool, dict[int, tuple[float, float | None]]],
    now: datetime,
    so_far_kwh: float,
    so_far_cost: float | None,
    totals: dict[date, float],
    fallback_price: float | None,
    workdays: Workdays = None,
    away: Away | None = None,
) -> EnergyForecast | None:
    """Resten av måneden time for time fra profilen.

    Spennet (10–90 %) er døgn-til-døgn-variasjonen i forbruket, summert over
    døgnene som er igjen.
    """
    if len(totals) < MIN_DAYS or not profile.get(True):
        return None
    local = dt_util.as_local(now)
    today = local.date()
    last_day = monthrange(today.year, today.month)[1]

    def expected(at: datetime) -> tuple[float, float | None] | None:
        if away is not None and away.covers(at):
            return away.rows[at.hour]
        return profile[_workday(at.date(), workdays)].get(at.hour)

    kwh = 0.0
    cost = 0.0
    priced = True
    hour = local.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    end = datetime.combine(
        date(today.year, today.month, last_day) + timedelta(days=1),
        datetime.min.time(),
        tzinfo=local.tzinfo,
    )
    # Resten av timen nå regnes som en halv profiltime
    first = expected(local)
    if first:
        part = 1 - local.minute / 60
        kwh += first[0] * part
        price = first[1] if first[1] is not None else fallback_price
        if price is None:
            priced = False
        else:
            cost += first[0] * part * price
    while hour < end:
        row = expected(hour)
        if row:
            kwh += row[0]
            price = row[1] if row[1] is not None else fallback_price
            if price is None:
                priced = False
            else:
                cost += row[0] * price
        hour += timedelta(hours=1)
    days_left = (end.date() - today).days - 1 + (24 - local.hour) / 24
    values = list(totals.values())
    mean = _mean(values)
    spread = (
        math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
        if len(values) > 1
        else 0.0
    )
    margin = 1.28 * spread * math.sqrt(max(days_left, 0.0))
    total = so_far_kwh + kwh
    unit = cost / kwh if kwh > 0 and priced else None
    full_cost = (
        (so_far_cost or 0.0) + cost if priced and so_far_cost is not None else None
    )
    return EnergyForecast(
        kwh=round(total, 1),
        kwh_low=round(max(so_far_kwh, total - margin), 1),
        kwh_high=round(total + margin, 1),
        cost=None if full_cost is None else round(full_cost),
        cost_low=None
        if full_cost is None or unit is None
        else round(full_cost - margin * unit),
        cost_high=None
        if full_cost is None or unit is None
        else round(full_cost + margin * unit),
    )
