"""Komfortplan for varmepumpe og nattsenking mens bilen lader.

Komfortplan: tre tidspunkter per dag med hver sin temperatur (som en vanlig
forvarmingsautomasjon).

Nattsenking: når bilen begynner å lade om natten, senkes temperaturen på de
valgte enhetene. Den settes tilbake når bilen har fått nok kWh, når bilen har
sluttet å lade i 10 minutter, eller senest på klokkeslettet «senest til».
Har noen endret temperaturen underveis, røres den ikke.

Varsler: info når planen eller nattsenkingen stiller varmepumpen, info når noe
annet endrer settpunktet, og advarsel når rommet ikke blir varmt. Det siste er
nyttig for IR-styrte pumper: de gir ingen tilbakemelding og kan være av selv om
Home Assistant viser «varme».
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    State,
    callback,
)
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_COMFORT,
    CONF_SETBACK_ENTITIES,
    DOMAIN,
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
from .night_temp import parse_clock

if TYPE_CHECKING:
    from .load import LoadController

_LOGGER = logging.getLogger(__name__)

CHARGING_W = 1000
STOPPED_GRACE = 600  # s uten lading før temperaturen settes tilbake
NIGHT_SPLIT_HOUR = 12
MATCH_TOLERANCE = 0.3  # enheter runder settpunktet til sitt eget trinn
CHANGE_TOLERANCE = 0.5  # hele grader: 21,5 blir 22 på enheten
CHANGE_SETTLE = 10  # s ro før en endring meldes (flere trykk blir ett varsel)
# Varmer pumpen? Normal oppvarming 20 -> 23° tar rundt en halvtime
COLD_GAP = 0.5  # så mye under settpunktet er for kaldt
MIN_RISE = 0.4  # så mye skal rommet stige når pumpen varmer
RAISE_CHECK = timedelta(minutes=30)  # etter at planen har stilt pumpen
COLD_CHECK = timedelta(minutes=45)  # ellers
HEAT_STATES = ("heat", "heat_cool", "auto")


def _deg(value: float) -> str:
    """22.0 -> «22°», 21.5 -> «21,5°»."""
    return f"{value:g}".replace(".", ",") + "°"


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
        # Settpunktet vi sist ga varmepumpen, for å kjenne igjen andres endringer
        self.expected: float | None = None
        self._own_context: str | None = None
        self._change_from: float | None = None
        self._change_unsub: CALLBACK_TYPE | None = None
        self._raise: tuple[datetime, float] | None = None  # når, romtemperatur
        self._cold_since: datetime | None = None
        self._cold_warned = False
        self._missed = False  # et tidspunkt falt under brannalarmen
        self._lowest: float | None = None  # laveste romtemperatur etter advarselen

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
            "expected": self.expected,
            "cold_warned": self._cold_warned,
            "lowest": self._lowest,
            "missed": self._missed,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Gjenopprett."""
        self.active = data.get("active", False)
        self.base = data.get("base", {})
        self.lowered = data.get("lowered", {})
        self.start_kwh = data.get("start_kwh", 0.0)
        self.done_night = data.get("done_night")
        self.expected = _number(data.get("expected"))
        self._cold_warned = bool(data.get("cold_warned", False))
        self._lowest = _number(data.get("lowest"))
        self._missed = bool(data.get("missed", False))

    # ------------------------------------------------------------------ plan

    def start(self) -> None:
        """Planlegg tidspunktene."""
        self.stop()
        if not self.entity:
            return
        for index, key in enumerate(OPT_COMFORT_TIMES):
            when = parse_clock(self.option(key))
            if when is None:
                continue

            @callback
            def fire(now: datetime, index: int = index) -> None:
                self.load.entry.async_create_background_task(
                    self.hass, self._apply_point_locked(index), f"{DOMAIN} komfort"
                )

            self._unsubs.append(
                async_track_time_change(
                    self.hass, fire, hour=when.hour, minute=when.minute, second=0
                )
            )
        self._unsubs.append(
            async_track_state_change_event(self.hass, self.entity, self._changed)
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._check_heating, timedelta(minutes=1)
            )
        )

    def stop(self) -> None:
        """Fjern planlagte tidspunkter."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._change_unsub:
            self._change_unsub()
            self._change_unsub = None

    def scheduled_temp(self, now: datetime | None = None) -> float | None:
        """Temperaturen planen sier nå."""
        local = dt_util.as_local(now or dt_util.utcnow())
        points = []
        for time_key, temp_key in zip(
            OPT_COMFORT_TIMES, OPT_COMFORT_TEMPS, strict=True
        ):
            when = parse_clock(self.option(time_key))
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

    async def async_fire_restore(self) -> None:
        """Etter brannalarmen: temperaturen fra et tidspunkt som falt under den."""
        if not self._missed or self.load.rotation.fire:
            return
        self._missed = False
        hot = {e for e, _temp in self.load.rotation.hot_rooms()}
        temp = self.scheduled_temp()
        if temp is not None and self.entity not in hot:
            await self._apply_temp(temp)

    async def _apply_point(self, index: int) -> None:
        await self._apply_temp(float(self.option(OPT_COMFORT_TEMPS[index])))

    async def _apply_temp(self, temp: float) -> None:
        if not self.entity or not self.option(OPT_COMFORT):
            return
        away = self.load.rotation.vacation.applied.get(self.entity)
        if away is not None:
            # Ferien har senket den: dette gjelder når dere kommer hjem
            away["setpoint"] = temp
            self.expected = temp
            self.load.rotation._save()
            return
        if self.load.rotation.fire:
            # Et nytt settpunkt kan starte pumpen igjen: vent til alarmen er over
            self._missed = True
            self.load._save(urgent=True)
            return
        if self.entity in self.lowered:
            deg = float(self.option(OPT_SETBACK_DEG))
            self.base[self.entity] = temp
            self.lowered[self.entity] = temp - deg
            temp -= deg
        before = self._current(self.entity)
        sent = await self._set_temp(self.entity, temp)
        self.load._event("comfort", entity=self.entity, temperature=temp)
        if sent:
            self._tell_set("Komfortplanen", before, temp)
            self._watch_raise()

    # ------------------------------------------------------------------ nattsenk

    def _night(self, now: datetime) -> str:
        local = dt_util.as_local(now)
        if local.hour < NIGHT_SPLIT_HOUR:
            local -= timedelta(days=1)
        return local.date().isoformat()

    def _in_window(self, now: datetime) -> bool:
        local = dt_util.as_local(now)
        start = int(self.load.option(OPT_CHEAP_START))
        until = parse_clock(self.option(OPT_SETBACK_UNTIL)) or time(4, 30)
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
        away = self.load.rotation.vacation.applied
        targets = [e for e in self.setback_entities if e not in away]
        if not targets:
            return  # ferien har alt senket dem
        deg = float(self.option(OPT_SETBACK_DEG))
        self.active = True
        self.done_night = self._night(now)
        self.start_kwh = self.load.session_kwh
        self.base, self.lowered = {}, {}
        self._stopped_since = None
        for entity_id in targets:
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
            priority="info",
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
        restored: list[str] = []
        if self.load.rotation.fire:
            return restored  # står som senket, og settes tilbake etter alarmen
        for entity_id, lowered in list(self.lowered.items()):
            current = self._current(entity_id)
            if current is None:
                continue
            if abs(current - lowered) <= MATCH_TOLERANCE:
                target = self.base.get(entity_id, lowered)
                if entity_id == self.entity and self.option(OPT_COMFORT):
                    target = self.scheduled_temp() or target
                if await self._set_temp(entity_id, target) and entity_id == self.entity:
                    self._tell_set("Nattsenk er slutt. Effektstyring", current, target)
                    self._watch_raise()
                restored.append(entity_id)
            # Endret av noen andre underveis: la det være
            self.lowered.pop(entity_id, None)
            self.base.pop(entity_id, None)
        return restored

    def release(self, entity_id: str) -> None:
        """Ferien overtar enheten: nattsenk skal ikke sette den tilbake."""
        self.lowered.pop(entity_id, None)
        self.base.pop(entity_id, None)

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

    # ------------------------------------------------------------------ varsler

    def _room(self) -> float | None:
        """Romtemperaturen varmepumpen melder."""
        state = self.hass.states.get(self.entity) if self.entity else None
        if state is None:
            return None
        return _number(state.attributes.get("current_temperature"))

    def _tell_set(self, source: str, before: float | None, temp: float) -> None:
        """Info: Effektstyring har stilt varmepumpen."""
        if before is not None and abs(before - temp) < 0.05:
            return  # samme settpunkt som før
        name = self.load.name(self.entity)
        text = f"{source} endret temperaturen"
        if before is not None:
            text += f" fra {_deg(before)}"
        text += f" til {_deg(temp)}."
        if (room := self._room()) is not None:
            text += f" Det er {_deg(room)} i rommet."
        state = self.hass.states.get(self.entity)
        if state is not None and state.state == "off":
            text += " Den er slått av i Home Assistant."
        self.load._send(
            f"🌡️ {name} satt til {_deg(temp)}",
            text,
            priority="info",
            kind="setpoint",
            speak=False,
        )

    def _own_change(self, state: State, temp: float) -> bool:
        """Er settpunktet det Effektstyring selv har satt?"""
        if state.context.id == self._own_context:
            return True
        planned = self.expected
        if planned is None:
            planned = self.scheduled_temp()
        return planned is None or abs(temp - planned) <= CHANGE_TOLERANCE

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        """Settpunktet er endret: vent til det er ro, og meld fra hvis det ikke var oss."""
        old, new = event.data["old_state"], event.data["new_state"]
        if old is None or new is None:
            return
        before = _number(old.attributes.get(ATTR_TEMPERATURE))
        after = _number(new.attributes.get(ATTR_TEMPERATURE))
        if before is None or after is None or before == after:
            return
        if self._change_unsub:
            self._change_unsub()
            self._change_unsub = None
        else:
            self._change_from = before
        if self._own_change(new, after):
            self._change_from = None
            return
        context = new.context

        @callback
        def settled(_now: datetime) -> None:
            self._change_unsub = None
            start, self._change_from = self._change_from, None
            self._tell_other(start, after, context)

        self._change_unsub = async_call_later(self.hass, CHANGE_SETTLE, settled)

    def _tell_other(self, before: float | None, temp: float, context: Context) -> None:
        """Info: noe annet enn Effektstyring har stilt varmepumpen."""
        if not self.option(OPT_COMFORT) or before is None or before == temp:
            return
        vacation = self.load.rotation.vacation
        if vacation.active(dt_util.utcnow()) is not None:
            return  # ferien stiller termostatene selv
        if context.user_id:
            who = "manuelt"
        elif context.parent_id:
            who = "av en automasjon"
        else:
            who = "av noe annet enn Effektstyring"
        text = f"Endret {who} fra {_deg(before)} til {_deg(temp)}."
        if (planned := self.scheduled_temp()) is not None:
            text += f" Komfortplanen sier {_deg(planned)} nå, og setter temperaturen igjen ved neste tidspunkt."
        self.load._send(
            f"🌡️ {self.load.name(self.entity)} endret utenom Effektstyring",
            text,
            priority="info",
            kind="setpoint",
            speak=False,
        )

    def _watch_raise(self) -> None:
        """Planen har stilt pumpen: se om rommet blir varmere."""
        room = self._room()
        self._raise = None if room is None else (dt_util.utcnow(), room)

    @callback
    def _check_heating(self, _now: datetime) -> None:
        """Advarsel når rommet er for kaldt og ikke blir varmere."""
        if self.load.rotation.fire:
            self._raise = self._cold_since = None  # slått av med vilje
            return
        now = dt_util.utcnow()
        state = self.hass.states.get(self.entity) if self.entity else None
        room = self._room()
        target = self._current(self.entity) if self.entity else None
        if (
            state is None
            or state.state not in HEAT_STATES
            or room is None
            or target is None
            or not self.option(OPT_COMFORT)
        ):
            self._raise = self._cold_since = self._lowest = None
            self._cold_warned = False
            return
        cold = round(target - room, 2) >= COLD_GAP
        if self._cold_warned:
            self._lowest = room if self._lowest is None else min(self._lowest, room)
            if round(room - self._lowest, 2) >= MIN_RISE:
                self._cold_warned = False
                self._cold_since = now if cold else None
                self._raise = None
                self.load._send(
                    f"✅ {self.load.name(self.entity)} varmer igjen",
                    f"Det er {_deg(room)} i rommet, og settpunktet er {_deg(target)}.",
                    priority="info",
                    kind="noheat",
                    resolves=True,
                    speak=False,
                )
            elif not cold:
                self._cold_warned = False  # settpunktet er senket: ikke noe problem nå
                self._raise = self._cold_since = None
            return
        if not cold:
            self._raise = self._cold_since = None
            return
        self._cold_since = self._cold_since or now
        slow = now - self._cold_since >= COLD_CHECK
        if self._raise is not None and now - self._raise[0] >= RAISE_CHECK:
            slow = slow or round(room - self._raise[1], 2) < MIN_RISE
            self._raise = None
        if not slow:
            return
        self._cold_warned = True
        self._lowest = room
        self.load._send(
            f"⚠️ {self.load.name(self.entity)} varmer ikke",
            f"Settpunktet er {_deg(target)}, men det er {_deg(room)} i rommet. "
            "Sjekk om varmepumpen er av. Styres den med IR, kan den være av selv om "
            "Home Assistant viser at den varmer.",
            priority="advarsel",
            kind="noheat",
            speak=False,
        )

    async def _set_temp(self, entity_id: str, temperature: float) -> bool:
        """Sett temperaturen. False når kallet feilet."""
        context = Context()
        previous = self.expected
        if entity_id == self.entity:
            self._own_context = context.id
            self.expected = round(temperature, 1)
        try:
            await self.hass.services.async_call(
                "climate",
                "set_temperature",
                {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: round(temperature, 1)},
                blocking=True,
                context=context,
            )
        except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
            _LOGGER.warning(
                "Kunne ikke sette %s til %s: %s", entity_id, temperature, err
            )
            if entity_id == self.entity:
                self.expected = previous
            return False
        return True
