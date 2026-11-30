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

from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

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
        # Når siste avlesning gjaldt (timeskiftet), for timens kWh fra måleren
        self.meter_at: datetime | None = None
        self.hour_value: float | None = None  # løpende måler: verdi ved timestart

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

    def meter(
        self, value: float | None, hour_start: datetime | None, live: bool = False
    ) -> tuple[datetime, float] | None:
        """Avlesning fra måleren (total kWh).

        hour_start er starten på timen vi er i nå. Gir (timestart, kWh) for en
        hel time målt av måleren når den er kjent.
        """
        if value is None or value <= 0 or hour_start is None:
            return None
        result = None
        if live and self.meter_last is not None and self.meter_at != hour_start:
            # Løpende måler: første verdi i ny time avslutter forrige time
            if (
                self.meter_at is not None
                and self.hour_value is not None
                and hour_start - self.meter_at == timedelta(hours=1)
            ):
                result = (self.meter_at, round(value - self.hour_value, 4))
            self.meter_at, self.hour_value = hour_start, value
        if value == self.meter_last:
            return result
        ref = self.total if live else self.at_boundary
        if ref is None:
            ref = self.total
        if self.meter_base is None or value < (self.meter_last or 0) - 0.01:
            # Første avlesning, eller ny måler: start sammenligningen her
            self.meter_base, self.total_base = value, ref
            self.meter_last = value
            self.ahead = 0.0
            if not live:
                self.meter_at = hour_start
            return result
        if not live:
            # Timeverdi: denne avlesningen gjelder timen før hour_start
            previous = hour_start - timedelta(hours=1)
            if self.meter_at == previous and self.meter_last is not None:
                result = (previous, round(value - self.meter_last, 4))
            self.meter_at = hour_start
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
        return result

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
            "meter_at": self.meter_at.isoformat() if self.meter_at else None,
            "hour_value": self.hour_value,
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
        at = dt_util.parse_datetime(str(data.get("meter_at") or ""))
        self.meter_at = dt_util.as_utc(at) if at else None
        self.hour_value = data.get("hour_value")
