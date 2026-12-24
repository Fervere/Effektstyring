"""Lager mat: bil, bereder og ovner på pause en stund, så komfyren får plassen.

Gjelder bare gruppene automatikken styrer. Pausen har alltid en slutt og
overlever omstart, så ingenting blir stående av. Rom som blir for kalde, og
soverom der noen sover, varmes som vanlig.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import COOKING_MAX, COOKING_MIN, OPT_COOKING_MINUTES

if TYPE_CHECKING:
    from .controller import Heater, RotationController

COOKING_GROUPS = ("charger", "water", "heaters")


class Cooking:
    """Pausen: når den startet og når den er over."""

    def __init__(self, rotation: RotationController) -> None:
        """Ingen pause."""
        self.rotation = rotation
        self.started: datetime | None = None
        self.until: datetime | None = None
        # Ovner som ble for kalde: varmes resten av pausen (ikke av og på)
        self.released: set[str] = set()
        self._unsub: Callable[[], None] | None = None

    @property
    def length(self) -> timedelta:
        """Valgt lengde."""
        minutes = float(self.rotation.option(OPT_COOKING_MINUTES))
        return timedelta(minutes=min(max(minutes, COOKING_MIN), COOKING_MAX))

    @property
    def active(self) -> bool:
        """Pausen pågår."""
        return self.until is not None and dt_util.utcnow() < self.until

    @property
    def groups(self) -> list[str]:
        """Gruppene som holdes på pause (bare de automatikken styrer)."""
        r = self.rotation
        return [g for g in COOKING_GROUPS if g in r.present_groups and r.auto(g)]

    def holds(self, entity_id: str) -> bool:
        """Ovnen holdes av nå."""
        heater = self.rotation.heaters.get(entity_id)
        return heater is not None and heater.cooking_off

    # ------------------------------------------------------------------ start og stopp

    @callback
    def start(self) -> None:
        """Start, eller begynn tiden på nytt hvis den alt går."""
        self.started = dt_util.utcnow()
        self.until = self.started + self.length
        self.released.clear()
        self._log("Lager mat: pause til")
        self._changed()

    @callback
    def stop(self) -> None:
        """Avslutt. Alt kommer tilbake på vanlig måte, én last om gangen."""
        if self.until is None:
            return
        self.started = self.until = None
        self.released.clear()
        if self.rotation.load is not None:
            self.rotation.load.timeline.add("auto", "Lager mat: ferdig")
        self._changed()

    @callback
    def options_updated(self) -> None:
        """Ny lengde mens pausen går: slutten flyttes."""
        if self.started is None or not self.active:
            return
        until = self.started + self.length
        if until == self.until:
            return
        self.until = until
        if not self.active:
            self.stop()
            return
        self._log("Lager mat: pause flyttet til")
        self._changed()

    def _log(self, text: str) -> None:
        if self.rotation.load is not None and self.until is not None:
            clock = f"{dt_util.as_local(self.until):%H:%M}"
            self.rotation.load.timeline.add("auto", f"{text} {clock}")

    @callback
    def _changed(self) -> None:
        self.schedule()
        self.update()
        r = self.rotation
        r.refresh()
        r.heater_list.request()
        if r.load is not None:
            r.load.request()
            r.load._notify()
        r.save_now()

    @callback
    def schedule(self) -> None:
        """Vekk styringen når pausen er over."""
        self.cancel()
        if self.until is not None:
            self._unsub = async_track_point_in_utc_time(
                self.rotation.hass, self._expired, self.until
            )

    @callback
    def cancel(self) -> None:
        """Stopp klokken (selve pausen er lagret)."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _expired(self, _now: datetime) -> None:
        self._unsub = None
        self.stop()

    # ------------------------------------------------------------------ ovnene

    @callback
    def update(self) -> None:
        """Hvilke ovner som holdes av akkurat nå."""
        r = self.rotation
        on = self.active and r.auto("heaters")
        for heater in r.heaters.values():
            heater.cooking_off = on and self._holds(heater)

    def _holds(self, heater: Heater) -> bool:
        ranking = self.rotation.heater_list
        if ranking.is_cold(heater):
            self.released.add(heater.entity_id)
        return heater.entity_id not in self.released and not ranking.priority(heater)

    # ------------------------------------------------------------------ lagring

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        if self.started is None or self.until is None:
            return {}
        return {
            "started": self.started.isoformat(),
            "until": self.until.isoformat(),
            "released": sorted(self.released),
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Pausen fortsetter etter omstart, hvis den ikke gikk ut imens."""
        data = data or {}
        started = dt_util.parse_datetime(str(data.get("started") or ""))
        until = dt_util.parse_datetime(str(data.get("until") or ""))
        if started is None or until is None or until <= dt_util.utcnow():
            return
        self.started, self.until = dt_util.as_utc(started), dt_util.as_utc(until)
        self.released = set(data.get("released") or [])
