"""Statistikk over justeringer av ladestrømmen: hvor ofte, fra og til, og hvorfor."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

LOG_SIZE = 200
KEEP = timedelta(hours=24)

# Hvorfor en ønsket endring ble holdt igjen
HOLD_REASONS = (
    "band",  # timen er innenfor stabiliseringsbufferen
    "settle",  # venter på at målingene følger etter forrige endring
    "raise_hold",  # 60 s mellom økninger
    "lower_hold",  # 15 s mellom små senkinger
    "soft_limit",  # mange kall siste time: økninger spares
    "pause",  # Easee ba om pause (429)
    "step",  # endringen er mindre enn minste steg
)


class ChargeStats:
    """Justeringer av ladestrømmen."""

    def __init__(self) -> None:
        """Tomt."""
        self.log: deque[dict[str, Any]] = deque(maxlen=LOG_SIZE)
        self.times: deque[datetime] = deque()
        self.day: str | None = None
        self.today = 0
        self.max_minute = 0
        self.held: dict[str, int] = {}
        self.holding: str | None = None

    # ------------------------------------------------------------------ registrering

    def _roll(self, now: datetime) -> None:
        day = dt_util.as_local(now).date().isoformat()
        if day != self.day:
            self.day = day
            self.today = 0
            self.max_minute = 0
            self.held = {}
        while self.times and now - self.times[0] > KEEP:
            self.times.popleft()

    def add(self, now: datetime, before: int | None, after: int, **data: Any) -> None:
        """Ny justering sendt til laderen."""
        self._roll(now)
        self.times.append(now)
        self.today += 1
        self.max_minute = max(self.max_minute, self.per_minute(now))
        self.holding = None
        self.log.append(
            {
                "time": now.isoformat(),
                "from": before,
                "to": after,
                "direction": "up" if after > (before or 0) else "down",
                **data,
            }
        )

    def hold(self, now: datetime, reason: str | None) -> None:
        """En ønsket endring holdes igjen. Teller én gang per episode."""
        self._roll(now)
        if reason and reason != self.holding:
            self.held[reason] = self.held.get(reason, 0) + 1
        self.holding = reason

    # ------------------------------------------------------------------ tall

    def per_minute(self, now: datetime) -> int:
        """Justeringer siste minutt."""
        since = now - timedelta(minutes=1)
        return sum(1 for t in self.times if t >= since)

    def per_hour(self, now: datetime) -> int:
        """Justeringer siste time."""
        since = now - timedelta(hours=1)
        return sum(1 for t in self.times if t >= since)

    def hourly(self, now: datetime) -> list[dict[str, Any]]:
        """Antall per time de siste 24 timene (eldste først)."""
        start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
        buckets = [0] * 24
        for t in self.times:
            index = int((t - start).total_seconds() // 3600)
            if 0 <= index < 24:
                buckets[index] += 1
        return [
            {"start": (start + timedelta(hours=i)).isoformat(), "count": n}
            for i, n in enumerate(buckets)
        ]

    def summary(self, now: datetime) -> dict[str, Any]:
        """Til siden og sensoren."""
        self._roll(now)
        local = dt_util.as_local(now)
        hours_today = max(local.hour + local.minute / 60, 1 / 60)
        return {
            "per_minute": self.per_minute(now),
            "per_hour": self.per_hour(now),
            "today": self.today,
            "avg_per_hour_today": round(self.today / hours_today, 1),
            "max_per_minute_today": self.max_minute,
            "held": dict(self.held),
            "holding": self.holding,
            "hourly": self.hourly(now),
        }

    def as_list(self) -> list[dict[str, Any]]:
        """Loggen, nyeste først."""
        return list(reversed(self.log))

    # ------------------------------------------------------------------ lagring

    def as_store(self) -> dict[str, Any]:
        """For lagring."""
        return {
            "log": self.as_list(),
            "times": [t.isoformat() for t in self.times],
            "day": self.day,
            "today": self.today,
            "max_minute": self.max_minute,
            "held": self.held,
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Gjenopprett."""
        if not data:
            return
        self.log.clear()
        for item in reversed(data.get("log") or []):
            self.log.append(item)
        self.times = deque(
            t for t in (dt_util.parse_datetime(x) for x in data.get("times") or []) if t
        )
        self.day = data.get("day")
        self.today = int(data.get("today") or 0)
        self.max_minute = int(data.get("max_minute") or 0)
        self.held = dict(data.get("held") or {})
