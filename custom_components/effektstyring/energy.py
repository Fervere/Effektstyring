"""Husets energi i sanntid, rettet etter målerens teller.

HAN-måleren sender totalen for timen noen sekunder etter timeskiftet, så
Home Assistant legger den i feil time. Denne telleren øker hvert minutt fra
effekten (samme tall som timesmåleren), og hver gang måleren melder ny total
regnes avviket ut. Avviket fordeles over neste time, slik at summen over tid
blir lik måleren. Telleren går aldri baklengs: er den foran, teller den
saktere (minst halv fart) til måleren har tatt den igjen.
"""

from __future__ import annotations

from typing import Any

SPREAD_MIN = 60  # minutter avviket fordeles over
MIN_SPEED = 0.5  # laveste fart når telleren er foran


class EnergyCounter:
    """Total kWh som er lik måleren over tid."""

    def __init__(self) -> None:
        """Start på null."""
        self.total = 0.0
        self.meter_base: float | None = None  # målerens verdi ved start
        self.total_base = 0.0  # vår total da
        self.meter_last: float | None = None
        self.debt = 0.0  # kWh som gjenstår å rette (negativ: vi er foran)
        self.rate = 0.0  # kWh per minutt som legges til/trekkes fra

    def add(self, kwh: float) -> None:
        """Forbruk siden forrige minutt."""
        if kwh <= 0 and self.debt <= 0:
            return
        step = max(0.0, kwh)
        if self.debt > 0:
            extra = min(self.debt, self.rate)
            step += extra
            self.debt -= extra
        elif self.debt < 0:
            cut = min(-self.debt, step * (1 - MIN_SPEED))
            step -= cut
            self.debt += cut
        self.total += step

    def meter(self, value: float | None) -> None:
        """Ny avlesning fra måleren (total kWh)."""
        if value is None or value <= 0:
            return
        if self.meter_base is None or value < (self.meter_last or 0) - 0.01:
            # Første avlesning, eller ny måler: start sammenligningen her
            self.meter_base, self.total_base = value, self.total
            self.meter_last = value
            self.debt = self.rate = 0.0
            return
        if value == self.meter_last:
            return
        self.meter_last = value
        target = self.total_base + (value - self.meter_base)
        self.debt = target - self.total
        self.rate = abs(self.debt) / SPREAD_MIN

    @property
    def deviation(self) -> float | None:
        """Hvor mye vi er foran (+) eller bak (-) måleren nå, i kWh."""
        if self.meter_base is None:
            return None
        return round(-self.debt, 3)

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "total": self.total,
            "meter_base": self.meter_base,
            "total_base": self.total_base,
            "meter_last": self.meter_last,
            "debt": self.debt,
            "rate": self.rate,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Fra lagring."""
        self.total = float(data.get("total") or 0.0)
        self.meter_base = data.get("meter_base")
        self.total_base = float(data.get("total_base") or 0.0)
        self.meter_last = data.get("meter_last")
        self.debt = float(data.get("debt") or 0.0)
        self.rate = float(data.get("rate") or 0.0)
