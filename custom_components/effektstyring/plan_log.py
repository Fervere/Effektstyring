"""Traff ladeplanen? Én rad per tur med «Klar til avreise».

En tur starter når planmodus er på, bilen er koblet til og batterinivået er
kjent, og slutter ved avreise, når bilen kobles fra (da dro du) eller når
lademodus endres. For hver tur lagres batterinivå før og etter, målet, kWh,
hva ladingen kostet med prisen i hvert øyeblikk, hva planen regnet med, og
hva det ville kostet å lade med en gang bilen ble koblet til.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

MAX_TRIPS = 30
READY_SLACK = 1.0  # % under målet som fortsatt regnes som klar (bilen runder)
MIN_KWH = 0.2  # turer uten lading og uten behov lagres ikke


class PlanLog:
    """Turene med ladeplan."""

    def __init__(self) -> None:
        """Tom logg."""
        self.trip: dict[str, Any] | None = None
        self.trips: list[dict[str, Any]] = []

    def update(
        self,
        now: datetime,
        *,
        active: bool,
        connected: bool | None,
        soc: float | None,
        target: float,
        departure: datetime | None,
        need_kwh: float | None,
        planned_price: float | None,
        now_price: float | None,
        kwh: float,
        price: float | None,
    ) -> dict[str, Any] | None:
        """Ett steg. Returnerer turen som ble avsluttet, hvis noen."""
        finished = None
        t = self.trip
        if t is not None:
            reason = None
            if now >= dt_util.parse_datetime(t["departure"]):
                reason = "departure"
            elif connected is False:
                reason = "disconnected"
            elif not active:
                reason = "mode"
            if reason:
                finished = self._finish(now, reason, soc)
                t = None
        if (
            not active
            or connected is False
            or soc is None
            or departure is None
            or departure <= now  # planen har ikke rukket å gå videre til neste avreise
        ):
            return finished
        if t is None:
            t = self.trip = {
                "start": now.isoformat(),
                "departure": departure.isoformat(),
                "soc_start": soc,
                "target": target,
                "need_kwh": round(need_kwh or 0.0, 2),
                "planned_price": planned_price,
                "now_price": now_price,
                "kwh": 0.0,
                "cost": 0.0,
                "priced_kwh": 0.0,
                "done_at": None,
            }
        # Avreise eller mål kan endres underveis: siste verdi gjelder
        t["departure"] = departure.isoformat()
        t["target"] = target
        t["soc"] = soc
        if planned_price is not None and t.get("planned_price") is None:
            t["planned_price"] = planned_price
        if kwh > 0:
            t["kwh"] += kwh
            if price is not None:
                t["cost"] += kwh * price
                t["priced_kwh"] += kwh
        if t["done_at"] is None and need_kwh is not None and need_kwh <= 0:
            t["done_at"] = now.isoformat()
        return finished

    def _finish(
        self, now: datetime, reason: str, soc: float | None
    ) -> dict[str, Any] | None:
        t, self.trip = self.trip, None
        if t is None:
            return None
        if t["kwh"] < MIN_KWH and t["need_kwh"] < MIN_KWH:
            return None  # ingenting å lade: ikke en tur
        soc_end = soc if soc is not None else t.get("soc")
        ready = t["done_at"] is not None or (
            soc_end is not None and soc_end >= t["target"] - READY_SLACK
        )
        avg = t["cost"] / t["priced_kwh"] if t["priced_kwh"] > 0 else None
        saved = (
            (t["now_price"] - avg) * t["priced_kwh"]
            if avg is not None and t.get("now_price") is not None
            else None
        )
        result = {
            "start": t["start"],
            "end": now.isoformat(),
            "departure": t["departure"],
            "reason": reason,
            "soc_start": t["soc_start"],
            "soc_end": soc_end,
            "target": t["target"],
            "ready": ready,
            "done_at": t["done_at"],
            "kwh": round(t["kwh"], 2),
            "need_kwh": t["need_kwh"],
            "cost": round(t["cost"], 2) if t["priced_kwh"] > 0 else None,
            "price": round(avg, 3) if avg is not None else None,
            "planned_price": t.get("planned_price"),
            "now_price": t.get("now_price"),
            "saved": round(saved, 2) if saved is not None else None,
        }
        self.trips.append(result)
        del self.trips[:-MAX_TRIPS]
        return result

    def summary(self) -> dict[str, Any]:
        """Til Læring-fanen."""
        trips = self.trips
        priced = [t for t in trips if t.get("saved") is not None]
        return {
            "trips": list(reversed(trips)),
            "count": len(trips),
            "ready": sum(1 for t in trips if t["ready"]),
            "saved": round(sum(t["saved"] for t in priced), 1) if priced else None,
            "kwh": round(sum(t["kwh"] for t in trips), 1),
            "current": dict(self.trip) if self.trip else None,
        }

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {"trip": self.trip, "trips": self.trips}

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fra lagring."""
        if not isinstance(data, dict):
            return
        trip = data.get("trip")
        self.trip = trip if isinstance(trip, dict) and "departure" in trip else None
        self.trips = [t for t in data.get("trips") or [] if isinstance(t, dict)][
            -MAX_TRIPS:
        ]
