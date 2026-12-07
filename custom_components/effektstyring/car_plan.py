"""Klar til avreise: velg de billigste kvarterene som rekker å lade bilen.

Prisene er hele prisen per kWh (energi, nettleie, avgifter). Med Norgespris er
energiprisen lik hele døgnet, så det er nettleien som skiller: alle
nattkvarterene koster det samme, og planen sprer ladingen jevnt over natten.
Med spotpris velges de billigste kvarterene, men kvarter som er nesten like
billige (innenfor PRICE_TOLERANCE) tas med. Da lades det med lavere strøm over
lengre tid i stedet for med full strøm i noen få timer. Det gir lavere
timetopper (kapasitetsleddet) for noen få øre ekstra.
"""

from __future__ import annotations

from datetime import datetime

PRICE_TOLERANCE = 0.05  # kr/kWh: så like priser regnes som like (innstilling)


Slot = tuple[datetime, datetime, float, float]  # start, slutt, kr/kWh, kW bilen får


def choose_slots(
    slots: list[Slot],
    need_kwh: float,
    tolerance: float = PRICE_TOLERANCE,
) -> list[Slot]:
    """Kvarterene planen lader i (sortert på tid).

    need_kwh: det som må inn (med margin). kW per kvarter: det bilen kan få
    der (maks for bilen, minus det timesgrensen og huset tar). Rekker ikke
    alle kvarterene, brukes alle.
    """
    if need_kwh <= 0 or not slots:
        return []
    chosen: list[Slot] = []
    energy = 0.0
    marginal: float | None = None
    # Billigst først; ved lik pris det tidligste
    for slot in sorted(slots, key=lambda s: (s[2], s[0])):
        if marginal is not None and slot[2] > marginal + tolerance:
            break
        chosen.append(slot)
        energy += (slot[1] - slot[0]).total_seconds() / 3600 * slot[3]
        if marginal is None and energy >= need_kwh:
            marginal = slot[2]
    return sorted(chosen)


def merge(slots: list[Slot]) -> list[tuple[datetime, datetime]]:
    """Sammenhengende perioder av kvarterene."""
    out: list[tuple[datetime, datetime]] = []
    for start, end, *_rest in sorted(slots):
        if out and out[-1][1] == start:
            out[-1] = (out[-1][0], end)
        else:
            out.append((start, end))
    return out
