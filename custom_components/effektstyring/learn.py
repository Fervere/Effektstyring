"""Læring av merkeeffekt fra en effektsensor.

Høyeste målte effekt er merkeeffekten. En enkelt topp langt over det kjente
(feilmåling, W/kW-forveksling) skal ikke låse en for høy verdi, men en høyere
effekt som holder seg i et minutt er ekte: da var den første verdien for lav
(for eksempel målt mens termostaten slo av).
"""

from __future__ import annotations

from datetime import datetime

JUMP = 1.5  # mer enn dette over det kjente må bekreftes
CONFIRM_SECONDS = 60
CONFIRM_SPREAD = 0.2  # målingene må ligge innenfor ±20 %


class PowerLearner:
    """Holder styr på en mulig ny, mye høyere merkeeffekt."""

    def __init__(self) -> None:
        """Ingen kandidat."""
        self._candidate: float | None = None
        self._since: datetime | None = None

    def update(
        self, learned: float | None, power: float | None, now: datetime
    ) -> float | None:
        """Gi ny lært verdi (eller den gamle)."""
        if power is None or power <= (learned or 0):
            if power is not None and learned and power <= learned * JUMP:
                self._candidate = self._since = None
            return learned
        if learned is None or power <= learned * JUMP:
            self._candidate = self._since = None
            return round(power)
        # Mye høyere: må holde seg en stund før den godtas
        if (
            self._candidate is None
            or abs(power - self._candidate) > self._candidate * CONFIRM_SPREAD
        ):
            self._candidate, self._since = power, now
            return learned
        self._candidate = max(self._candidate, power)
        if (now - self._since).total_seconds() >= CONFIRM_SECONDS:
            value = round(self._candidate)
            self._candidate = self._since = None
            return value
        return learned
