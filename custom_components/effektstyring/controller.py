"""Rotasjonslogikk, målinger og avvik for Effektstyring."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_HOMEASSISTANT_STOP,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfPower,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_BLOCKERS,
    CONF_GROUP_A,
    CONF_GROUP_B,
    CONF_HEATER_POWER,
    CONF_HOUSE_POWER,
    CONF_POWER_A,
    CONF_POWER_B,
    DEFAULTS,
    DOMAIN,
    EVENT_DEVIATION,
    EVENT_ROTATED,
    GROUPS,
    OPT_ALARM_DELAY,
    OPT_COLD_LIMIT,
    OPT_HEATER_MODE,
    OPT_HEATER_RATED,
    OPT_HOUR_LIMIT,
    OPT_INTERVAL,
    OPT_PAUSE,
    OPT_WARM_LIMIT,
    VERIFY_DELAY,
)
from .heaterlist import HeaterList

_LOGGER = logging.getLogger(__name__)

_MISSING = (STATE_UNAVAILABLE, STATE_UNKNOWN)
# Lengste tidsrom vi regner energi over uten ny kontroll (tick går hvert minutt)
_MAX_GAP = 300
_STORE_VERSION = 1


def find_power_sensor(hass: HomeAssistant, heater: str) -> str | None:
    """Effektsensoren på samme enhet som ovnen."""
    registry = er.async_get(hass)
    entry = registry.async_get(heater)
    if entry is None or entry.device_id is None:
        return None
    for item in er.async_entries_for_device(registry, entry.device_id):
        if (
            item.domain == "sensor"
            and (item.device_class or item.original_device_class)
            == SensorDeviceClass.POWER
        ):
            return item.entity_id
    return None


def other_group(group: str) -> str:
    """Returner den andre gruppen."""
    return "b" if group == "a" else "a"


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except TypeError, ValueError:
        return None
    return result if result == result and abs(result) != float("inf") else None


@dataclass
class Heater:
    """Måledata for én ovn."""

    entity_id: str
    group: str
    temperature: float | None = None
    setpoint: float | None = None
    deviation: float | None = None
    kind: str | None = None  # "cold" eller "warm" så lenge grensen er brutt
    since: datetime | None = None
    alarm: bool = False
    available: bool = False
    power_source: str | None = None
    power: float | None = None  # W nå
    learned_power: float | None = None  # høyeste målte effekt
    manual_power: float | None = None  # merkeeffekt satt av brukeren
    on_today: int = 0  # ganger slått på i dag
    extra_today: int = 0  # ganger slått på som ekstra/av listen i dag

    @property
    def max_power(self) -> float | None:
        """Merkeeffekt: satt av brukeren, ellers lært fra effektsensoren."""
        return self.manual_power or self.learned_power

    @max_power.setter
    def max_power(self, value: float | None) -> None:
        self.learned_power = value


class HourMeter:
    """Energi brukt i inneværende klokketime."""

    def __init__(self) -> None:
        """Start tom måler."""
        self.hour_start: datetime | None = None
        self.energy = 0.0  # kWh
        self.estimated = False
        self._until: datetime | None = None
        self._power: float | None = None
        # (timestart, kWh, delvis estimert) for siste hele time
        self.completed: tuple[datetime, float, bool] | None = None

    def update(self, now: datetime, power: float | None) -> None:
        """Legg til forbruk frem til nå og husk ny effekt (W)."""
        hour_start = now.replace(minute=0, second=0, microsecond=0)
        value = self._power if self._power is not None else power
        if hour_start != self.hour_start:
            previous = self.hour_start
            if previous is not None and hour_start - previous == timedelta(hours=1):
                # Fullfør forrige time med effekten frem til timeskiftet
                if value is not None and self._until is not None:
                    seconds = max((hour_start - self._until).total_seconds(), 0)
                    self.energy += value * seconds / 3_600_000
                self.completed = (previous, self.energy, self.estimated)
            self.hour_start = hour_start
            self.energy = 0.0
            self.estimated = False
            self._until = hour_start

        if value is not None and self._until is not None:
            seconds = max((now - self._until).total_seconds(), 0)
            if self._power is None and seconds > 120:
                # Hull i målingen (f.eks. omstart): fylles med første nye verdi
                self.estimated = True
            self.energy += value * seconds / 3_600_000
            self._until = now
        self._power = power

    def projected(self, now: datetime) -> float | None:
        """Estimert kWh ved timens slutt med dagens effekt."""
        if self.hour_start is None or self._power is None:
            return None
        end = self.hour_start + timedelta(hours=1)
        remaining = max((end - now).total_seconds(), 0)
        return self.energy + self._power * remaining / 3_600_000

    def as_dict(self) -> dict[str, Any]:
        """Data for lagring."""
        return {
            "hour_start": self.hour_start.isoformat() if self.hour_start else None,
            "until": self._until.isoformat() if self._until else None,
            "energy": self.energy,
            "estimated": self.estimated,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Gjenopprett etter omstart."""
        if not data.get("hour_start") or not data.get("until"):
            return
        self.hour_start = dt_util.parse_datetime(data["hour_start"])
        self._until = dt_util.parse_datetime(data["until"])
        self.energy = data.get("energy", 0.0)
        self.estimated = data.get("estimated", False)


