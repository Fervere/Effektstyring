"""Hva strømmen koster med Norgespris, og hva den ville kostet med spotpris.

Forbruket tas fra timesmåleren (samme tall som kapasitetsleddet), og prisen
leses samtidig, så 15-minutterspriser blir riktige. Norgespris gjelder opp til
taket per måned; forbruk over taket koster spotpris i begge regnestykkene.
Nettleie og påslag er like i begge og tas ikke med.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

VAT = 1.25
KEEP_MONTHS = 13


def _empty() -> dict[str, float]:
    return {"kwh": 0.0, "norges": 0.0, "spot": 0.0}


class CostTracker:
    """Summerer kWh og kostnad per døgn og måned."""

    def __init__(self) -> None:
        """Tom."""
        self.days: dict[str, dict[str, float]] = {}
        self.months: dict[str, dict[str, float]] = {}

    def add(
        self,
        now: datetime,
        kwh: float,
        spot: float | None,
        norgespris: float,
        cap: float,
        vat: bool,
    ) -> None:
        """Legg til forbruk med prisen nå (kr/kWh)."""
        if kwh <= 0 or spot is None:
            return
        local = dt_util.as_local(now)
        day = local.date().isoformat()
        month = day[:7]
        spot_price = spot * VAT if vat else spot
        m = self.months.setdefault(month, _empty())
        under = max(0.0, min(kwh, cap - m["kwh"])) if cap > 0 else kwh
        norges = under * norgespris + (kwh - under) * spot_price
        for bucket in (m, self.days.setdefault(day, _empty())):
            bucket["kwh"] += kwh
            bucket["norges"] += norges
            bucket["spot"] += kwh * spot_price
        self._prune(month)

    def _prune(self, month: str) -> None:
        keep = sorted(self.months)[-KEEP_MONTHS:]
        self.months = {k: self.months[k] for k in keep}
        year, mon = int(month[:4]), int(month[5:7])
        previous = f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"
        self.days = {d: v for d, v in self.days.items() if d[:7] in (month, previous)}

    @staticmethod
    def _round(bucket: dict[str, float] | None) -> dict[str, float] | None:
        if bucket is None:
            return None
        return {
            "kwh": round(bucket["kwh"], 3),
            "norges": round(bucket["norges"], 2),
            "spot": round(bucket["spot"], 2),
            "saved": round(bucket["spot"] - bucket["norges"], 2),
        }

    def summary(self, now: datetime) -> dict[str, Any]:
        """I dag, denne og forrige måned, og døgnene i måneden."""
        local = dt_util.as_local(now)
        day = local.date().isoformat()
        month = day[:7]
        year, mon = local.year, local.month
        previous = f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"
        return {
            "today": self._round(self.days.get(day)),
            "month": self._round(self.months.get(month)),
            "last_month": self._round(self.months.get(previous)),
            "days": {
                d: self._round(v)
                for d, v in sorted(self.days.items())
                if d[:7] == month
            },
            "months": {m: self._round(v) for m, v in sorted(self.months.items())},
        }

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {"days": self.days, "months": self.months}

    def restore(self, data: dict[str, Any]) -> None:
        """Fra lagring."""
        self.days = {k: {**_empty(), **v} for k, v in (data.get("days") or {}).items()}
        self.months = {
            k: {**_empty(), **v} for k, v in (data.get("months") or {}).items()
        }
