"""Automatisk justering av bufferne for ladingen, lært time for time.

Etter hver hele time med lading og timesgrense:
- Stabiliseringsbuffer: opp når bilen ble justert oftere enn målet, ned når
  den var rolig og timen hadde ubrukt plass.
- Minste endring: opp når de fleste justeringene var små, ned når det var
  rolig.
- Buffer timesgrense: opp når timen gikk over grensen, ned forsiktig etter et
  døgn uten at det skjedde.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

STABLE_MIN, STABLE_MAX, STABLE_UP, STABLE_DOWN = 0.3, 3.0, 0.2, 0.1
BUFFER_MIN, BUFFER_MAX, BUFFER_UP, BUFFER_DOWN = 0.2, 1.5, 0.2, 0.05
STEP_MIN, STEP_MAX = 1, 4
OK_HOURS_BEFORE_LOWER = 24
MIN_CHARGE_SECONDS = 1800  # timen teller bare med minst 30 min lading
HISTORY_HOURS = 24 * 7


class AutoTuner:
    """Lærte verdier og hvorfor de ble endret."""

    def __init__(self) -> None:
        """Ingen lærte verdier ennå: startverdiene fra innstillingene brukes."""
        self.stable: float | None = None
        self.buffer: float | None = None
        self.step: int | None = None
        self.ok_hours = 0
        self.log: deque[dict[str, Any]] = deque(maxlen=50)
        self.hours: deque[dict[str, Any]] = deque(maxlen=HISTORY_HOURS)

    # ------------------------------------------------------------------ læring

    def close_hour(
        self,
        start: datetime,
        *,
        energy: float,
        limit: float | None,
        adjustments: list[dict[str, Any]],
        charge_seconds: float,
        disturbed: bool,
        target: float,
        stable: float,
        buffer: float,
        step: int,
        auto: dict[str, bool],
    ) -> list[str]:
        """Lær av en hel time. Gir tekster om det som ble endret."""
        record = {
            "start": start.isoformat(),
            "energy": round(energy, 3),
            "limit": limit,
            "adjustments": len(adjustments),
            "charge_min": round(charge_seconds / 60),
            "over": bool(limit and energy > limit),
            "counted": False,
        }
        self.hours.append(record)
        if not limit or disturbed or charge_seconds < MIN_CHARGE_SECONDS:
            return []
        record["counted"] = True
        n = len(adjustments)
        unused = limit - energy
        changes: list[str] = []

        def change(kind: str, before: float, after: float, why: str, unit: str) -> None:
            self.log.append(
                {
                    "time": dt_util.utcnow().isoformat(),
                    "hour": start.isoformat(),
                    "kind": kind,
                    "from": before,
                    "to": after,
                    "why": why,
                    "unit": unit,
                }
            )
            changes.append(
                f"{_NAMES[kind]} {_fmt(before)} → {_fmt(after)} {unit}: {why}"
            )

        if auto.get("stable"):
            new = stable
            if n > target:
                new = min(stable + STABLE_UP, STABLE_MAX)
                why = f"{n} justeringer forrige time (mål {target:g})"
            elif n <= target / 2 and unused > stable + 0.3:
                new = max(stable - STABLE_DOWN, STABLE_MIN)
                why = f"rolig ({n} justeringer) og {unused:.2f} kWh ubrukt"
            new = round(new, 2)
            if new != stable:
                change("stable", stable, new, why, "kWh")
            self.stable = new

        if auto.get("step"):
            small = sum(
                1
                for a in adjustments
                if abs((a.get("to") or 0) - (a.get("from") or 0)) <= step + 1
            )
            new_step = step
            if n > target and n and small / n >= 0.6:
                new_step = min(step + 1, STEP_MAX)
                why = f"{small} av {n} justeringer var små"
            elif n <= target / 3 and step > STEP_MIN:
                new_step = step - 1
                why = f"rolig ({n} justeringer)"
            if new_step != step:
                change("step", step, new_step, why, "A")
            self.step = new_step

        if auto.get("buffer"):
            new = buffer
            if energy > limit:
                new = min(buffer + BUFFER_UP, BUFFER_MAX)
                why = f"timen endte på {energy:.2f} kWh, over grensen {limit:g}"
                self.ok_hours = 0
            else:
                self.ok_hours += 1
                if self.ok_hours >= OK_HOURS_BEFORE_LOWER and unused > buffer + 0.3:
                    new = max(buffer - BUFFER_DOWN, BUFFER_MIN)
                    why = f"{self.ok_hours} timer under grensen"
                    self.ok_hours = 0
            new = round(new, 2)
            if new != buffer:
                change("buffer", buffer, new, why, "kWh")
            self.buffer = new
        return changes

    def reset(self, kind: str) -> None:
        """Glem en lært verdi (når automatikken slås av)."""
        setattr(self, kind, None)

    # ------------------------------------------------------------------ visning

    def summary(self) -> dict[str, Any]:
        """Til siden."""
        week = list(self.hours)
        counted = [h for h in week if h["counted"]]
        return {
            "stable": self.stable,
            "buffer": self.buffer,
            "step": self.step,
            "log": list(reversed(self.log)),
            "hours_counted": len(counted),
            "hours_over": sum(1 for h in week if h["over"]),
            "avg_adjustments": round(
                sum(h["adjustments"] for h in counted) / len(counted), 1
            )
            if counted
            else None,
        }

    # ------------------------------------------------------------------ lagring

    def as_store(self) -> dict[str, Any]:
        """For lagring."""
        return {
            "stable": self.stable,
            "buffer": self.buffer,
            "step": self.step,
            "ok_hours": self.ok_hours,
            "log": list(self.log),
            "hours": list(self.hours),
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Gjenopprett."""
        if not data:
            return
        self.stable = data.get("stable")
        self.buffer = data.get("buffer")
        self.step = data.get("step")
        self.ok_hours = int(data.get("ok_hours") or 0)
        self.log = deque(data.get("log") or [], maxlen=50)
        self.hours = deque(data.get("hours") or [], maxlen=HISTORY_HOURS)


_NAMES = {
    "stable": "Stabiliseringsbuffer",
    "buffer": "Buffer timesgrense",
    "step": "Minste endring",
}


def _fmt(value: float) -> str:
    return f"{value:g}".replace(".", ",")
