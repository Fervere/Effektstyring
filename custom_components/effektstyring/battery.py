"""Lær bilens batteristørrelse fra ladingene.

Etter en lading der batteriet steg minst MIN_RISE prosentpoeng regnes
kWh fra nettet per 100 %. Det er medregnet ladetapet, og ganget med
virkningsgraden i ladeplanen blir det batteristørrelsen planen bruker.

Batterinivået fra bilen kommer ofte sent. Økningen måles derfor først
WAIT_AFTER etter at ladingen stoppet, og det høyeste nivået som kom
innen da brukes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

MIN_RISE = 20.0  # prosentpoeng
WAIT_AFTER = 600  # s etter at ladingen stoppet
KEEP = 20  # ladinger i historikken
AVERAGE_OF = 5
BATTERY_MIN, BATTERY_MAX = 15.0, 200.0


class BatteryLearner:
    """Ladinger og lært batteristørrelse."""

    def __init__(self) -> None:
        """Ingenting lært ennå."""
        self.sessions: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None

    @property
    def learned(self) -> float | None:
        """Snitt av de siste ladingene som ble godtatt (kWh batteri)."""
        used = [s["battery"] for s in self.sessions if s.get("used")][-AVERAGE_OF:]
        return round(sum(used) / len(used), 1) if used else None

    def sample(
        self,
        now: datetime,
        charging: bool,
        soc: float | None,
        session_kwh: float,
        disconnected: bool,
        efficiency: float,
    ) -> dict[str, Any] | None:
        """Ett minutt. Gir ladingen når den er ferdig regnet ut."""
        cur = self._current
        if charging and soc is not None:
            if cur is None or session_kwh < cur["kwh1"]:
                # Ny lading (eller tellingen startet på nytt)
                cur = self._current = {
                    "start": now.isoformat(),
                    "soc0": soc,
                    "soc1": soc,
                    "kwh0": session_kwh,
                    "kwh1": session_kwh,
                }
            cur["soc1"] = max(cur["soc1"], soc)
            cur["kwh1"] = session_kwh
            cur["last"] = now.isoformat()
            return None
        if cur is None:
            return None
        if soc is not None:
            cur["soc1"] = max(cur["soc1"], soc)
        last = dt_util.parse_datetime(cur.get("last", cur["start"]))
        waited = (now - last).total_seconds() if last else WAIT_AFTER
        if waited < WAIT_AFTER and not (disconnected and waited >= 60):
            return None
        self._current = None
        return self._finish(cur, now, efficiency)

    def _finish(
        self, cur: dict[str, Any], now: datetime, efficiency: float
    ) -> dict[str, Any] | None:
        rise = cur["soc1"] - cur["soc0"]
        kwh = cur["kwh1"] - cur["kwh0"]
        if rise <= 0 or kwh <= 0.5:
            return None
        per_100 = kwh / rise * 100
        battery = per_100 * efficiency
        used = rise >= MIN_RISE and BATTERY_MIN <= battery <= BATTERY_MAX
        why = (
            ""
            if used
            else (
                f"under {MIN_RISE:.0f} % økning"
                if rise < MIN_RISE
                else "urimelig verdi"
            )
        )
        session = {
            "date": dt_util.as_local(now).date().isoformat(),
            "from": round(cur["soc0"]),
            "to": round(cur["soc1"]),
            "kwh": round(kwh, 1),
            "per_100": round(per_100, 1),
            "battery": round(battery, 1),
            "used": used,
            "why": why,
        }
        self.sessions = [*self.sessions, session][-KEEP:]
        return session

    def forget(self) -> None:
        """Glem det lærte (ny bil)."""
        self.sessions = []
        self._current = None

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {"sessions": self.sessions, "current": self._current}

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fra lagring."""
        data = data or {}
        self.sessions = list(data.get("sessions") or [])
        self._current = data.get("current")
