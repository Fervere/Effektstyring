"""Kapasitetsledd: trinn, kostnad og hvor mye timen tåler før neste trinn.

Kapasitetsleddet er snittet av månedens tre høyeste timer, fra tre ulike døgn.
Timen får aldri bruke mer enn trinngrensen (huset har topper som ikke styres),
og mindre hvis månedens topper gjør at snittet ellers ville gått over.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

from homeassistant.util import dt as dt_util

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


def prices_fit(prices: str, tiers: str) -> bool:
    """Gyldige trinnpriser: bare tall, og én mer enn trinngrensene. Tomt er lov."""
    parts = [p for p in str(prices or "").replace(";", ",").split(",") if p.strip()]
    values = parse_numbers(str(prices or ""))
    return not parts or (
        len(values) == len(parts) == len(parse_numbers(tiers)) + 1
        and all(math.isfinite(v) and v >= 0 for v in values)
    )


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
    target_tier: int = 0  # trinnet timen holdes innenfor
    target_label: str = ""
    from_last_month: bool = False  # målet er forrige måneds trinn (de første døgnene)
    ready: bool = True  # nok å styre og varsle etter
    # Hvor måneden ligger an: under tre døgn snittet av døgnene så langt
    # (uten nuller for døgn som ikke har vært), ellers det samme som over
    likely_average: float = 0.0
    likely_tier: int = 0
    likely_label: str = ""


def _top3_average(peaks: list[float]) -> float:
    """Snitt av tre høyeste. Manglende døgn tidlig i måneden teller som 0."""
    top = sorted(peaks, reverse=True)[:3]
    return sum(top) / 3


def tier_of(value: float, tiers: list[float]) -> int:
    """Trinnindeks for et snitt. Grensen selv hører til trinnet over («fra og med»)."""
    for index, limit in enumerate(tiers):
        if value < limit:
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
    max_tier: int | None = None,
    last_month_tier: int | None = None,
    auto_cap: int | None = None,
) -> TariffStatus:
    """Beregn trinn og hvor mye inneværende time tåler.

    max_tier: høyeste trinn brukeren vil være i (None = bli i dagens trinn).
    Er måneden allerede over det, holdes dagens trinn.
    last_month_tier: i automatisk modus er målet forrige måneds trinn til
    måneden har tre døgn. Før det er snittet kunstig lavt (manglende døgn
    teller som 0), og dagens trinn ville vært 0 hver månedsstart.
    auto_cap: høyeste trinn Automatisk sikter mot (aldri under dagens trinn).
    """
    others = [v for d, v in daily_peaks.items() if d != today]
    current = max(today_peak, daily_peaks.get(today, 0.0))
    average = _top3_average([*others, current] if current > 0 else others)
    tier = tier_of(average, tiers)
    cost = prices[tier] if tier < len(prices) else None
    next_cost = prices[tier + 1] if tier + 1 < len(prices) else None

    days = len(others) + (1 if current > 0 else 0)
    early = last_month_tier
    if early is not None and auto_cap is not None:
        early = min(early, auto_cap)
    from_last = max_tier is None and early is not None and days < 3 and early > tier
    if max_tier is not None:
        target = max(tier, min(max_tier, len(tiers)))
    elif from_last:
        target = min(early, len(tiers))
    else:
        target = tier
    to_next = round(tiers[tier] - average, 3) if tier < len(tiers) else None
    if target >= len(tiers):
        # Høyeste trinn: ingenting å tape på denne timen
        allows = SEARCH_MAX
    else:
        limit = tiers[target]

        def fits(hour: float) -> bool:
            return _top3_average([*others, max(current, hour)]) < limit

        low, high = 0.0, limit
        if not fits(high):
            for _ in range(40):
                mid = (low + high) / 2
                low, high = (mid, high) if fits(mid) else (low, mid)
            # Nedover: avrundet opp ville timen havnet på grensen, altså i neste trinn
            allows = math.floor(low * 100) / 100
        else:
            allows = high  # aldri over grensen for én time

    known = [*others, current] if current > 0 else others
    likely_avg = sum(known) / len(known) if 0 < len(known) < 3 else average
    likely = max(tier, tier_of(likely_avg, tiers))

    label = tier_label(tier, tiers)
    target_label = tier_label(target, tiers)
    if target >= len(tiers):
        reason = f"Trinn {label}. Ingen grense per time fra kapasitetsleddet."
    else:
        reason = f"Trinn {label}, snitt {average:.2f} kWh (topp 3 av {days} døgn). "
        if from_last:
            reason += f"Holder deg innenfor forrige måneds trinn ({target_label}) til måneden har tre døgn. "
        elif target > tier:
            reason += f"Du har valgt å holde deg innenfor {target_label}. "
        reason += f"Denne timen tåler {allows:.2f} kWh"
        if allows < tiers[target] - 0.005:
            reason += f", fordi månedens topper ellers løfter snittet over {tiers[target]:g} kWh"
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
            if not (days >= 3 or from_last or max_tier is not None)
            else ""
        ),
        days=days,
        target_tier=target,
        target_label=target_label,
        from_last_month=from_last,
        ready=days >= 3 or from_last or max_tier is not None,
        likely_average=round(likely_avg, 3),
        likely_tier=likely,
        likely_label=tier_label(likely, tiers),
    )


def peaks_with_hours_from_statistics(
    rows: list[dict], month: str
) -> dict[str, tuple[float, int]]:
    """Høyeste time (kWh, lokal klokketime) per døgn fra timesstatistikk for effekt.

    Snittet av effekten i en time er det samme som kWh den timen (W / 1000).
    """
    peaks: dict[str, tuple[float, int]] = {}
    for row in rows:
        mean = row.get("mean")
        start = row.get("start")
        if mean is None or start is None:
            continue
        when = (
            dt_util.utc_from_timestamp(start)
            if isinstance(start, (int, float))
            else start
        )
        local = dt_util.as_local(when)
        day = local.date().isoformat()
        if not day.startswith(month):
            continue
        kwh = round(max(float(mean), 0.0) / 1000, 3)
        prev = peaks.get(day)
        if prev is None or kwh > prev[0]:
            peaks[day] = (kwh, local.hour)
    return peaks


def peaks_from_statistics(rows: list[dict], month: str) -> dict[str, float]:
    """Høyeste time per døgn fra timesstatistikk for effekt (snitt i W)."""
    return {
        day: kwh
        for day, (kwh, _hour) in peaks_with_hours_from_statistics(rows, month).items()
    }
