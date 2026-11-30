"""Husets energi i sanntid, rettet etter målerens teller.

HAN-måleren sender totalen noen sekunder etter timeskiftet, så Home Assistant
legger den i feil time. Denne telleren øker hvert minutt fra effekten (samme
tall som timesmåleren) og havner i riktig time. Når måleren melder ny total,
sammenlignes den med vår verdi ved timeskiftet (ikke nå, så tiden etter
timeskiftet ikke telles som avvik):

- Måleren er foran: telleren hopper opp med en gang.
- Telleren er foran: den kan ikke gå ned (total_increasing), så den teller med
  halv fart til måleren har tatt den igjen.
"""

from __future__ import annotations

from typing import Any

MIN_SPEED = 0.5  # laveste fart når telleren er foran


class EnergyCounter:
    """Total kWh som følger måleren."""

    def __init__(self) -> None:
        """Start på null."""
        self.total = 0.0
        self.at_boundary: float | None = None  # vår total ved siste timeskifte
        self.meter_base: float | None = None  # målerens verdi ved start
        self.total_base = 0.0  # vår total ved timeskiftet da
        self.meter_last: float | None = None
        self.ahead = 0.0  # kWh vi er foran måleren og skal telle bort
        self.jumped = 0.0  # summen av hopp opp (til diagnose)

    def add(self, kwh: float) -> None:
        """Forbruk siden forrige gang."""
        if kwh <= 0:
            return
        cut = min(self.ahead, kwh * (1 - MIN_SPEED))
        self.ahead -= cut
        self.total += kwh - cut

    def boundary(self) -> None:
        """Timeskifte: husk verdien måleren skal sammenlignes med."""
        self.at_boundary = self.total

    def meter(self, value: float | None) -> None:
        """Avlesning fra måleren (total kWh); ny verdi rett etter timeskiftet."""
        if value is None or value <= 0 or value == self.meter_last:
            return
        ref = self.at_boundary if self.at_boundary is not None else self.total
        if self.meter_base is None or value < (self.meter_last or 0) - 0.01:
            # Første avlesning, eller ny måler: start sammenligningen her
            self.meter_base, self.total_base = value, ref
            self.meter_last = value
            self.ahead = 0.0
            return
        self.meter_last = value
        diff = self.total_base + (value - self.meter_base) - ref
        if diff > 0:
            self.total += diff
            self.jumped += diff
            if self.at_boundary is not None:
                self.at_boundary += diff
            self.ahead = 0.0
        else:
            self.ahead = -diff

    @property
    def deviation(self) -> float | None:
        """Hvor mye vi er foran måleren (kWh), etter siste avlesning."""
        if self.meter_base is None:
            return None
        return round(self.ahead, 3)

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "total": self.total,
            "at_boundary": self.at_boundary,
            "meter_base": self.meter_base,
            "total_base": self.total_base,
            "meter_last": self.meter_last,
            "ahead": self.ahead,
            "jumped": self.jumped,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Fra lagring."""
        self.total = float(data.get("total") or 0.0)
        self.at_boundary = data.get("at_boundary")
        self.meter_base = data.get("meter_base")
        self.total_base = float(data.get("total_base") or 0.0)
        self.meter_last = data.get("meter_last")
        self.ahead = float(data.get("ahead") or 0.0)
        self.jumped = float(data.get("jumped") or 0.0)
