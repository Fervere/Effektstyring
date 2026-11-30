"""Komfortplan for varmepumpe og nattsenking mens bilen lader.

Komfortplan: tre tidspunkter per dag med hver sin temperatur (som en vanlig
forvarmingsautomasjon).

Nattsenking: når bilen begynner å lade om natten, senkes temperaturen på de
valgte enhetene. Den settes tilbake når bilen har fått nok kWh, når bilen har
sluttet å lade i 10 minutter, eller senest på klokkeslettet «senest til».
Har noen endret temperaturen underveis, røres den ikke.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import (
    CONF_COMFORT,
    CONF_SETBACK_ENTITIES,
    OPT_CHEAP_START,
    OPT_COMFORT,
    OPT_COMFORT_TEMPS,
    OPT_COMFORT_TIMES,
    OPT_SETBACK,
    OPT_SETBACK_DEG,
    OPT_SETBACK_KWH,
    OPT_SETBACK_UNTIL,
)
from .controller import _number

if TYPE_CHECKING:
    from .load import LoadController

_LOGGER = logging.getLogger(__name__)

CHARGING_W = 1000
STOPPED_GRACE = 600  # s uten lading før temperaturen settes tilbake
NIGHT_SPLIT_HOUR = 12
MATCH_TOLERANCE = 0.3  # enheter runder settpunktet til sitt eget trinn


def parse_time(value: Any) -> time | None:
    """«05:00» eller «05:00:00» -> time."""
    try:
        parts = [int(x) for x in str(value).split(":")[:2]]
        return time(parts[0], parts[1] if len(parts) > 1 else 0)
    except ValueError, IndexError:
        return None


class ComfortController:
    """Tidsplan og nattsenking."""

    def __init__(self, load: LoadController) -> None:
        """Les oppsett."""
        self.load = load
        self.hass = load.hass
        data = load.entry.data
        self.entity: str | None = data.get(CONF_COMFORT)
        self.setback_entities: list[str] = list(data.get(CONF_SETBACK_ENTITIES) or [])
        self.active = False
        self.base: dict[str, float] = {}
        self.lowered: dict[str, float] = {}
        self.start_kwh = 0.0
        self.done_night: str | None = None
        self.ended_reason: str | None = None
        self._stopped_since: datetime | None = None
        self._unsubs: list[CALLBACK_TYPE] = []

    @property
    def configured(self) -> bool:
        """Noe å styre."""
        return bool(self.entity or self.setback_entities)

    def option(self, key: str) -> Any:
        """Innstilling."""
        return self.load.option(key)

    # ------------------------------------------------------------------ lagring

    def as_dict(self) -> dict[str, Any]:
        """Lagring."""
        return {
            "active": self.active,
            "base": self.base,
            "lowered": self.lowered,
            "start_kwh": self.start_kwh,
            "done_night": self.done_night,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Gjenopprett."""
        self.active = data.get("active", False)
        self.base = data.get("base", {})
        self.lowered = data.get("lowered", {})
        self.start_kwh = data.get("start_kwh", 0.0)
        self.done_night = data.get("done_night")

    # ------------------------------------------------------------------ plan

    def start(self) -> None:
        """Planlegg tidspunktene."""
        self.stop()
        if not self.entity:
            return
        for index, key in enumerate(OPT_COMFORT_TIMES):
            when = parse_time(self.option(key))
            if when is None:
                continue

            @callback
            def fire(now: datetime, index: int = index) -> None:
                self.hass.async_create_task(self._apply_point_locked(index))

            self._unsubs.append(
                async_track_time_change(
                    self.hass, fire, hour=when.hour, minute=when.minute, second=0
                )
            )

    def stop(self) -> None:
        """Fjern planlagte tidspunkter."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    def scheduled_temp(self, now: datetime | None = None) -> float | None:
        """Temperaturen planen sier nå."""
        local = dt_util.as_local(now or dt_util.utcnow())
        points = []
        for time_key, temp_key in zip(
            OPT_COMFORT_TIMES, OPT_COMFORT_TEMPS, strict=True
        ):
            when = parse_time(self.option(time_key))
            if when is not None:
                points.append((when, float(self.option(temp_key))))
        if not points:
            return None
        points.sort()
        current = points[-1][1]  # fra i går kveld
        for when, temp in points:
            if (local.hour, local.minute) >= (when.hour, when.minute):
                current = temp
        return current

    async def _apply_point_locked(self, index: int) -> None:
        async with self.load._lock:
            await self._apply_point(index)

    async def _apply_point(self, index: int) -> None:
        if not self.entity or not self.option(OPT_COMFORT):
            return
        temp = float(self.option(OPT_COMFORT_TEMPS[index]))
        if self.entity in self.lowered:
            deg = float(self.option(OPT_SETBACK_DEG))
            self.base[self.entity] = temp
            self.lowered[self.entity] = temp - deg
            temp -= deg
        await self._set_temp(self.entity, temp)
        self.load._event("comfort", entity=self.entity, temperature=temp)

    # ------------------------------------------------------------------ nattsenk

    def _night(self, now: datetime) -> str:
        local = dt_util.as_local(now)
        if local.hour < NIGHT_SPLIT_HOUR:
            local -= timedelta(days=1)
        return local.date().isoformat()

    def _in_window(self, now: datetime) -> bool:
        local = dt_util.as_local(now)
        start = int(self.load.option(OPT_CHEAP_START))
        until = parse_time(self.option(OPT_SETBACK_UNTIL)) or time(4, 30)
        minutes = local.hour * 60 + local.minute
        return minutes >= start * 60 or minutes < until.hour * 60 + until.minute

    async def async_step(self, now: datetime, car_w: float) -> None:
        """Kalles fra laststyringen."""
        targets = self.setback_entities
        if not targets:
            return
        if not self.active and self.lowered:
            # Rester fra en senking som ikke kunne settes tilbake ennå
            await self._restore_pending()
        charging = car_w > CHARGING_W
        if self.active:
            delivered = self.load.session_kwh - self.start_kwh
            if charging:
                self._stopped_since = None
            else:
                self._stopped_since = self._stopped_since or now
            reason = None
            if not self.option(OPT_SETBACK):
                reason = "disabled"
            elif delivered >= float(self.option(OPT_SETBACK_KWH)):
                reason = "enough_kwh"
            elif not self._in_window(now):
                reason = "time"
            elif (
                self._stopped_since is not None
                and (now - self._stopped_since).total_seconds() >= STOPPED_GRACE
            ):
                reason = "car_stopped"
            if reason:
                await self._end(reason)
            return
        if (
            self.option(OPT_SETBACK)
            and charging
            and self._in_window(now)
            and self.done_night != self._night(now)
        ):
            await self._begin(now)

    async def _begin(self, now: datetime) -> None:
        deg = float(self.option(OPT_SETBACK_DEG))
        self.active = True
        self.done_night = self._night(now)
        self.start_kwh = self.load.session_kwh
        self.base, self.lowered = {}, {}
        self._stopped_since = None
        for entity_id in self.setback_entities:
            current = self._current(entity_id)
            if current is None:
                continue
            self.base[entity_id] = current
            self.lowered[entity_id] = current - deg
            await self._set_temp(entity_id, current - deg)
        self.load._event("setback", active=True, entities=sorted(self.lowered))
        self.load._send(
            "🌙 Nattsenk",
            f"Bilen lader. Temperaturen er senket {deg:g}° til bilen har fått "
            f"{float(self.option(OPT_SETBACK_KWH)):g} kWh.",
            kind="comfort",
        )

    async def _end(self, reason: str) -> None:
        self.active = False
        self.ended_reason = reason
        restored = await self._restore_pending()
        self.load._event("setback", active=False, reason=reason, entities=restored)

    async def _restore_pending(self) -> list[str]:
        """Sett tilbake det som fortsatt er senket.

        Enheter som er av eller utilgjengelige (settpunktet skjules) prøves igjen
        senere. De slippes først når verdien er kjent og noen andre har endret den.
        """
        restored = []
        for entity_id, lowered in list(self.lowered.items()):
            current = self._current(entity_id)
            if current is None:
                continue
            if abs(current - lowered) <= MATCH_TOLERANCE:
                target = self.base.get(entity_id, lowered)
                if entity_id == self.entity and self.option(OPT_COMFORT):
                    target = self.scheduled_temp() or target
                await self._set_temp(entity_id, target)
                restored.append(entity_id)
            # Endret av noen andre underveis: la det være
            self.lowered.pop(entity_id, None)
            self.base.pop(entity_id, None)
        return restored

    async def async_cancel(self) -> None:
        """Sett tilbake straks (ved avslag eller omlasting av oppsett)."""
        if self.active:
            await self._end("disabled")
        elif self.lowered:
            await self._restore_pending()

    def _current(self, entity_id: str) -> float | None:
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        return _number(state.attributes.get(ATTR_TEMPERATURE))

    async def _set_temp(self, entity_id: str, temperature: float) -> None:
        try:
            await self.hass.services.async_call(
                "climate",
                "set_temperature",
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: round(temperature, 1)},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
            _LOGGER.warning(
                "Kunne ikke sette %s til %s: %s", entity_id, temperature, err
            )
