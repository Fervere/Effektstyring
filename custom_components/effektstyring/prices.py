"""Hele strømprisen per kWh, som på regningen.

Alle beløp per kWh er uten mva (slik nettselskap og strømselskap oppgir dem),
og mva legges på til slutt. Månedsbeløp (fastledd, abonnement) er med mva.

    pris = (energi + påslag + energiledd + forbruksavgift + Enova - strømstøtte) × (1 + mva)

- Energi: Norgespris (fast), spotpris (fra sensoren) eller fastpris.
- Energiledd: dag på hverdager 06–22, ellers natt/helg (fridager fra arbeidsdag-sensoren).
- Strømstøtte (bare spot): en andel av spotprisen over terskelen, per time,
  opp til et tak per måned.
- Norgespris over taket per måned: spotpris uten strømstøtte.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

AGREEMENTS = ["norgespris", "spot", "fixed"]


@dataclass
class PriceSettings:
    """Satsene (kr/kWh uten mva, mva i prosent)."""

    agreement: str = "norgespris"
    norgespris: float = 0.40
    fixed: float = 0.0
    markup: float = 0.0
    grid_day: float = 0.0
    grid_night: float = 0.0
    consumption_tax: float = 0.0713
    enova: float = 0.01
    vat: float = 25.0
    support_threshold: float = 0.77
    support_share: float = 90.0
    support_cap: float = 5000.0
    norges_cap: float = 5000.0


@dataclass
class Price:
    """Én pris (kr/kWh med mva) med oppdeling per post (med mva)."""

    total: float
    parts: dict[str, float]


def _vat(settings: PriceSettings) -> float:
    return 1 + settings.vat / 100


def price(
    settings: PriceSettings,
    energy_ex: float,
    night: bool,
    support_ex: float = 0.0,
) -> Price:
    """Totalpris for en energipris (uten mva)."""
    v = _vat(settings)
    grid = settings.grid_night if night else settings.grid_day
    parts_ex = {
        "energy": energy_ex,
        "markup": settings.markup,
        "grid": grid,
        "consumption_tax": settings.consumption_tax,
        "enova": settings.enova,
        "support": -support_ex,
    }
    total_ex = sum(parts_ex.values())
    # Postene med mva (slik selskapene viser dem); «of_which_vat» er mva-andelen
    parts = {k: round(val * v, 4) for k, val in parts_ex.items()}
    parts["of_which_vat"] = round(total_ex * (v - 1), 4)
    return Price(round(total_ex * v, 4), parts)


def support(settings: PriceSettings, spot_ex: float, month_kwh: float) -> float:
    """Strømstøtte per kWh (uten mva) for en spotpris."""
    if settings.support_cap > 0 and month_kwh >= settings.support_cap:
        return 0.0
    if spot_ex <= settings.support_threshold:
        return 0.0
    return (spot_ex - settings.support_threshold) * settings.support_share / 100


@dataclass
class PricesNow:
    """Prisene nå: med avtalen din, med Norgespris og med spotpris."""

    agreement: Price | None
    norgespris: Price
    spot: Price | None
    over_cap: Price | None  # Norgespris over taket: spot uten støtte
    night: bool


def prices_now(
    settings: PriceSettings,
    spot_ex: float | None,
    night: bool,
    month_kwh: float,
) -> PricesNow:
    """Alle prisene for timen nå."""
    norges = price(settings, settings.norgespris, night)
    spot = over = None
    if spot_ex is not None:
        spot = price(settings, spot_ex, night, support(settings, spot_ex, month_kwh))
        over = price(settings, spot_ex, night)
    if settings.agreement == "spot":
        agreement = spot
    elif settings.agreement == "fixed":
        agreement = price(settings, settings.fixed, night)
    else:
        agreement = norges
    return PricesNow(agreement, norges, spot, over, night)


def as_info(p: Price | None) -> dict[str, Any] | None:
    """Til siden og sensorattributter."""
    if p is None:
        return None
    return {"total": p.total, "parts": p.parts}
