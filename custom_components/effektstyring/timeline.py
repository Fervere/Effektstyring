"""Tidslinje: hva styringen har gjort, med tid og grunn."""

from __future__ import annotations

from collections import deque
from typing import Any

from homeassistant.util import dt as dt_util

TIMELINE_SIZE = 200

# Grupper for filtrering og ikon på siden
KINDS = {
    "shed": "load",
    "restore": "load",
    "emergency": "alarm",
    "sensor_fault": "alarm",
    "sensor_ok": "load",
    "rotation": "heater",
    "heater_on": "heater",
    "vent_away": "vent",
    "vent_home": "vent",
    "heater_mode": "heater",
    "heater_off": "heater",
    "extra_on": "heater",
    "extra_off": "heater",
    "water_on": "water",
    "water_off": "water",
    "charge_start": "car",
    "charge_stop": "car",
    "tier": "tariff",
    "setback": "comfort",
    "comfort": "comfort",
    "tuning": "car",
}


class Timeline:
    """De siste hendelsene, nyeste sist."""

    def __init__(self) -> None:
        """Tom."""
        self.items: deque[dict[str, Any]] = deque(maxlen=TIMELINE_SIZE)

    def add(self, kind: str, text: str, **data: Any) -> None:
        """Ny hendelse."""
        self.items.append(
            {
                "time": dt_util.utcnow().isoformat(),
                "kind": kind,
                "group": KINDS.get(kind, "other"),
                "text": text,
                **data,
            }
        )

    def as_list(self) -> list[dict[str, Any]]:
        """Nyeste først."""
        return list(reversed(self.items))

    def restore(self, items: list[dict[str, Any]]) -> None:
        """Gjenopprett (lagret nyeste først)."""
        self.items.clear()
        for item in reversed(items or []):
            self.items.append(item)
