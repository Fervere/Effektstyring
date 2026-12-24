"""Statistikk for «Lager mat»: hvor ofte, hvor lenge, og hva som måtte vike."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

KEEP = timedelta(days=400)
MAX_SESSIONS = 1000
MIN_SESSION = 60  # s: kortere enn dette er et feiltrykk
MAX_STEP = 60  # s mellom to målinger som regnes med
GROUPS = ("charger", "water", "heaters")
EMPTY = {f"{g}_s": 0.0 for g in GROUPS}


class CookingStats:
    """Øktene, nyeste sist, og den som pågår."""

    def __init__(self) -> None:
        """Ingen økter."""
        self.sessions: list[dict[str, Any]] = []
        self.current: dict[str, Any] | None = None
        self._last: datetime | None = None

    # ------------------------------------------------------------------ økten

    @callback
    def begin(self, now: datetime, automatic: bool) -> None:
        """Ny økt. Fortsetter den som alt går (ny tid, eller komfyren tok over)."""
        if self.current is None:
            self.current = {
                "start": now.isoformat(),
                "automatic": automatic,
                "peak_w": 0.0,
                "stove_kwh": None,
                **EMPTY,
            }
            self._last = now

    @callback
    def track(
        self,
        now: datetime,
        paused: Iterable[str],
        house: float | None,
        stove: float | None,
    ) -> None:
        """Tell tiden siden sist for det som viker nå."""
        s = self.current
        last, self._last = self._last, now
        if s is None or last is None:
            return
        seconds = (now - last).total_seconds()
        if not 0 < seconds <= MAX_STEP:
            return
        groups = {p if p in GROUPS else "heaters" for p in paused}
        for group in groups:
            s[f"{group}_s"] = round(s[f"{group}_s"] + seconds, 1)
        if house is not None:
            s["peak_w"] = max(s["peak_w"], round(house))
        if stove is not None:
            kwh = stove * seconds / 3_600_000
            s["stove_kwh"] = round((s["stove_kwh"] or 0.0) + kwh, 5)

    @callback
    def finish(self, now: datetime) -> None:
        """Avslutt økten og legg den i loggen."""
        s, self.current, self._last = self.current, None, None
        start = dt_util.parse_datetime(s["start"]) if s else None
        if s is None or start is None:
            return
        seconds = round((now - start).total_seconds())
        if seconds < MIN_SESSION:
            return
        s["seconds"] = seconds
        self.sessions.append(s)
        oldest = now - KEEP
        self.sessions = [
            x
            for x in self.sessions[-MAX_SESSIONS:]
            if (t := dt_util.parse_datetime(x["start"])) is not None and t >= oldest
        ]

    # ------------------------------------------------------------------ oppsummering

    def since(self, start: datetime) -> dict[str, Any]:
        """Avsluttede økter som begynte etter «start»."""
        rows = [
            s
            for s in self.sessions
            if (t := dt_util.parse_datetime(s["start"])) is not None and t >= start
        ]
        total = sum(s["seconds"] for s in rows)
        kwh = [s["stove_kwh"] for s in rows if s["stove_kwh"] is not None]
        return {
            "count": len(rows),
            "automatic": sum(1 for s in rows if s["automatic"]),
            "minutes": round(total / 60),
            "average_minutes": round(total / 60 / len(rows)) if rows else None,
            "longest_minutes": round(max(s["seconds"] for s in rows) / 60)
            if rows
            else None,
            # Økter der noe faktisk måtte vike
            "needed": sum(1 for s in rows if any(s[f"{g}_s"] for g in GROUPS)),
            **{
                f"{g}_minutes": round(sum(s[f"{g}_s"] for s in rows) / 60)
                for g in GROUPS
            },
            "peak_w": max((s["peak_w"] for s in rows), default=None),
            "stove_kwh": round(sum(kwh), 2) if kwh else None,
        }

    def days(self, now: datetime, days: int) -> dict[str, Any]:
        """De siste dagene."""
        return self.since(now - timedelta(days=days))

    def week(self, now: datetime) -> dict[str, Any]:
        """Denne uka (fra mandag)."""
        today = dt_util.start_of_local_day(dt_util.as_local(now))
        monday = today.date() - timedelta(days=today.weekday())
        return self.since(dt_util.start_of_local_day(monday))

    @property
    def last(self) -> dict[str, Any] | None:
        """Siste avsluttede økt, kort."""
        if not self.sessions:
            return None
        s = self.sessions[-1]
        return {
            "start": s["start"],
            "minutes": round(s["seconds"] / 60),
            "automatic": s["automatic"],
            "paused": [g for g in GROUPS if s[f"{g}_s"]],
            "peak_w": s["peak_w"],
        }

    # ------------------------------------------------------------------ lagring

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {"sessions": self.sessions, "current": self.current}

    def restore(self, data: dict[str, Any] | None) -> None:
        """Gjenopprett."""
        data = data or {}
        self.sessions = [s for s in data.get("sessions") or [] if _valid(s)]
        current = data.get("current")
        if isinstance(current, dict) and current.get("start"):
            self.current = {
                "automatic": False,
                "peak_w": 0.0,
                "stove_kwh": None,
                **EMPTY,
                **current,
            }


def _valid(s: Any) -> bool:
    keys = ("start", "seconds", "automatic", "peak_w", "stove_kwh", *EMPTY)
    return isinstance(s, dict) and all(k in s for k in keys)


def _time(minutes: float) -> str:
    """«45 min» eller «2 t 05 min»."""
    hours, rest = divmod(round(minutes), 60)
    return f"{hours} t {rest:02d} min" if hours else f"{rest} min"


def summary_line(week: dict[str, Any]) -> str | None:
    """Linjen i ukesoppsummeringen, None når det ikke er brukt."""
    n = week["count"]
    if not n:
        return None
    line = f"Lager mat: {n} {'gang' if n == 1 else 'ganger'}, {_time(week['minutes'])}"
    if week["automatic"]:
        line += f" ({week['automatic']} startet av komfyren)"
    names = {"charger": "bil", "water": "bereder", "heaters": "ovner"}
    held = [
        f"{names[g]} {_time(week[f'{g}_minutes'])}"
        for g in GROUPS
        if week[f"{g}_minutes"]
    ]
    return line + (f". Ventet: {', '.join(held)}" if held else ". Ingenting måtte vike")
