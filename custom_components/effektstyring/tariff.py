"""Kapasitetsledd: trinn, kostnad og hvor mye timen tåler før neste trinn.

Kapasitetsleddet er snittet av månedens tre høyeste timer, fra tre ulike døgn.
En ny topp koster bare noe hvis den løfter snittet over trinngrensen. Derfor
kan timen ofte bruke mer enn grensen, og noen ganger mindre.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from homeassistant.util import dt as dt_util

DEFAULT_TIERS = "2,5,10,15,20"
DEFAULT_PRICES = "170,290,465,715,965,1215"
SEARCH_MAX = 100.0  # kWh, øvre grense for søket


def parse_numbers(text: str) -> list[float]:
    """«2, 5,10» -> [2.0, 5.0, 10.0]. Ugyldige verdier hoppes over."""
    values = []
    for part in str(text).replace(";", ",").split(","):
        try:
            values.append(float(part.strip().replace(" ", "")))
        except ValueError:
            continue
    return values


@dataclass
class TariffStatus:
    """Resultatet av en beregning."""

    average: float  # snitt av topp tre så langt (kWh)
    tier: int  # 0 = laveste trinn
    label: str  # «5–10 kWh»
    cost: float | None  # kr per måned for trinnet
    hour_allows: float  # kWh denne timen kan bruke uten nytt trinn
    to_next: float | None  # kWh til neste trinn (snitt)
    next_cost: float | None
    reason: str
    days: int  # døgn med data i måneden


def _top3_average(peaks: list[float]) -> float:
    """Snitt av tre høyeste. Manglende døgn tidlig i måneden teller som 0."""
    top = sorted(peaks, reverse=True)[:3]
    return sum(top) / 3


def tier_of(value: float, tiers: list[float]) -> int:
    """Trinnindeks for et snitt."""
    for index, limit in enumerate(tiers):
        if value <= limit:
            return index
    return len(tiers)


def tier_label(index: int, tiers: list[float]) -> str:
    """Tekst for trinnet."""
    if not tiers:
        return "–"
    if index == 0:
        return f"0–{tiers[0]:g} kWh"
    if index >= len(tiers):
        return f"over {tiers[-1]:g} kWh"
    return f"{tiers[index - 1]:g}–{tiers[index]:g} kWh"


def evaluate(
    daily_peaks: dict[str, float],
    today_peak: float,
    today: str,
    tiers: list[float],
    prices: list[float],
) -> TariffStatus:
    """Beregn trinn og hvor mye inneværende time tåler."""
    others = [v for d, v in daily_peaks.items() if d != today]
    current = max(today_peak, daily_peaks.get(today, 0.0))
    average = _top3_average([*others, current] if current > 0 else others)
    tier = tier_of(average, tiers)
    cost = prices[tier] if tier < len(prices) else None
    next_cost = prices[tier + 1] if tier + 1 < len(prices) else None

    if tier >= len(tiers):
        # Høyeste trinn: ingenting å tape på denne timen
        allows = SEARCH_MAX
        to_next = None
    else:
        limit = tiers[tier]
        to_next = round(limit - average, 3)

        def fits(hour: float) -> bool:
            return _top3_average([*others, max(current, hour)]) <= limit

        low, high = 0.0, SEARCH_MAX
        if not fits(high):
            for _ in range(40):
                mid = (low + high) / 2
                low, high = (mid, high) if fits(mid) else (low, mid)
            allows = low
        else:
            allows = high
    allows = round(allows, 2)
    days = len(others) + (1 if current > 0 else 0)

    label = tier_label(tier, tiers)
    if tier >= len(tiers):
        reason = f"Høyeste trinn ({label}). Timen kan bruke det sikringen tåler."
    else:
        free = sorted(others, reverse=True)[:3]
        reason = (
            f"Trinn {label}, snitt {average:.2f} kWh. "
            f"Denne timen tåler {allows:.2f} kWh før trinn "
            f"{tier_label(tier + 1, tiers)}"
        )
        if len(free) >= 3 and allows >= free[-1]:
            reason += (
                f" (månedens tredje høyeste døgn er {free[-1]:.2f} kWh, "
                "så alt under det er gratis)"
            )
        reason += "."
    return TariffStatus(
        average=round(average, 3),
        tier=tier,
        label=label,
        cost=cost,
        hour_allows=allows,
        to_next=to_next,
        next_cost=next_cost,
        reason=reason
        + (
            " Under tre døgn med data i måneden: automatisk timesgrense venter."
            if days < 3
            else ""
        ),
        days=days,
    )


def month_key(now: datetime) -> str:
    """«2026-12» i lokal tid."""
    return dt_util.as_local(now).strftime("%Y-%m")