class RotationController:
    """Styrer én rotasjon (ett config entry)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Sett opp tilstand."""
        self.hass = hass
        self.entry = entry
        self.data = dict(entry.data)
        self.groups: dict[str, list[str]] = {
            "a": list(entry.data[CONF_GROUP_A]),
            "b": list(entry.data[CONF_GROUP_B]),
        }
        self.power_sources: dict[str, list[str]] = {
            "a": list(entry.data.get(CONF_POWER_A) or []),
            "b": list(entry.data.get(CONF_POWER_B) or []),
        }
        self.house_source: str | None = entry.data.get(CONF_HOUSE_POWER)
        self.blockers: list[str] = list(entry.data.get(CONF_BLOCKERS) or [])
        self.heaters: dict[str, Heater] = {
            entity_id: Heater(entity_id, group)
            for group, members in self.groups.items()
            for entity_id in members
        }
        configured = entry.data.get(CONF_HEATER_POWER) or {}
        for heater in self.heaters.values():
            heater.power_source = configured.get(heater.entity_id) or find_power_sensor(
                hass, heater.entity_id
            )
        # Uten gruppesensor: summen av ovnenes egne effektsensorer
        for group, members in self.groups.items():
            if not self.power_sources[group]:
                self.power_sources[group] = [
                    s for e in members if (s := self.heaters[e].power_source)
                ]
        # Ovner fra hvilende gruppe som behovsstyringen har slått på
        self.extras: set[str] = set()

        self.active_group = "a"
        self.enabled = True
        self.rotating = False
        # Gruppen som slås på under et pågående bytte
        self.switch_target: str | None = None
        self.last_rotation: datetime | None = None
        self.next_rotation: datetime | None = None
        self.rotations_today = 0
        self.energy_today = {"a": 0.0, "b": 0.0}
        self.runtime_today = {"a": 0.0, "b": 0.0}  # sekunder
        self.command_failures: list[str] = []
        self.hour = HourMeter()
        # Laststyringen (load.LoadController) settes av __init__.py
        self.load: Any = None
        # Behovsstyringen (demand.DemandController) settes av __init__.py
        self.demand: Any = None
        # Listestyring: ovnene i én liste etter avvik
        self.heater_list = HeaterList(self)

        self._day = dt_util.now().date().isoformat()
        self._last_sample: datetime | None = None
        self._last_power: dict[str, float | None] = {"a": None, "b": None}
        self._last_on = {"a": False, "b": False}
        self._store: Store[dict[str, Any]] = Store(
            hass, _STORE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._lock = asyncio.Lock()
        self._stopping = asyncio.Event()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._unsub_schedule: CALLBACK_TYPE | None = None
        self._unsub_verify: CALLBACK_TYPE | None = None

    # ------------------------------------------------------------------ oppsett

    def option(self, key: str) -> Any:
        """Hent innstilling med standardverdi."""
        return self.entry.options.get(key, DEFAULTS[key])

    @property
    def list_mode(self) -> bool:
        """Ovnene styres som én liste (valgt, eller gruppe B er tom)."""
        return self.option(OPT_HEATER_MODE) == "list" or not self.groups["b"]

    def should_be_on(self, entity_id: str) -> bool:
        """Om styringen vil ha ovnen på nå."""
        heater = self.heaters.get(entity_id)
        if heater is None:
            return False
        if self.list_mode:
            return self.heater_list.is_on(entity_id)
        group_on = self.switch_target or self.active_group
        return heater.group == group_on or entity_id in self.extras

    async def async_start(self) -> None:
        """Gjenopprett lagret tilstand og start lyttere."""
        stored = await self._store.async_load()
        if stored:
            self._restore(stored)
        else:
            self.active_group = self._guess_active_group()

        watched = {*self.heaters, *self.blockers}
        watched.update(h.power_source for h in self.heaters.values() if h.power_source)
        watched.update(self.power_sources["a"], self.power_sources["b"])
        if self.house_source:
            watched.add(self.house_source)
        self._unsubs.append(
            async_track_state_change_event(self.hass, list(watched), self._handle_state)
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._handle_tick, timedelta(seconds=60)
            )
        )
        self._unsubs.append(
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._handle_stop)
        )
        self._was_list = self.list_mode
        self.apply_rated()
        self._schedule()
        self.refresh()

    async def _handle_stop(self, _event: Event) -> None:
        """Lagre ved omstart av Home Assistant."""
        await self._store.async_save(self._as_dict())

    async def async_stop(self) -> None:
        """Fullfør et pågående bytte, stopp lyttere og lagre."""
        self._stopping.set()
        async with self._lock:
            pass
        for unsub in (*self._unsubs, self._unsub_schedule, self._unsub_verify):
            if unsub:
                unsub()
        self._unsubs.clear()
        self._unsub_schedule = self._unsub_verify = None
        await self._store.async_save(self._as_dict())

    async def async_remove_storage(self) -> None:
        """Slett lagrede data."""
        await self._store.async_remove()

    def _restore(self, data: dict[str, Any]) -> None:
        if data.get("active_group") in GROUPS:
            self.active_group = data["active_group"]
        self.enabled = data.get("enabled", True)
        if data.get("last_rotation"):
            self.last_rotation = dt_util.parse_datetime(data["last_rotation"])
        if data.get("day") == self._day:
            self.rotations_today = data.get("rotations_today", 0)
            self.energy_today.update(data.get("energy_today", {}))
            self.runtime_today.update(data.get("runtime_today", {}))
            for entity_id, (on, extra) in data.get("switches_today", {}).items():
                if entity_id in self.heaters:
                    self.heaters[entity_id].on_today = on
                    self.heaters[entity_id].extra_today = extra
        for entity_id, setpoint in data.get("setpoints", {}).items():
            if entity_id in self.heaters:
                self.heaters[entity_id].setpoint = setpoint
        for entity_id, value in data.get("max_power", {}).items():
            if entity_id in self.heaters:
                self.heaters[entity_id].learned_power = value
        self.extras = {
            e
            for e in data.get("extras", [])
            if e in self.heaters and self.heaters[e].group != self.active_group
        }
        self.hour.restore(data.get("hour", {}))

    def _as_dict(self) -> dict[str, Any]:
        return {
            "active_group": self.active_group,
            "enabled": self.enabled,
            "last_rotation": self.last_rotation.isoformat()
            if self.last_rotation
            else None,
            "day": self._day,
            "rotations_today": self.rotations_today,
            "switches_today": {
                h.entity_id: [h.on_today, h.extra_today] for h in self.heaters.values()
            },
            "energy_today": self.energy_today,
            "runtime_today": self.runtime_today,
            "setpoints": {
                h.entity_id: h.setpoint
                for h in self.heaters.values()
                if h.setpoint is not None
            },
            "hour": self.hour.as_dict(),
            "max_power": {
                h.entity_id: h.learned_power
                for h in self.heaters.values()
                if h.learned_power is not None
            },
            "extras": sorted(self.extras),
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._as_dict, 10)

    def _guess_active_group(self) -> str:
        """Første oppstart: velg gruppen som faktisk står på."""
        if self._group_is_on("b") and not self._group_is_on("a"):
            return "b"
        return "a"

    # ------------------------------------------------------------------ lyttere

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Registrer en entitet som vil ha oppdateringer."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def _handle_state(self, event: Event) -> None:
        self.refresh()
        old, new = event.data.get("old_state"), event.data.get("new_state")
        heater = self.heaters.get(event.data["entity_id"])
        if (
            heater is not None
            and old is not None
            and new is not None
            and old.state == STATE_OFF
            and new.state not in (STATE_OFF, *_MISSING)
        ):
            heater.on_today += 1
        # Bare en reell av->på->av teller, ikke at sperren blir utilgjengelig
        if (
            event.data["entity_id"] in self.blockers
            and old is not None
            and old.state == STATE_ON
            and new is not None
            and new.state == STATE_OFF
            and self.enabled
            and not self.active_blockers
        ):
            self.hass.async_create_task(self._async_restore_rotation())

    @callback
    def _handle_tick(self, now: datetime) -> None:
        self.refresh()
        if self.list_mode:
            self.heater_list.request()
        elif self.demand is not None:
            self.demand.request()
        # Sjelden nok til å skåne SD-kort
        if now.minute % 5 == 0:
            self._save()

    @callback
    def refresh(self) -> None:
        """Oppdater alle beregninger."""
        now = dt_util.utcnow()
        self._sample(now)
        for heater in self.heaters.values():
            self._update_heater(heater, now)
        self._notify()

    # ------------------------------------------------------------------ målinger

    def _power_of(self, entity_id: str) -> float | None:
        """Effekt i watt fra en sensor."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state in _MISSING:
            return None
        value = _number(state.state)
        if value is None:
            return None
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, UnitOfPower.WATT)
        if unit not in PowerConverter.VALID_UNITS:
            return None
        return PowerConverter.convert(value, unit, UnitOfPower.WATT)

    def group_power(self, group: str) -> float | None:
        """Sum effekt (W) for en gruppe."""
        values = [self._power_of(e) for e in self.power_sources[group]]
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    def missing_power_sources(self, group: str) -> list[str]:
        """Effektsensorer uten gyldig verdi."""
        return [e for e in self.power_sources[group] if self._power_of(e) is None]

    @property
    def house_power(self) -> float | None:
        """Husets totale effekt (W)."""
        return self._power_of(self.house_source) if self.house_source else None

    @property
    def heater_power(self) -> float | None:
        """Sum effekt for begge grupper."""
        known = [p for g in GROUPS if (p := self.group_power(g)) is not None]
        return sum(known) if known else None

    @property
    def hour_energy(self) -> float | None:
        """kWh så langt i inneværende time."""
        return self.hour.energy if self.hour.hour_start else None

    @property
    def hour_projected(self) -> float | None:
        """Estimert kWh ved timens slutt."""
        return self.hour.projected(dt_util.utcnow())

    @property
    def peak_risk(self) -> bool | None:
        """Sann når timen ser ut til å passere grensen."""
        limit = float(self.option(OPT_HOUR_LIMIT))
        projected = self.hour_projected
        if limit <= 0 or projected is None:
            return None
        return projected > limit

    def _group_is_on(self, group: str) -> bool:
        return any(
            (state := self.hass.states.get(entity_id)) is not None
            and state.state not in (STATE_OFF, *_MISSING)
            for entity_id in self.groups[group]
        )

    def _close_day(self) -> None:
        """Døgnet er over: av/på-tellingen går inn i ukestatistikken."""
        stats = self.load.stats if self.load is not None else None
        for heater in self.heaters.values():
            if stats is not None:
                stats.heater_day(heater.entity_id, heater.on_today, heater.extra_today)
            heater.on_today = heater.extra_today = 0

    def note_switch(self, entity_id: str, on: bool, text: str, kind: str) -> None:
        """Styringen slo en ovn på eller av: tell og skriv i tidslinjen."""
        heater = self.heaters.get(entity_id)
        if heater is not None and on:
            heater.extra_today += 1
        if self.load is not None:
            self.load.timeline.add(kind, text, entity_id=entity_id)

    def apply_rated(self) -> None:
        """Merkeeffekt satt av brukeren (0 = lær fra sensoren)."""
        rated = self.option(OPT_HEATER_RATED) or {}
        for entity_id, heater in self.heaters.items():
            value = _number(rated.get(entity_id))
            heater.manual_power = value if value and value > 0 else None

    def _sample(self, now: datetime) -> None:
        """Summer energi og driftstid siden forrige kontroll."""
        today = dt_util.now().date().isoformat()
        if today != self._day:
            self._close_day()
            self._day = today
            self.rotations_today = 0
            self.energy_today = {"a": 0.0, "b": 0.0}
            self.runtime_today = {"a": 0.0, "b": 0.0}
            self._last_sample = dt_util.as_utc(dt_util.start_of_local_day())

        if self._last_sample is not None:
            seconds = (now - self._last_sample).total_seconds()
            if 0 < seconds <= _MAX_GAP:
                for group in GROUPS:
                    if (power := self._last_power[group]) is not None:
                        self.energy_today[group] += power * seconds / 3_600_000
                    if self._last_on[group]:
                        self.runtime_today[group] += seconds
        self._last_sample = now
        for group in GROUPS:
            self._last_power[group] = self.group_power(group)
            self._last_on[group] = self._group_is_on(group)
        if self.house_source:
            self.hour.update(now, self.house_power)

    # ------------------------------------------------------------------ avvik

    def _update_heater(self, heater: Heater, now: datetime) -> None:
        state = self.hass.states.get(heater.entity_id)
        heater.available = state is not None and state.state not in _MISSING
        if not heater.available:
            heater.temperature = heater.deviation = None
        else:
            heater.temperature = _number(state.attributes.get("current_temperature"))
            setpoint = _number(state.attributes.get("temperature"))
            if setpoint is None:
                setpoint = _number(state.attributes.get("target_temp_low"))
            # Noen ovner skjuler settpunktet når de er av: behold siste kjente
            if setpoint is not None:
                heater.setpoint = setpoint
            heater.deviation = (
                round(heater.temperature - heater.setpoint, 2)
                if heater.temperature is not None and heater.setpoint is not None
                else None
            )
        if heater.power_source:
            heater.power = self._power_of(heater.power_source)
            # Merkeeffekten læres: høyeste effekt ovnen har trukket
            # Enkeltstående topper (feilmåling, W/kW) skal ikke låse en for høy verdi
            if (
                heater.power is not None
                and heater.power > (heater.learned_power or 0)
                and (
                    heater.learned_power is None
                    or heater.power <= heater.learned_power * 1.5
                )
            ):
                heater.learned_power = round(heater.power)

        cold = float(self.option(OPT_COLD_LIMIT))
        warm = float(self.option(OPT_WARM_LIMIT))
        kind = None
        if heater.deviation is not None:
            if cold > 0 and heater.deviation <= -cold:
                kind = "cold"
            elif warm > 0 and heater.deviation >= warm:
                kind = "warm"

        if kind != heater.kind:
            heater.kind = kind
            heater.since = now if kind else None
            self._set_alarm(heater, False)
        if kind and heater.since is not None:
            delay = timedelta(minutes=float(self.option(OPT_ALARM_DELAY)))
            self._set_alarm(heater, now - heater.since >= delay)

    def _set_alarm(self, heater: Heater, active: bool) -> None:
        if heater.alarm == active:
            return
        heater.alarm = active
        self.hass.bus.async_fire(
            EVENT_DEVIATION,
            {
                "config_entry_id": self.entry.entry_id,
                "entity_id": heater.entity_id,
                "active": active,
                "type": heater.kind,
                "temperature": heater.temperature,
                "setpoint": heater.setpoint,
                "deviation": heater.deviation,
            },
        )

    @property
    def alarms(self) -> list[Heater]:
        """Ovner med aktivt avvik."""
        return [h for h in self.heaters.values() if h.alarm]

    @property
    def unavailable_heaters(self) -> list[str]:
        """Ovner uten kontakt."""
        return [h.entity_id for h in self.heaters.values() if not h.available]

    def group_average(self, group: str, field: str) -> float | None:
        """Snitt av temperatur eller avvik i en gruppe."""
        values = [
            v
            for h in self.heaters.values()
            if h.group == group and (v := getattr(h, field)) is not None
        ]
        return round(sum(values) / len(values), 2) if values else None

    # ------------------------------------------------------------------ styring

    @property
    def active_blockers(self) -> list[str]:
        """Sperrer som står på."""
        return [e for e in self.blockers if self.hass.states.is_state(e, STATE_ON)]

    @property
    def status(self) -> str:
        """Overordnet status."""
        if self.rotating:
            return "switching"
        if not self.enabled:
            return "disabled"
        if self.active_blockers:
            return "blocked"
        return "running"

    @callback
    def _schedule(self) -> None:
        """Planlegg bytter på faste klokkeslett (som time_pattern)."""
        if self._unsub_schedule:
            self._unsub_schedule()
            self._unsub_schedule = None
        self.next_rotation = None
        if not self.enabled or self.list_mode:
            return
        interval = int(self.option(OPT_INTERVAL))
        self._unsub_schedule = async_track_time_change(
            self.hass,
            self._handle_schedule,
            minute=list(range(0, 60, interval)),
            second=0,
        )
        self._set_next_rotation()

    def _set_next_rotation(self) -> None:
        if not self.enabled or self.list_mode:
            self.next_rotation = None
            return
        interval = int(self.option(OPT_INTERVAL))
        now = dt_util.utcnow().replace(second=0, microsecond=0)
        self.next_rotation = now + timedelta(minutes=interval - now.minute % interval)

    async def _handle_schedule(self, now: datetime) -> None:
        self._set_next_rotation()
        if self._lock.locked() or self.active_blockers:
            self._notify()
            return
        await self.async_switch_to(other_group(self.active_group), source="schedule")

    async def async_switch_to(self, target: str, source: str = "manual") -> bool:
        """Slå av den andre gruppen, vent, og slå på målgruppen."""
        if self.active_blockers:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="blocked",
                translation_placeholders={"entities": ", ".join(self.active_blockers)},
            )
        if self._lock.locked():
            return False
        if self.list_mode:
            # Ingen grupper å bytte mellom: vurder listen på nytt
            self.heater_list.request()
            return False

        async with self._lock:
            self.rotating = True
            self.switch_target = target
            self.command_failures = []
            if self._unsub_verify:
                self._unsub_verify()
                self._unsub_verify = None
            self._notify()
            try:
                source_group = other_group(target)
                failed = await self._command(source_group, SERVICE_TURN_OFF)
                await self._pause()
                # Myk innkobling: ikke samtidig med en bereder som nettopp startet
                if self.load is not None and (wait := self.load.stagger_wait()):
                    await self._pause(wait)
                # Sperren kan ha slått inn under pausen
                if self.active_blockers:
                    _LOGGER.info("Bytte avbrutt: sperre aktivert under pausen")
                    return False
                failed += await self._command(target, SERVICE_TURN_ON)
                if self.load is not None:
                    self.load.note_switch_on()
                self.active_group = target
                self.extras.clear()
                self.last_rotation = dt_util.utcnow()
                if self.load is not None:
                    self.load.timeline.add(
                        "rotation", f"Gruppe {target.upper()} på", source=source
                    )
                self.rotations_today += 1
                self.command_failures = failed
                self._unsub_verify = async_call_later(
                    self.hass, VERIFY_DELAY, self._verify
                )
                self.hass.bus.async_fire(
                    EVENT_ROTATED,
                    {
                        "config_entry_id": self.entry.entry_id,
                        "active_group": target,
                        "source": source,
                        "failed": failed,
                    },
                )
            finally:
                self.rotating = False
                self.switch_target = None
                self.refresh()
                self._save()
        return True

    async def _pause(self, seconds: float | None = None) -> None:
        """Vent mellom av og på. Avsluttes tidlig ved omlasting."""
        if seconds is None:
            seconds = float(self.option(OPT_PAUSE))
        try:
            async with asyncio.timeout(seconds):
                await self._stopping.wait()
        except TimeoutError:
            pass

    async def _command(self, group: str, service: str) -> list[str]:
        """Send kommando til hver ovn i gruppen. En feil stopper ikke de andre."""
        members = self.groups[group]
        if service == SERVICE_TURN_ON and self.load is not None:
            # Ovner som laststyringen holder ute, blir stående av
            blocked = self.load.blocked_entities
            members = [e for e in members if e not in blocked]
        return await self.async_command(members, service)

    async def async_command(self, entity_ids: list[str], service: str) -> list[str]:
        """Send kommando til ovnene. Gir de som feilet."""

        async def send(entity_id: str) -> str | None:
            state = self.hass.states.get(entity_id)
            if state is None or state.state == STATE_UNAVAILABLE:
                return entity_id
            try:
                async with asyncio.timeout(30):
                    await self.hass.services.async_call(
                        "climate",
                        service,
                        {ATTR_ENTITY_ID: entity_id},
                        blocking=True,
                    )
            except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
                _LOGGER.warning("%s på %s feilet: %s", service, entity_id, err)
                return entity_id
            return None

        results = await asyncio.gather(*(send(e) for e in entity_ids))
        return [r for r in results if r]

    async def _async_restore_rotation(self) -> None:
        """Etter en sperre: hvilende gruppe av, aktiv gruppe på.

        Sperreautomasjonen slår gjerne på alle ovner når lasten er normal igjen.
        """
        if self.list_mode:
            # Sperreautomasjonen kan ha slått på alle: listen rydder selv
            self.heater_list.request()
            return
        async with self._lock:
            if self._stopping.is_set() or not self.enabled or self.active_blockers:
                return
            self.extras.clear()
            failed = await self._command(
                other_group(self.active_group), SERVICE_TURN_OFF
            )
            # Sperren kan ha slått inn igjen mens vi slo av
            if self.active_blockers:
                return
            failed += await self._command(self.active_group, SERVICE_TURN_ON)
            self.command_failures = failed
            if self._unsub_verify:
                self._unsub_verify()
            self._unsub_verify = async_call_later(self.hass, VERIFY_DELAY, self._verify)
        self.refresh()

    async def async_set_extra(self, entity_id: str, on: bool) -> bool:
        """Slå en ovn i hvilende gruppe på eller av (behovsstyring)."""
        if self._lock.locked() or self.active_blockers:
            return False
        async with self._lock:
            heater = self.heaters[entity_id]
            if heater.group == self.active_group:
                return False
            if on and self.load is not None and entity_id in self.load.blocked_entities:
                return False
            service = SERVICE_TURN_ON if on else SERVICE_TURN_OFF
            try:
                async with asyncio.timeout(30):
                    await self.hass.services.async_call(
                        "climate", service, {ATTR_ENTITY_ID: entity_id}, blocking=True
                    )
            except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
                _LOGGER.warning("%s på %s feilet: %s", service, entity_id, err)
                return False
            name = self.load.name(entity_id) if self.load is not None else entity_id
            dev = heater.deviation
            dev_text = f" (avvik {dev:+.1f}°)" if dev is not None else ""
            if on:
                self.extras.add(entity_id)
                if self.load is not None:
                    self.load.note_switch_on()
                self.note_switch(
                    entity_id, True, f"{name} på som ekstra{dev_text}", "extra_on"
                )
            else:
                self.extras.discard(entity_id)
                self.note_switch(
                    entity_id, False, f"{name} ekstra av{dev_text}", "extra_off"
                )
        self.refresh()
        self._save()
        return True

    async def async_all_on(self) -> None:
        """Slå på alle ovner (f.eks. etter at rotasjonen er slått av)."""
        if self.active_blockers:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="blocked",
                translation_placeholders={"entities": ", ".join(self.active_blockers)},
            )
        async with self._lock:
            failed = []
            for group in GROUPS:
                failed += await self._command(group, SERVICE_TURN_ON)
            self.command_failures = failed
        self.refresh()

    @callback
    def _verify(self, _now: datetime) -> None:
        """Kontroller at ovnene faktisk står slik vi ba om."""
        self._unsub_verify = None
        if self.active_blockers or self.list_mode:
            return
        failed = set(self.command_failures)
        blocked = self.load.blocked_entities if self.load is not None else set()
        for group, members in self.groups.items():
            for entity_id in members:
                state = self.hass.states.get(entity_id)
                should_be_on = (
                    group == self.active_group or entity_id in self.extras
                ) and entity_id not in blocked
                if (
                    state is None
                    or state.state in _MISSING
                    or (state.state != STATE_OFF) != should_be_on
                ):
                    failed.add(entity_id)
                else:
                    failed.discard(entity_id)
        self.command_failures = sorted(failed)
        self._notify()

    async def async_set_enabled(self, enabled: bool) -> None:
        """Slå automatisk rotasjon av eller på."""
        self.enabled = enabled
        self._schedule()
        self.refresh()
        await self._store.async_save(self._as_dict())

    @callback
    def async_options_updated(self) -> None:
        """Ta i bruk nye innstillinger uten omstart."""
        was_list = self._was_list
        self._was_list = self.list_mode
        self.apply_rated()
        self._schedule()
        self.refresh()
        if self.list_mode:
            self.extras.clear()
            self.heater_list.request()
        elif was_list and self.enabled:
            # Fra liste til grupper: aktiv gruppe på, den andre av
            self.hass.async_create_task(self._async_restore_rotation())
