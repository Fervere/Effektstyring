"""Hva integrasjonen har lært, og hvordan det har endret seg.

- Endringer: én liste med det som er lært på nytt, med årsak (de siste 200).
- Døgnbilder: alle lærte verdier én gang i døgnet (90 døgn), så siden kan
  vise hvordan de har utviklet seg.
- Måleravvik: effektsensoren mot målerens teller per døgn.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

KEEP_EVENTS = 200
KEEP_DAYS = 90


class LearnLog:
    """Logg og døgnbilder av lærte verdier."""

    def __init__(self) -> None:
        """Tom."""
        self.events: deque[dict[str, Any]] = deque(maxlen=KEEP_EVENTS)
        self.days: dict[str, dict[str, Any]] = {}
        self.meter_days: dict[str, list[float]] = {}  # dag: [effekt kWh, måler kWh]
        self.noted: dict[str, float] = {}  # siste loggførte verdi per nøkkel

    def track(
        self,
        area: str,
        key: str,
        name: str,
        value: float | None,
        unit: str,
        why: str,
        threshold: float = 0.05,
    ) -> None:
        """Logg en verdi som læres gradvis, bare når den har flyttet seg merkbart."""
        if value is None:
            return
        last = self.noted.get(key)
        if last is not None and abs(value - last) <= abs(last) * threshold:
            return
        self.noted[key] = value
        self.note(area, name, last, value, unit, why)

    def note(
        self,
        area: str,
        name: str,
        before: float | None,
        after: float | None,
        unit: str,
        why: str = "",
        now: datetime | None = None,
    ) -> None:
        """En lært verdi har endret seg."""
        self.events.append(
            {
                "time": (now or dt_util.utcnow()).isoformat(),
                "area": area,
                "name": name,
                "from": None if before is None else round(before, 3),
                "to": None if after is None else round(after, 3),
                "unit": unit,
                "why": why,
            }
        )

    def snapshot(self, now: datetime, values: dict[str, Any]) -> bool:
        """Døgnbilde (én gang per døgn). Gir True når et nytt ble tatt."""
        day = dt_util.as_local(now).date().isoformat()
        if day in self.days:
            self.days[day].update(values)
            return False
        self.days[day] = dict(values)
        for key in sorted(self.days)[:-KEEP_DAYS]:
            del self.days[key]
        return True

    def meter_day(self, day: str, estimate: float, measured: float) -> None:
        """Legg til en time med både effektsensor og måler."""
        item = self.meter_days.setdefault(day, [0.0, 0.0])
        item[0] += estimate
        item[1] += measured
        for key in sorted(self.meter_days)[:-KEEP_DAYS]:
            del self.meter_days[key]

    def meter_deviation(self, days: int = 7) -> float | None:
        """Effektsensoren mot måleren siste døgn, i prosent (negativ: under)."""
        recent = sorted(self.meter_days.items())[-days:]
        est = sum(v[0] for _, v in recent)
        met = sum(v[1] for _, v in recent)
        if met < 5:
            return None
        return round((est - met) / met * 100, 2)

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "events": list(self.events),
            "days": self.days,
            "meter_days": self.meter_days,
            "noted": self.noted,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Fra lagring."""
        self.events = deque(data.get("events") or [], maxlen=KEEP_EVENTS)
        self.days = data.get("days") or {}
        self.meter_days = data.get("meter_days") or {}
        self.noted = data.get("noted") or {}
