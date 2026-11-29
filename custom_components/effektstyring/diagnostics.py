"""Diagnostikk for feilsøking."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import RotationConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: RotationConfigEntry
) -> dict[str, Any]:
    """Oppsett og tilstand."""
    c = entry.runtime_data
    return {
        "data": dict(entry.data),
        "options": dict(entry.options),
        "status": c.status,
        "active_group": c.active_group,
        "last_rotation": c.last_rotation,
        "next_rotation": c.next_rotation,
        "command_failures": c.command_failures,
        "heaters": [asdict(h) for h in c.heaters.values()],
        "load": {
            "level": c.load.level,
            "blocked": sorted(c.load.blocked_entities),
            "snapshot": c.load.snapshot,
            "released_w": c.load.drop,
            "amps": c.load.amps,
            "house_w": c.load.house,
            "base_w": c.load.base,
            "allowed_w": c.load.allowed,
            "charger_amps": c.load.charger_amps,
            "charge_status": c.load.reason,
            "fault": c.load.fault,
            "daily_peaks": c.load.daily_peaks,
        },
    }
