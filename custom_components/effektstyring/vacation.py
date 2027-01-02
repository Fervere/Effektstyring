"""Ferie: senk eller slå av før avreise, varm opp så huset er varmt ved hjemkomst.

Turer legges inn på siden eller kommer fra kalenderen (hendelser med
nøkkelordet i tittelen). For hver termostat (ovnene i listen og ekstra, f.eks.
gulvvarme på badene) er det valgt type, hva som skjer ved ferie og en
bortetemperatur.

Tider:
- Ned: ovner ved avreise, gulvvarme før (den holder på varmen). Hvor lenge
  før læres av hvor raskt rommet kjøles ned (1 grad før avreise).
- Opp: hver termostat starter når (settpunkt − temperatur nå) / oppvarming
  per time + en halv time er igjen til hjemkomst. Oppvarmingen læres.
- Varmepumpen starter noen timer før ovnene i rommene den når, så de slipper å
  varme alt selv. Ikke når dere kommer hjem før planen: da haster det.
- Kommer noen hjem før, eller er på vei hjem (Proximity), varmes alt opp nå.
  Ferien avsluttes når de er fremme.

Berederen kan stå av og fylles helt før hjemkomst, og varmes helt opp hver
7. dag (legionella).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import logging
from typing import TYPE_CHECKING, Any
import uuid

from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_HOME,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import (
    CONF_COMFORT,
    CONF_VAC_CALENDAR,
    CONF_VAC_EXTRA,
    CONF_VAC_KEYWORD,
    CONF_VAC_PERSONS,
    CONF_VAC_PROXIMITY,
    DOMAIN,
    OPT_VAC_DEPART,
    OPT_VAC_DEVICES,
    OPT_VAC_FLOOR_OFF,
    OPT_VAC_FLOOR_ON,
    OPT_VAC_HEATER_ON,
    OPT_VAC_NOTIFY,
    OPT_VAC_PUMP_LEAD,
    OPT_VAC_RETURN,
    OPT_VAC_WATER,
    OPT_VAC_WATER_ON,
)
from .forecast import Away, _workday, away_rows
from .homeward import HOME_KM, KEEP_KM, SPEED_KMH, START_KM, Homeward

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .controller import RotationController

_LOGGER = logging.getLogger(__name__)

DEFAULT_TEMP = {"heater": 16.0, "floor": 20.0, "pump": 17.0}
DEFAULT_RATE = {"heater": 2.0, "floor": 0.5, "pump": 1.5}  # °C per time før det er lært
MARGIN_H = 0.5
EARLY_H = 1.0  # t før egen tid en ovn kan starte når det er ledig effekt
WARMING_MAX = timedelta(hours=24)  # så lenge får ovnene mer etter oppstart
COOL_DROP = 1.0  # grader gulvvarmen får falle før avreise
HOME_END = 600  # s hjemme før ferien avsluttes
AWAY_FIRST = timedelta(hours=2)  # snur dere før dette, var noe glemt hjemme
LOST_AFTER = 1800  # s uten å være på vei hjem før ankomsten glemmes
ASK_EVERY = timedelta(hours=3)
CALENDAR_EVERY = 1800  # s
CALENDAR_DAYS = 90
LEGIONELLA_DAYS = 7
WATER_FULL_IDLE = 180  # s uten strømtrekk etter varming: full
WATER_BOOST_MAX = 4 * 3600
# Bare billige timer: fylles før hjemkomst bare når den ikke er blitt full på så lenge
WATER_CHEAP_FRESH = timedelta(hours=24)
REACHED = 0.3  # grader under settpunkt regnes som varmt
SEND_TRIES = 3  # forsøk mens termostaten står på før dens egen verdi gjelder
KEEP_HISTORY = 20
SAVING_SETTLE = timedelta(minutes=10)
# Etter hjemkomst teller oppvarmingen med til rommene omtrent er som før
AFTER_NEAR = 0.5  # grader
AFTER_MAX = timedelta(hours=24)
KEEP_LOG = timedelta(days=31)  # like lenge som timeloggen
KEEP_DONE = timedelta(days=1)
# Ferdige turer fra kalenderen: hendelsen kan vare lenger enn turen gjorde
KEEP_DONE_CALENDAR = timedelta(days=CALENDAR_DAYS)


def _hhmm(value: Any, default: str) -> time:
    try:
        hour, minute = str(value or default)[:5].split(":")
        return time(int(hour), int(minute))
    except ValueError:
        hour, minute = default.split(":")
        return time(int(hour), int(minute))


def is_heat_pump(entry: ConfigEntry, entity_id: str) -> bool:
    """Varmepumpe: ferien senker den, men den er ikke en gulvvarme som venter på tur."""
    stored = (entry.options.get(OPT_VAC_DEVICES) or {}).get(entity_id) or {}
    if stored.get("type"):
        return stored["type"] == "pump"
    return entity_id == entry.data.get(CONF_COMFORT)


@dataclass
class Trip:
    """Én tur."""

    id: str
    name: str
    start: datetime
    end: datetime | None  # None: til noen kommer hjem
    source: str = "manual"  # «manual», «calendar» eller «now»
    uid: str | None = None
    done: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Til lagring og siden."""
        return {
            "id": self.id,
            "name": self.name,
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "source": self.source,
            "uid": self.uid,
            "done": self.done,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Trip | None:
        """Fra lagring."""
        start = dt_util.parse_datetime(str(data.get("start") or ""))
        if start is None:
            return None
        end = (
            dt_util.parse_datetime(str(data.get("end") or ""))
            if data.get("end")
            else None
        )
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            name=str(data.get("name") or "Ferie"),
            start=dt_util.as_utc(start),
            end=dt_util.as_utc(end) if end else None,
            source=str(data.get("source") or "manual"),
            uid=data.get("uid"),
            done=bool(data.get("done")),
        )


class Vacation:
    """Ferieplanen og det den har lært."""

    def __init__(self, rotation: RotationController) -> None:
        """Knytt til styringen."""
        self.rotation = rotation
        self.trips: list[Trip] = []
        # Det som er endret: {entitet: {"setpoint", "hvac", "since", "action"}}
        self.applied: dict[str, dict[str, Any]] = {}
        # Lært per termostat: {"heat": °C/t, "heat_n", "cool": °C/t, "cool_n"}
        self.learned: dict[str, dict[str, float]] = {}
        self._episodes: dict[str, dict[str, Any]] = {}
        self.history: list[dict[str, Any]] = []
        # Timene huset har stått tomt: [fra, til]. Holdes utenfor vanlig forbruk
        self.away_log: list[list[str]] = []
        # Turen som pågår: vanlig forbruk ved avreise og sparingen per døgn
        self.saving: dict[str, Any] = {}
        self.after: dict[str, Any] = {}  # siste tur, mens huset varmes opp igjen
        self.water: dict[str, Any] = {}
        self._calendar_at: datetime | None = None
        self._home_since: datetime | None = None
        # Sporere (telefon, bil) som har vært borte mens turen har pågått
        self._trackers_away: set[str] = set()
        self._homeward: dict[str, Homeward] = {}  # per avstandssensor
        self._homing: set[str] = set()  # sensorene som er på vei hjem
        self._arrived_since: datetime | None = None
        self._asked: datetime | None = None
        self.eta: datetime | None = None
        self._lost_since: datetime | None = None  # ikke på vei hjem lenger
        # Varmet opp igjen for turen: {entitet: {"trip", "eta"}}. Senkes ikke på nytt
        self._raised: dict[str, dict[str, Any]] = {}
        self._retry_logged: set[str] = set()
        self._busy = False

    # ------------------------------------------------------------------ oppsett

    @property
    def data(self) -> dict[str, Any]:
        return self.rotation.data

    def option(self, key: str) -> Any:
        return self.rotation.option(key)

    @property
    def configured(self) -> bool:
        """Det er noe å styre."""
        return bool(self.devices())

    def entities(self) -> list[str]:
        """Alle termostatene ferien kan styre."""
        extra = [
            e
            for e in self.data.get(CONF_VAC_EXTRA) or []
            if e not in self.rotation.heaters
        ]
        return [*self.rotation.heaters, *extra]

    def device(self, entity_id: str) -> dict[str, Any]:
        """Type, handling og bortetemperatur for én termostat."""
        stored = (self.option(OPT_VAC_DEVICES) or {}).get(entity_id) or {}
        kind = stored.get("type") or (
            "heater"
            if entity_id in self.rotation.heaters
            else "pump"
            if is_heat_pump(self.rotation.entry, entity_id)
            else "floor"
        )
        return {
            "type": kind if kind in DEFAULT_TEMP else "heater",
            "action": stored.get("action") or "lower",
            "temp": float(stored.get("temp") or DEFAULT_TEMP.get(kind, 16.0)),
            # Rommet får varme fra varmepumpen
            "pumped": bool(stored.get("pumped")) and kind == "heater",
        }

    def devices(self) -> dict[str, dict[str, Any]]:
        """Alle termostatene med innstilling."""
        return {e: self.device(e) for e in self.entities()}

    def name(self, entity_id: str) -> str:
        load = self.rotation.load
        if load is not None:
            return load.name(entity_id)
        state = self.rotation.hass.states.get(entity_id)
        return state.name if state else entity_id

    def _temp(self, entity_id: str) -> float | None:
        heater = self.rotation.heaters.get(entity_id)
        if heater is not None and heater.temperature is not None:
            return heater.temperature
        state = self.rotation.hass.states.get(entity_id)
        if state is None:
            return None
        try:
            return float(state.attributes.get("current_temperature"))
        except (TypeError, ValueError):
            return None

    def _reported(self, entity_id: str) -> float | None:
        """Settpunktet termostaten selv melder."""
        state = self.rotation.hass.states.get(entity_id)
        if state is None:
            return None
        for attr in ("temperature", "target_temp_low"):
            try:
                return float(state.attributes.get(attr))
            except (TypeError, ValueError):
                continue
        return None

    def _setpoint(self, entity_id: str) -> float | None:
        fixed = self.rotation.floor_alt.normal(entity_id)
        if fixed is not None:
            return fixed  # gulvvarmen: den faste temperaturen, ikke den senkede
        heater = self.rotation.heaters.get(entity_id)
        if heater is not None and heater.pending is not None:
            return heater.pending  # termostaten har ikke tatt imot det ennå
        if heater is not None and heater.managed and heater.normal is not None:
            return heater.normal  # ikke det senkede eller løftede settpunktet
        reported = self._reported(entity_id)
        if reported is not None:
            return reported
        if self.rotation.hass.states.get(entity_id) is None:
            return None
        return heater.setpoint if heater else None

    def _away_target(self, entity_id: str, normal: float | None) -> float:
        """Bortetemperaturen, men aldri varmere enn rommet har til vanlig.

        Tar termostaten ikke imot så lavt (mange varmepumper stopper på 18°),
        brukes det laveste den tar imot. Ellers ble den ikke senket i det hele tatt.
        """
        temp = self.device(entity_id)["temp"]
        if normal is not None:
            temp = min(temp, normal)
        state = self.rotation.hass.states.get(entity_id)
        try:
            return max(temp, float(state.attributes["min_temp"]))
        except (AttributeError, KeyError, TypeError, ValueError):
            return temp

    def away_setpoint(self, entity_id: str, reported: float) -> float:
        """Settpunktet listen skal styre etter mens ferien har senket ovnen.

        En ovn som er av, tar ofte ikke imot et nytt settpunkt og melder det
        gamle. Da gjelder bortetemperaturen til termostaten har tatt imot den.
        """
        memory = self.applied.get(entity_id, {})
        if memory.get("action") != "lower" or memory.get("accepted"):
            return reported
        target = memory.get("target")
        return reported if target is None else target

    # ------------------------------------------------------------------ turer

    def add_trip(
        self,
        name: str,
        start: datetime,
        end: datetime | None,
        source: str = "manual",
        uid: str | None = None,
    ) -> Trip:
        """Ny tur."""
        trip = Trip(
            uuid.uuid4().hex[:8],
            name or "Ferie",
            dt_util.as_utc(start),
            dt_util.as_utc(end) if end else None,
            source,
            uid,
        )
        self.trips = sorted([*self.trips, trip], key=lambda t: t.start)
        self.rotation._save()
        return trip

    def delete_trip(self, trip_id: str) -> None:
        """Fjern en tur (pågår den, settes alt tilbake)."""
        now = dt_util.utcnow()
        for trip in self.trips:
            if trip.id == trip_id and not trip.done and trip.start < now:
                self._log_away(trip.start, now)
                self.saving = {}
            if trip.id == trip_id and trip.source == "calendar":
                # Husk den: hendelsen ligger fortsatt i kalenderen, og turen
                # ville kommet tilbake neste gang kalenderen leses
                trip.done = True
        self.trips = [t for t in self.trips if t.id != trip_id or t.done]
        self.rotation._save()

    def active(self, now: datetime) -> Trip | None:
        """Turen som pågår, eller som gulvvarmen allerede er slått av for."""
        lead = timedelta(hours=self._max_off_lead())
        for trip in self.trips:
            if trip.done:
                continue
            end = self._end(trip)
            if trip.start - lead <= now and (end is None or now < end):
                return trip
        return None

    def upcoming(self, now: datetime) -> list[Trip]:
        """Turer som ikke er ferdige."""
        return [
            t
            for t in self.trips
            if not t.done and (self._end(t) is None or self._end(t) > now)
        ]

    def _end(self, trip: Trip) -> datetime | None:
        """Hjemkomst: planlagt, eller tidligere hvis dere er på vei hjem."""
        if self.eta is not None and trip.start <= dt_util.utcnow():
            return min(trip.end, self.eta) if trip.end else self.eta
        return trip.end

    def away_now(self, now: datetime) -> bool:
        """Ferien står på (etter avreise)."""
        trip = self.active(now)
        return trip is not None and trip.start <= now

    def start_now(self, end: datetime | None = None) -> Trip:
        """«Borte nå»."""
        return self.add_trip("Borte", dt_util.utcnow(), end, "now")

    def stop_now(self) -> None:
        """Avslutt ferien som pågår nå."""
        now = dt_util.utcnow()
        trip = self.active(now)
        if trip is not None:
            if trip.start > now:
                # Bare gulvvarmen var slått av før avreise: utsett ikke turen
                trip.done = True
            else:
                trip.end = now
                trip.done = True
            self._close(trip, now)
        self.rotation._save()

    # ------------------------------------------------------------------ kalender

    async def async_sync_calendar(self, now: datetime) -> None:
        """Hendelser med nøkkelordet blir turer."""
        calendar = self.data.get(CONF_VAC_CALENDAR)
        if not calendar:
            return
        if (
            self._calendar_at
            and (now - self._calendar_at).total_seconds() < CALENDAR_EVERY
        ):
            return
        self._calendar_at = now
        keyword = str(self.data.get(CONF_VAC_KEYWORD) or "ferie").strip().lower()
        try:
            response = await self.rotation.hass.services.async_call(
                "calendar",
                "get_events",
                {
                    ATTR_ENTITY_ID: calendar,
                    "start_date_time": now.isoformat(),
                    "end_date_time": (now + timedelta(days=CALENDAR_DAYS)).isoformat(),
                },
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # noqa: BLE001 - kalenderen kan være borte
            _LOGGER.debug("Fikk ikke hendelser fra %s: %s", calendar, err)
            return
        events = ((response or {}).get(calendar) or {}).get("events") or []
        found: dict[str, tuple[str, datetime, datetime]] = {}
        for event in events:
            summary = str(event.get("summary") or "")
            if keyword and keyword not in summary.lower():
                continue
            span = self._event_span(event)
            if span is None:
                continue
            uid = f"{summary}|{event.get('start')}"
            found[uid] = (summary, *span)
        changed = self._follow_renamed(found)
        keep: list[Trip] = []
        for trip in self.trips:
            if trip.source != "calendar" or trip.done:
                keep.append(trip)
                if trip.source == "calendar":
                    # Avsluttet (hjemme før, slått av eller slettet): hendelsen
                    # skal ikke bli en ny tur
                    found.pop(trip.uid or "", None)
                continue
            item = found.pop(trip.uid or "", None)
            if item is None and trip.start > now:
                changed = True  # fjernet fra kalenderen
                continue
            if item is not None and trip.start > now:
                trip.name, trip.start, trip.end = item
            elif item is not None and trip.end != item[2]:
                trip.end = item[2]  # pågår: forlenget eller kortet ned
                changed = True
            keep.append(trip)
        for uid, (summary, start, end) in found.items():
            if end > now:
                keep.append(
                    Trip(uuid.uuid4().hex[:8], summary, start, end, "calendar", uid)
                )
                changed = True
        self.trips = sorted(keep, key=lambda t: t.start)
        if changed:
            self.rotation._save()

    def _follow_renamed(
        self, found: dict[str, tuple[str, datetime, datetime]]
    ) -> bool:
        """Hendelser som har fått nytt navn: samme tur, ikke en ny.

        Navnet er en del av uid-en, så uten dette ga et nytt navn på en
        pågående hendelse en tur til. Gjenkjennes på starten, og bare når det
        er én tur og én hendelse å velge mellom.
        """
        known = {t.uid for t in self.trips if t.uid}
        lost = [
            t
            for t in self.trips
            if t.source == "calendar" and t.uid and t.uid not in found
        ]
        changed = False
        for uid in [u for u in found if u not in known]:
            name = found[uid][0]
            start = uid.rpartition("|")[2]
            # Også avsluttede turer: et nytt navn skal ikke senke varmen på nytt
            same = [t for t in lost if (t.uid or "").rpartition("|")[2] == start]
            rivals = [
                u for u in found if u not in known and u.rpartition("|")[2] == start
            ]
            if len(same) != 1 or len(rivals) != 1:
                continue
            same[0].uid, same[0].name = uid, name
            lost.remove(same[0])
            changed = True
        return changed

    def _event_span(self, event: dict[str, Any]) -> tuple[datetime, datetime] | None:
        start_raw, end_raw = str(event.get("start") or ""), str(event.get("end") or "")
        depart = _hhmm(self.option(OPT_VAC_DEPART), "10:00")
        back = _hhmm(self.option(OPT_VAC_RETURN), "12:00")
        tz = dt_util.get_default_time_zone()
        if len(start_raw) == 10:
            # Heldagshendelse: avreise første dag, hjemme siste dag (slutt er dagen etter)
            first = date.fromisoformat(start_raw)
            last = (
                date.fromisoformat(end_raw) - timedelta(days=1)
                if len(end_raw) == 10
                else first
            )
            start = datetime.combine(first, depart, tz)
            end = datetime.combine(max(last, first), back, tz)
            if end <= start:
                end = datetime.combine(first + timedelta(days=1), back, tz)
            return dt_util.as_utc(start), dt_util.as_utc(end)
        start = dt_util.parse_datetime(start_raw)
        end = dt_util.parse_datetime(end_raw)
        if start is None or end is None:
            return None
        return dt_util.as_utc(start), dt_util.as_utc(end)

    # ------------------------------------------------------------------ tider

    def _rate(self, entity_id: str) -> float:
        """Oppvarming i grader per time: lært, ellers fra timene i innstillingene."""
        learned = self.learned.get(entity_id, {}).get("heat")
        if learned:
            return learned
        dev = self.device(entity_id)
        hours = float(
            self.option(
                OPT_VAC_FLOOR_ON if dev["type"] == "floor" else OPT_VAC_HEATER_ON
            )
        )
        # «Så lenge bruker den fra bortetemperatur til vanlig»
        memory = self.applied.get(entity_id, {})
        target = memory.get("setpoint") or self._setpoint(entity_id)
        if not target or target <= dev["temp"]:
            return DEFAULT_RATE[dev["type"]]
        return max((target - dev["temp"]) / max(hours, 0.5), 0.05)

    def off_lead(self, entity_id: str) -> float:
        """Timer før avreise gulvvarmen slås av."""
        dev = self.device(entity_id)
        if dev["type"] != "floor" or dev["action"] == "keep":
            return 0.0
        cool = self.learned.get(entity_id, {}).get("cool")
        if cool:
            return round(min(max(COOL_DROP / cool, 1.0), 24.0), 1)
        return float(self.option(OPT_VAC_FLOOR_OFF))

    def _max_off_lead(self) -> float:
        return max((self.off_lead(e) for e in self.entities()), default=0.0)

    def heat_hours(self, entity_id: str) -> float:
        """Timer det tar å varme opp fra nå til settpunktet (med margin)."""
        memory = self.applied.get(entity_id, {})
        target = memory.get("setpoint") or self._setpoint(entity_id) or 21.0
        temp = self._temp(entity_id)
        dev = self.device(entity_id)
        if temp is None:
            temp = dev["temp"]
        rate = self._rate(entity_id)
        return max(target - temp, 0.0) / rate + MARGIN_H

    @property
    def warming(self) -> bool:
        """En ovn er på vei opp fra bortetemperaturen etter ferien."""
        now = dt_util.utcnow()
        for entity_id in self.rotation.heaters:
            episode = self._episodes.get(entity_id) or {}
            start = dt_util.parse_datetime(episode.get("t0") or "")
            if episode.get("kind") == "heat" and start and now - start < WARMING_MAX:
                return True
        return False

    def _listed(self, entity_id: str) -> bool:
        """Ovnen slås på av listen, og deler effektgrensen med de andre."""
        heater = self.rotation.heaters.get(entity_id)
        return (
            heater is not None
            and heater.mode == "auto"
            and self.device(entity_id)["action"] != "keep"
        )

    def warm_hours(self, entity_id: str) -> float:
        """Timer før hjemkomst termostaten må starte (med margin).

        Ovnene i listen deler effektgrensen. Den som trenger lengst tid, starter
        først, og regner med det de andre også skal ha før hjemkomst.
        """
        own = self.heat_hours(entity_id)
        if not self._listed(entity_id):
            return own
        heater_list = self.rotation.heater_list
        need = {}
        for other in self.devices():
            if not self._listed(other):
                continue
            hours = self.heat_hours(other)
            if hours <= own:
                need[other] = hours - MARGIN_H
        queue = 0.0
        mode = heater_list.limit_mode
        budget = heater_list.warm_budget
        if mode in ("power", "both") and budget > 0:
            heaters = self.rotation.heaters
            queue = sum(heater_list.rated(heaters[e]) * h for e, h in need.items())
            queue /= budget
        if mode in ("count", "both") and heater_list.max_count > 0:
            queue = max(queue, sum(need.values()) / heater_list.max_count)
        return max(own, queue + MARGIN_H)

    def _next_in_line(self, trip: Trip, now: datetime) -> str | None:
        """Neste ovn som kan starte før tiden, fordi det er ledig effekt.

        Gjelder når oppvarmingen til hjemkomst er i gang, og ingen av ovnene som
        har startet, står i kø. Ovner som får varme fra pumpen, venter på den.
        """
        heaters = self.rotation.heaters
        heater_list = self.rotation.heater_list
        started = [
            h for e, h in heaters.items() if self._listed(e) and self._done_for(e, trip)
        ]
        if not started or any(
            not heater_list.is_on(h.entity_id)
            and h.available
            and not h.held_off
            and h.deviation is not None
            and h.deviation <= -REACHED
            for h in started
        ):
            return None
        helped = self._helped() if float(self.option(OPT_VAC_PUMP_LEAD)) else []
        waiting = [
            e
            for e in self.applied
            if self._listed(e) and heaters[e].available and e not in helped
        ]
        if not waiting:
            return None
        entity_id = min(waiting, key=lambda e: self.up_at(e, trip) or now)
        up = self.up_at(entity_id, trip)
        if up is not None and up - now > timedelta(hours=EARLY_H):
            return None  # ikke varmt lenge før dere kommer
        on = [heaters[e] for e in heater_list.on if e != entity_id]
        auto = [h for h in on if h.mode == "auto"]
        fixed = [h for h in on if h.mode != "auto"]
        return (
            entity_id if heater_list.fits([*auto, heaters[entity_id]], fixed) else None
        )

    def _helped(self) -> list[str]:
        """Ovnene varmepumpen skal starte før."""
        return [
            e
            for e, dev in self.devices().items()
            if dev["pumped"] and dev["action"] != "keep"
        ]

    def up_at(self, entity_id: str, trip: Trip) -> datetime | None:
        """Når termostaten skal starte for å være varm til hjemkomst."""
        end = self._end(trip)
        if end is None:
            return None
        own = end - timedelta(hours=self.warm_hours(entity_id))
        lead = float(self.option(OPT_VAC_PUMP_LEAD))
        if (
            self.device(entity_id)["type"] != "pump"
            or not lead
            or end != trip.end  # hjem før planen: alt starter så fort det trengs
        ):
            return own
        starts = [
            end - timedelta(hours=self.warm_hours(e) + lead)
            for e in self._helped()
        ]
        return min([own, *starts])

    def held(self, entity_id: str, now: datetime) -> dict[str, Any] | None:
        """Hva ferien har gjort med termostaten nå, til merket på siden."""
        memory = self.applied.get(entity_id)
        if memory is None:
            return None
        trip = self.active(now)
        up = self.up_at(entity_id, trip) if trip else None
        return {
            "action": memory.get("action"),
            "normal": memory.get("setpoint"),
            "target": memory.get("target"),
            "up": up.isoformat() if up else None,
        }

    def plan(self, now: datetime) -> list[dict[str, Any]]:
        """Når hver termostat går ned og opp for turen som pågår eller kommer."""
        trip = self.active(now) or next(iter(self.upcoming(now)), None)
        if trip is None:
            return []
        rows = []
        for entity_id, dev in self.devices().items():
            down = trip.start - timedelta(hours=self.off_lead(entity_id))
            up = self.up_at(entity_id, trip)
            state = "home"
            if entity_id in self.applied:
                state = self.applied[entity_id]["action"]
            elif (
                entity_id in self._episodes
                and self._episodes[entity_id]["kind"] == "heat"
            ):
                state = "heating"
            rows.append(
                {
                    "entity_id": entity_id,
                    "name": self.name(entity_id),
                    **dev,
                    "down": down.isoformat() if dev["action"] != "keep" else None,
                    "up": up.isoformat() if up and dev["action"] != "keep" else None,
                    "state": state,
                    "now": self._temp(entity_id),
                    "setpoint": self.applied.get(entity_id, {}).get("setpoint")
                    or self._setpoint(entity_id),
                    "heat_rate": self.learned.get(entity_id, {}).get("heat"),
                    "cool_rate": self.learned.get(entity_id, {}).get("cool"),
                }
            )
        return rows

    # ------------------------------------------------------------------ styring

    async def async_step(self, now: datetime) -> None:
        """Hvert minutt."""
        # Under brannalarm slås ingenting på: turen følges opp etter gjenoppretting
        if self._busy or not self.configured or self.rotation.fire:
            return
        self._busy = True
        try:
            await self.async_sync_calendar(now)
            if self.eta is not None and self.eta <= now:
                # Turen hjem tar lenger tid enn beregnet
                self.eta = now + timedelta(minutes=5)
            self._check_home(now)
            self._check_proximity(now)
            for old in self.trips:
                end = self._end(old)
                if not old.done and end is not None and end <= now and old.start <= now:
                    old.done = True
                    await self._restore_all(now, reason="hjemkomst")
                    self._close(old, now)
                    self.rotation._save()
            trip = self.active(now)
            self._track_after(trip, now)
            if trip is None:
                await self._restore_all(now, reason="ferdig")
                self._learn_step(now)
                return
            self._track_saving(trip, now)
            for entity_id in [e for e in self.applied if e not in self.entities()]:
                await self._restore(entity_id, now, "er tatt ut av ferien")
            for entity_id, dev in self.devices().items():
                if dev["action"] == "keep":
                    continue
                down = trip.start - timedelta(hours=self.off_lead(entity_id))
                up = self.up_at(entity_id, trip)
                up_due = up is not None and now >= up
                if entity_id in self.applied:
                    if up_due:
                        await self._restore(entity_id, now, "varmer opp til hjemkomst")
                    else:
                        await self._confirm(entity_id)
                elif now >= down and not up_due and not self._done_for(entity_id, trip):
                    await self._apply(entity_id, dev, now)
            # Én om gangen: listen slår den på før neste vurderes
            if self._end(trip) is not None and (early := self._next_in_line(trip, now)):
                await self._restore(
                    early, now, "varmer opp til hjemkomst (ledig effekt)"
                )
            self._learn_step(now)
        finally:
            self._busy = False

    def _done_for(self, entity_id: str, trip: Trip) -> bool:
        """Allerede satt opp igjen for denne turen (ikke senk på nytt)."""
        return (self._raised.get(entity_id) or {}).get("trip") == trip.id

    async def _confirm(self, entity_id: str) -> None:
        """Send bortetemperaturen på nytt til termostaten har tatt imot den."""
        memory = self.applied[entity_id]
        if memory.get("action") != "lower":
            return
        target = self._away_target(entity_id, memory.get("setpoint"))
        if memory.get("target") is None:  # senket av en eldre versjon
            memory["target"] = target
        elif abs(memory["target"] - target) >= 0.05:
            # Bortetemperaturen er endret mens dere er borte
            memory.update(target=target, accepted=False, tries=0)
        if memory.get("accepted"):
            return
        state = self.rotation.hass.states.get(entity_id)
        reported = self._reported(entity_id)
        if (
            state is None
            or state.state in ("unavailable", "unknown")
            or reported is None
        ):
            return
        if abs(reported - target) < 0.05:
            memory["accepted"] = True
            self.rotation._save()
            return
        if state.state == "off":
            return  # sendes når den slås på
        if memory.get("tries", 0) >= SEND_TRIES:
            _LOGGER.warning(
                "Ferie: %s tok ikke imot %.1f °C, bruker %.1f °C",
                entity_id,
                target,
                reported,
            )
            memory["accepted"] = True
            self.rotation._save()
            return
        memory["tries"] = memory.get("tries", 0) + 1
        try:
            await self._call(
                "climate",
                "set_temperature",
                {ATTR_ENTITY_ID: entity_id, "temperature": target},
            )
        except Exception as err:  # noqa: BLE001 - termostater fra mange integrasjoner
            _LOGGER.warning("Ferie: kunne ikke endre %s: %s", entity_id, err)

    async def _apply(self, entity_id: str, dev: dict[str, Any], now: datetime) -> None:
        state = self.rotation.hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return
        load = self.rotation.load
        comfort = load.comfort if load is not None else None
        # Senket av nattsenk nå: husk det vanlige settpunktet, ikke det senkede
        normal = comfort.base.get(entity_id) if comfort is not None else None
        if normal is None:
            normal = self._setpoint(entity_id)
        target = self._away_target(entity_id, normal)
        memory = {
            "setpoint": normal,
            "hvac": state.state,
            "since": now.isoformat(),
            "action": dev["action"],
            "target": target,
            "temp": self._temp(entity_id),
        }
        heater = self.rotation.heaters.get(entity_id)
        # Før kallet: svarer termostaten med en gang, er det ferien som senket
        # den, ikke et nytt vanlig settpunkt
        self.applied[entity_id] = memory
        try:
            if dev["action"] == "off":
                if heater is not None:
                    heater.vacation_off = True
                    self.rotation.heater_list.request()
                else:
                    await self._call(
                        "climate",
                        "set_hvac_mode",
                        {ATTR_ENTITY_ID: entity_id, "hvac_mode": "off"},
                    )
            else:
                await self._call(
                    "climate",
                    "set_temperature",
                    {ATTR_ENTITY_ID: entity_id, "temperature": target},
                )
        except Exception as err:  # noqa: BLE001 - termostater fra mange integrasjoner
            _LOGGER.warning("Ferie: kunne ikke endre %s: %s", entity_id, err)
            self.applied.pop(entity_id, None)
            if heater is not None:
                heater.vacation_off = False
            return
        if comfort is not None:
            comfort.release(entity_id)
        temp = self._temp(entity_id)
        if temp is not None:
            self._episodes[entity_id] = {
                "kind": "cool",
                "t0": now.isoformat(),
                "temp0": temp,
            }
        if dev["action"] == "off":
            text = "av"
        elif normal is not None and target >= normal:
            text = f"holdes på {target:g}°"
        elif state.state == "off":
            text = f"senkes til {target:g}° (er av nå)"
        else:
            text = f"senket til {target:g}°"
        self.rotation.note_switch(
            entity_id, False, f"Ferie: {self.name(entity_id)} {text}", "heater_off"
        )
        self.rotation._save()

    async def _restore(self, entity_id: str, now: datetime, reason: str) -> None:
        memory = self.applied.get(entity_id)
        if memory is None:
            return
        heater = self.rotation.heaters.get(entity_id)
        state = self.rotation.hass.states.get(entity_id)
        if state is None and entity_id not in self.entities():
            self.applied.pop(entity_id)  # fjernet fra oppsettet og Home Assistant
            return
        if state is None or state.state in ("unavailable", "unknown"):
            # Svarer ikke: Home Assistant hopper over kallet uten feil, og
            # rommet ble stående på bortetemperaturen. Prøv igjen hvert minutt.
            if heater is not None and memory.get("action") == "off":
                heater.vacation_off = False
            self._log_retry(entity_id, "svarer ikke")
            return
        self.applied.pop(entity_id)
        try:
            if memory.get("action") == "off":
                if heater is not None:
                    heater.vacation_off = False
                    self.rotation.heater_list.request()
                elif memory.get("hvac") and memory["hvac"] != "off":
                    await self._call(
                        "climate",
                        "set_hvac_mode",
                        {ATTR_ENTITY_ID: entity_id, "hvac_mode": memory["hvac"]},
                    )
            if memory.get("setpoint") is not None:
                if heater is not None:
                    # Før kallet, så bortetemperaturen ikke blir den vanlige mens vi
                    # venter. Er ovnen av, sender listen den når den slås på
                    self.rotation.expect_setpoint(heater, memory["setpoint"])
                await self._call(
                    "climate",
                    "set_temperature",
                    {ATTR_ENTITY_ID: entity_id, "temperature": memory["setpoint"]},
                )
        except Exception as err:  # noqa: BLE001
            self.applied[entity_id] = memory
            self._log_retry(entity_id, str(err))
            return
        self._retry_logged.discard(entity_id)
        trip = self.active(now)
        if trip is not None:
            self._raised[entity_id] = {"trip": trip.id, "eta": self.eta is not None}
        temp = self._temp(entity_id)
        if temp is not None and memory.get("setpoint") is not None:
            self._episodes[entity_id] = {
                "kind": "heat",
                "t0": now.isoformat(),
                "temp0": temp,
                "target": memory["setpoint"],
                "was": memory.get("temp"),
                "trip": trip.id if trip else None,
                "due": self._end(trip).isoformat()
                if trip and self._end(trip)
                else None,
            }
        self.rotation.note_switch(
            entity_id, True, f"Ferie: {self.name(entity_id)} {reason}", "heater_on"
        )
        self.rotation._save()

    def _log_retry(self, entity_id: str, why: str) -> None:
        """Én linje i loggen, ikke hvert minutt."""
        if entity_id not in self._retry_logged:
            self._retry_logged.add(entity_id)
            _LOGGER.warning(
                "Ferie: kunne ikke sette tilbake %s (%s). Prøver igjen hvert minutt",
                entity_id,
                why,
            )

    async def _restore_all(self, now: datetime, reason: str) -> None:
        for entity_id in list(self.applied):
            await self._restore(entity_id, now, reason)

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        await self.rotation.pacer.wait()
        await self.rotation.hass.services.async_call(
            domain, service, data, blocking=True
        )

    # ------------------------------------------------------------------ hjemme

    def _check_home(self, now: datetime) -> None:
        """Hjemme før planen: avslutt etter 10 minutter."""
        persons = self.data.get(CONF_VAC_PERSONS) or []
        trip = self.active(now)
        if not persons or trip is None or trip.start > now:
            self._home_since = None
            self._trackers_away.clear()
            return
        home = any([self._came_home(p) for p in persons])
        if not home or now - trip.start < timedelta(minutes=30):
            self._home_since = None
            return
        self._home_since = self._home_since or now
        if (now - self._home_since).total_seconds() >= HOME_END:
            self._home_since = None
            self._come_home(trip, now)

    def _came_home(self, person: str) -> bool:
        """Personen er hjemme, og har kommet hjem i løpet av turen.

        En reservetelefon eller bil som ble igjen hjemme, kan gjøre at personen
        står som hjemme etter en omstart. Den har ikke vært borte, og teller ikke.
        """
        states = self.rotation.hass.states
        state = states.get(person)
        if state is None:
            return False
        trackers = state.attributes.get("device_trackers") or []
        home = set()
        for tracker in trackers:
            where = states.get(tracker)
            if where is None or where.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                continue
            if where.state == STATE_HOME:
                home.add(tracker)
            else:
                self._trackers_away.add(tracker)
        return state.state == STATE_HOME and (
            not trackers or bool(home & self._trackers_away)
        )

    def _come_home(self, trip: Trip, now: datetime) -> None:
        trip.end = now
        self.eta = None
        if self.rotation.load is not None:
            self.rotation.load._send(
                "🏠 Hjemme",
                f"{trip.name}: noen er hjemme, ferien er avsluttet og varmen satt tilbake.",
                priority="info",
                group="homeward",
                receivers=self.option(OPT_VAC_NOTIFY),
            )

    def _distance(self, sensor: str) -> float | None:
        """Avstanden hjem i km."""
        state = self.rotation.hass.states.get(sensor)
        if state is None:
            return None
        try:
            value = float(state.state)
        except ValueError:
            return None
        unit = str(state.attributes.get("unit_of_measurement") or "m").lower()
        return value * {"m": 0.001, "mi": 1.609}.get(unit, 1.0)

    def _not_homing(self) -> None:
        """Planen gjelder igjen."""
        self._homing.clear()
        self._lost_since = self._arrived_since = self.eta = None
        self._raised = {k: v for k, v in self._raised.items() if not v.get("eta")}

    def _check_proximity(self, now: datetime) -> None:
        """Hjem før planen: varm opp på veien, og avslutt når dere er fremme.

        En person som plutselig står som hjemme uten å ha kommet nærmere først,
        teller ikke her.
        """
        sensors = self.data.get(CONF_VAC_PROXIMITY) or []
        trip = self.active(now)
        if not sensors or trip is None or now - trip.start < AWAY_FIRST:
            self._homeward.clear()
            if self._homing:
                self._not_homing()
            return
        for sensor in sensors:
            if (km := self._distance(sensor)) is not None:
                self._homeward.setdefault(sensor, Homeward()).add(now, km)
        found = {s for s, h in self._homeward.items() if h.closer(START_KM)}
        started = bool(found) and not self._homing
        self._homing |= found
        if not self._homing:
            return
        coming = [self._homeward[s] for s in self._homing]
        if any((h.km or 0.0) < HOME_KM for h in coming):
            self._lost_since = None
            self._arrived_since = self._arrived_since or now
            if (now - self._arrived_since).total_seconds() >= HOME_END:
                self._not_homing()
                self._come_home(trip, now)
            return
        self._arrived_since = None
        moving = [h.km for h in coming if h.closer(KEEP_KM)]
        if not moving:
            self._lost_since = self._lost_since or now
            if (now - self._lost_since).total_seconds() >= LOST_AFTER:
                # Snudde, eller var ikke på vei hjem likevel
                self._not_homing()
            return
        self._lost_since = None
        eta = now + timedelta(hours=min(moving) / SPEED_KMH)
        if trip.end is None or eta < trip.end:
            self.eta = eta
            if started:
                self._ask_home(trip, min(moving), now)

    def _ask_home(self, trip: Trip, km: float, now: datetime) -> None:
        """Si fra på telefonen, med en knapp som avslutter ferien."""
        if self.rotation.load is None or (
            self._asked is not None and now - self._asked < ASK_EVERY
        ):
            return
        self._asked = now
        switch = er.async_get(self.rotation.hass).async_get_entity_id(
            "switch", DOMAIN, f"{self.rotation.entry.entry_id}_vacation"
        )
        self.rotation.load._send(
            "🏠 På vei hjem?",
            f"{trip.name}: dere er {km:.0f} km unna og nærmer dere, så varmen skrus på. "
            "Snur dere, senkes den igjen.",
            priority="info",
            group="homeward",
            receivers=self.option(OPT_VAC_NOTIFY),
            speak=False,
            buttons=[
                {
                    "tittel": "Avslutt ferien",
                    "handling": "switch.turn_off",
                    "mal": switch,
                }
            ]
            if switch
            else None,
        )

    # ------------------------------------------------------------------ læring

    def _learn_step(self, now: datetime) -> None:
        for entity_id, ep in list(self._episodes.items()):
            temp = self._temp(entity_id)
            t0 = dt_util.parse_datetime(ep["t0"])
            if temp is None or t0 is None:
                continue
            hours = (now - t0).total_seconds() / 3600
            if ep["kind"] == "heat":
                if self._listed(entity_id) and not self.device(entity_id)["pumped"]:
                    # Bare tiden ovnen var på: resten sto den i kø
                    last = dt_util.parse_datetime(ep.get("at") or "") or t0
                    passed = (now - last).total_seconds()
                    on = self.rotation.heater_list.is_on(entity_id) and passed <= 300
                    ep["on_s"] = ep.get("on_s", 0.0) + (passed if on else 0.0)
                    ep["at"] = now.isoformat()
                if temp >= ep["target"] - REACHED:
                    hours = ep["on_s"] / 3600 if "on_s" in ep else hours
                    rise = temp - ep["temp0"]
                    if hours >= 0.25 and rise >= 0.5:
                        self._learned(
                            entity_id,
                            "heat",
                            rise / hours,
                            f"{rise:.1f}° på {hours:.1f} t",
                        )
                    ep["reached"] = now.isoformat()
                    self._record_reached(entity_id, ep, now)
                    del self._episodes[entity_id]
                elif hours > 36:
                    del self._episodes[entity_id]
            elif ep["kind"] == "cool":
                drop = ep["temp0"] - temp
                if hours >= 3 or drop >= 2.0:
                    if drop >= 0.3 and hours >= 1:
                        self._learned(
                            entity_id,
                            "cool",
                            drop / hours,
                            f"falt {drop:.1f}° på {hours:.1f} t",
                        )
                    del self._episodes[entity_id]

    def _learned(self, entity_id: str, kind: str, value: float, why: str) -> None:
        item = self.learned.setdefault(entity_id, {})
        before = item.get(kind)
        n = int(item.get(f"{kind}_n", 0))
        new = value if before is None else round(0.6 * before + 0.4 * value, 3)
        item[kind] = round(new, 3)
        item[f"{kind}_n"] = n + 1
        self.rotation.learn.note(
            "vacation",
            f"{self.name(entity_id)}: {'oppvarming' if kind == 'heat' else 'nedkjøling'}",
            before,
            item[kind],
            "°/t",
            why,
        )
        self.rotation._save()

    def _record_reached(
        self, entity_id: str, ep: dict[str, Any], now: datetime
    ) -> None:
        if not self.history or not ep.get("trip"):
            return
        for item in reversed(self.history):
            if item.get("id") == ep["trip"]:
                due = dt_util.parse_datetime(ep.get("due") or "")
                late = (
                    round((now - due).total_seconds() / 60) if due and now > due else 0
                )
                item.setdefault("devices", {})[entity_id] = {
                    "name": self.name(entity_id),
                    "late_min": late,
                }
                self.rotation._save()
                return

    def _close(self, trip: Trip, now: datetime) -> None:
        """Statistikk for turen."""
        start = trip.start
        end = trip.end or now
        self._track_saving(trip, now, settle=timedelta(0))
        saving = self.saving_summary() or {}
        saved_kwh, saved_kr = saving.get("kwh"), saving.get("kr")
        if start < now:
            self._log_away(start, min(end, now))
        rooms = self._cold_rooms()
        if rooms and saving:
            self.after = {
                "id": trip.id,
                "end": end.isoformat(),
                "rooms": rooms,
                "saving": self.saving,
            }
        self.saving = {}
        item = {
            "id": trip.id,
            "name": trip.name,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": round((end - start).total_seconds() / 86400, 1),
            "saved_kwh": saved_kwh,
            "saved_kr": saved_kr,
            "by": saving.get("by") or {},
            "by_day": saving.get("days") or {},
            "devices": {},
            # Tallet er ikke endelig: huset varmes opp igjen
            "counting": bool(rooms and saving),
        }
        # Termostater som allerede var varme ved hjemkomst
        for entity_id in self.entities():
            if (
                entity_id not in self._episodes
                and self.device(entity_id)["action"] != "keep"
            ):
                item["devices"][entity_id] = {
                    "name": self.name(entity_id),
                    "late_min": 0,
                }
        self.history = [*self.history, item][-KEEP_HISTORY:]
        self.eta = None
        self.water.pop("boost", None)
        if self.rotation.load is not None:
            text = f"{trip.name}: {item['days']:g} døgn"
            if saved_kwh:
                text += f", ca. {saved_kwh:.0f} kWh"
                text += f" og {saved_kr:.0f} kr spart" if saved_kr else " spart"
            self.rotation.load.timeline.add("vacation", f"Ferie ferdig. {text}")

    # ------------------------------------------------------------------ sparing

    def _log_away(self, start: datetime, end: datetime) -> None:
        """Husk at huset sto tomt, så lenge timeloggen husker timene."""
        oldest = (end - KEEP_LOG).isoformat()
        self.away_log = [
            *(x for x in self.away_log if x[1] >= oldest),
            [start.isoformat(), end.isoformat()],
        ]

    def spans(self, now: datetime) -> list[tuple[datetime, datetime]]:
        """Når huset har stått tomt, også turen som pågår."""
        out = []
        for start, end in self.away_log:
            a, b = dt_util.parse_datetime(start), dt_util.parse_datetime(end)
            if a and b:
                out.append((a, b))
        trip = self.active(now)
        if trip is not None and trip.start < now:
            out.append((trip.start, now))
        return out

    def away_on(self, day: date) -> bool:
        """Huset sto tomt hele eller deler av døgnet."""
        return any(
            dt_util.as_local(a).date() <= day <= dt_util.as_local(b).date()
            for a, b in self.spans(dt_util.utcnow())
        )

    def away_forecast(self, now: datetime) -> Away | None:
        """Forbruket til hjemkomst, når det er målt nok av det."""
        trip = self.active(now)
        if trip is None or trip.start > now:
            return None
        rows = away_rows(self.rotation.cost.hourly, trip.start, now)
        return Away(self._end(trip), rows) if rows else None

    def _baseline(self, start: datetime) -> dict[str, dict[str, dict[str, float]]]:
        """Vanlig forbruk per klokketime ved avreise: huset og hver forbruker."""
        before = dt_util.as_local(start).date()
        workdays = self.rotation.workdays
        rows: dict[str, dict[int, list[dict[str, float]]]] = {"work": {}, "off": {}}
        for key, values in self.rotation.normal_hourly(start).items():
            at = dt_util.parse_datetime(key)
            if at is None or (local := dt_util.as_local(at)).date() >= before:
                continue
            kind = "work" if _workday(local.date(), workdays) else "off"
            rows[kind].setdefault(local.hour, []).append(values)
        every = {
            h: [*rows["work"].get(h, []), *rows["off"].get(h, [])] for h in range(24)
        }

        def average(items: list[dict[str, float]]) -> dict[str, float]:
            keys = {k for values in items for k in values} - {"price"}
            return {
                k: round(sum(v.get(k, 0.0) for v in items) / len(items), 4)
                for k in keys
            }

        return {
            # For få døgn av typen: snittet av alle
            kind: {
                str(h): average(items)
                for h, items in (own if len(own) >= 20 else every).items()
                if items
            }
            for kind, own in rows.items()
        }

    def _track_saving(
        self, trip: Trip, now: datetime, settle: timedelta = SAVING_SETTLE
    ) -> None:
        """Vanlig og målt forbruk for hver hele time siden avreise, per døgn.

        settle: målerens tall kommer litt etter timen og retter den.
        """
        if trip.start > now:
            return
        if self.saving.get("id") != trip.id:
            self.saving = {
                "id": trip.id,
                "base": self._baseline(trip.start),
                "until": trip.start.isoformat(),
                "days": {},
                "by": {},
            }
        saving = self.saving
        end = min(now - settle, trip.end) if trip.end else now - settle
        hour = dt_util.parse_datetime(saving["until"]) or trip.start
        # Bare hele timer borte: avreise- og hjemkomsttimen er delt
        full = hour.replace(minute=0, second=0, microsecond=0)
        hour = full if full == hour else full + timedelta(hours=1)
        while hour + timedelta(hours=1) <= end:
            self._add_hour(saving, hour)
            hour += timedelta(hours=1)
            saving["until"] = hour.isoformat()

    def _cold_rooms(self) -> dict[str, float]:
        """Rom som ikke er varme igjen ved hjemkomst: temperaturen de skal til.

        Rommet er som før når det er tilbake på settpunktet, eller på det det
        hadde ved avreise (noen rom når aldri settpunktet).
        """
        rooms: dict[str, float] = {}
        waiting = [
            (e, m.get("setpoint"), m.get("temp")) for e, m in self.applied.items()
        ]
        heating = [
            (e, ep.get("target"), ep.get("was"))
            for e, ep in self._episodes.items()
            if ep["kind"] == "heat"
        ]
        for entity_id, setpoint, was in [*heating, *waiting]:
            goals = [t for t in (setpoint, was) if t is not None]
            if goals:
                rooms[entity_id] = min(goals) - AFTER_NEAR
        return {
            e: goal
            for e, goal in rooms.items()
            if (temp := self._temp(e)) is None or temp < goal
        }

    def _track_after(self, trip: Trip | None, now: datetime) -> None:
        """Oppvarmingen etter hjemkomst hører til turen: trekk den fra sparingen.

        Teller til rommene omtrent er som før, i høyst ett døgn. Lading, vask og
        annet med egen måler holdes utenfor, for det er dere som er hjemme.
        """
        after = self.after
        if not after:
            return
        item = next((h for h in self.history if h.get("id") == after["id"]), None)
        home = dt_util.parse_datetime(after["end"])
        if item is None or home is None:
            self.after = {}
            return
        stop = dt_util.parse_datetime(after.get("stop") or "")
        if stop is None:
            for entity_id, goal in list(after["rooms"].items()):
                temp = self._temp(entity_id)
                if temp is not None and temp >= goal:
                    del after["rooms"][entity_id]
            if trip is not None and trip.start <= now:
                stop = trip.start  # ny tur
            elif not after["rooms"]:
                stop = now
            elif now >= home + AFTER_MAX:
                stop = home + AFTER_MAX
            if stop is not None:
                after["stop"] = stop.isoformat()
        saving = after["saving"]
        hour = dt_util.parse_datetime(saving["until"]) or home
        full = hour.replace(minute=0, second=0, microsecond=0)
        hour = full if full == hour else full + timedelta(hours=1)
        heating = {
            *self.rotation.heaters,
            *self.rotation.floors,
            *self.entities(),
            "water",
        }
        skip = set(self.rotation.consumers()) - heating
        before = hour
        while hour + timedelta(hours=1) <= now - SAVING_SETTLE and (
            stop is None or hour < stop
        ):
            self._add_hour(saving, hour, skip)
            hour += timedelta(hours=1)
            saving["until"] = hour.isoformat()
        done = stop is not None and hour >= stop
        if hour == before and not done:
            return
        total = self.saving_summary(saving) or {}
        item.update(
            saved_kwh=total.get("kwh"),
            saved_kr=total.get("kr"),
            by=total.get("by") or {},
            by_day=total.get("days") or {},
            counting=not done,
        )
        if done:
            self.after = {}
            if self.rotation.load is not None and total:
                self.rotation.load.timeline.add(
                    "vacation",
                    f"Ferie: huset er varmt igjen. {item['name']} sparte "
                    f"ca. {total['kwh']:.0f} kWh, med oppvarmingen trukket fra",
                )
        self.rotation._save()

    def _add_hour(
        self, saving: dict[str, Any], hour: datetime, skip: set[str] | None = None
    ) -> None:
        """Legg til en time. skip: forbrukere som holdes utenfor."""
        local = dt_util.as_local(hour)
        kind = "work" if _workday(local.date(), self.rotation.workdays) else "off"
        normal = (saving["base"].get(kind) or {}).get(str(local.hour))
        used = self.rotation.cost.hourly.get(hour.isoformat())
        if not normal or not used:
            return
        day = saving["days"].setdefault(
            local.date().isoformat(), {"normal": 0.0, "used": 0.0, "kr": 0.0}
        )
        skip = skip or set()
        usual, actual = (
            max(row.get("house", 0.0) - sum(row.get(k, 0.0) for k in skip), 0.0)
            for row in (normal, used)
        )
        diff = usual - actual
        day["normal"] = round(day["normal"] + usual, 3)
        day["used"] = round(day["used"] + actual, 3)
        if used.get("price") is not None:
            day["kr"] = round(day["kr"] + diff * used["price"], 3)
            saving["priced"] = True
        by = saving["by"]
        known = {
            k for rows in saving["base"].values() for r in rows.values() for k in r
        }
        for key in known - {"house"} - skip:
            part = normal.get(key, 0.0) - used.get(key, 0.0)
            by[key] = round(by.get(key, 0.0) + part, 3)

    def saving_summary(
        self, saving: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """Sparingen så langt i turen, i alt, per døgn og per forbruker."""
        saving = self.saving if saving is None else saving
        days = saving.get("days") or {}
        if not days:
            return None
        normal = sum(d["normal"] for d in days.values())
        used = sum(d["used"] for d in days.values())
        saved = max(normal - used, 0.0)
        kr = max(sum(d["kr"] for d in days.values()), 0.0)
        names = self.rotation.consumers()
        # Det som ikke følges lenger, eller var dobbelt, hører til resten av huset
        known = {k: v for k, v in saving["by"].items() if k in names}
        by = {names[key][1]: round(value, 1) for key, value in known.items()}
        rest = normal - used - sum(known.values())
        return {
            "kwh": round(saved, 1),
            "kr": round(kr) if saving.get("priced") else None,
            "normal": round(normal, 1),
            "used": round(used, 1),
            "by": {**by, "Resten av huset": round(rest, 1)},
            "days": days,
        }

    # ------------------------------------------------------------------ bereder

    def water_hold(self, now: datetime) -> str | None:
        """Hva berederen gjør på ferie.

        «hold» (står av), «cheap» (bare billige timer), «boost» (fyll tanken)
        eller None (som vanlig).
        """
        choice = self.option(OPT_VAC_WATER)
        if choice not in ("off", "cheap"):
            return None
        trip = self.active(now)
        if trip is None or trip.start > now:
            self.water.pop("boost", None)
            return None
        if self.water.get("boost"):
            return "boost"
        end = self._end(trip)
        before = timedelta(hours=float(self.option(OPT_VAC_WATER_ON)))
        # Regnes fra avreise: et tidspunkt fra forrige ferie fylte ellers tanken
        # med en gang dere dro
        last = dt_util.parse_datetime(str(self.water.get("last_full") or ""))
        last = max(last, trip.start) if last is not None else trip.start
        legionella = now - last >= timedelta(days=LEGIONELLA_DAYS)
        soon = end is not None and now >= end - before
        if choice == "cheap" and now - last < WATER_CHEAP_FRESH:
            soon = False  # varmet i de billige timene: allerede varmt til hjemkomst
        if soon or legionella:
            self.water["boost"] = {
                "start": now.isoformat(),
                "heat": 0.0,
                "idle": 0.0,
                "why": "return" if soon else "legionella",
            }
            self.rotation._save()
            return "boost"
        return "cheap" if choice == "cheap" else "hold"

    def water_full(self, now: datetime) -> None:
        """Termostaten brøt i en billig time: tanken er varm."""
        self.water["last_full"] = now.isoformat()
        self.rotation._save()

    def _water_blocks(self, now: datetime) -> list[list[str]]:
        """De billige timene berederen får gå i, til siden."""
        load = self.rotation.load
        if (
            self.option(OPT_VAC_WATER) != "cheap"
            or load is None
            or not load.water.configured
        ):
            return []
        return [
            [start.isoformat(), end.isoformat()]
            for start, end in load.water.cheap_blocks(now)
        ]

    def water_sample(
        self, now: datetime, seconds: float, running: bool, has_power: bool
    ) -> bool:
        """Under fylling: gir True når tanken er full (termostaten har brutt)."""
        boost = self.water.get("boost")
        if not boost:
            return False
        if running:
            boost["heat"] += seconds
            boost["idle"] = 0.0
        else:
            boost["idle"] += seconds
        started = dt_util.parse_datetime(boost["start"]) or now
        full = (
            has_power and boost["heat"] >= 60 and boost["idle"] >= WATER_FULL_IDLE
        ) or (now - started).total_seconds() >= WATER_BOOST_MAX
        if full:
            self.water["last_full"] = now.isoformat()
            if boost.get("why") == "legionella":
                self.water.pop("boost", None)
            else:
                boost["done"] = True
            self.rotation._save()
        return full

    # ------------------------------------------------------------------ lagring

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "trips": [
                t.as_dict()
                for t in self.trips
                if not t.done
                or t.end
                and dt_util.utcnow() - t.end
                < (KEEP_DONE_CALENDAR if t.source == "calendar" else KEEP_DONE)
            ],
            "applied": self.applied,
            "learned": self.learned,
            "episodes": self._episodes,
            "history": self.history,
            "away_log": self.away_log,
            "saving": self.saving,
            "after": self.after,
            "water": self.water,
            "raised": self._raised,
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fra lagring."""
        data = data or {}
        self.trips = [
            t for t in (Trip.from_dict(x) for x in data.get("trips") or []) if t
        ]
        self.applied = dict(data.get("applied") or {})
        self.learned = dict(data.get("learned") or {})
        self._episodes = dict(data.get("episodes") or {})
        self.history = list(data.get("history") or [])
        # Fra en eldre versjon: turene i historikken er timene huset sto tomt
        self.away_log = list(
            data.get("away_log") or [[h["start"], h["end"]] for h in self.history]
        )
        self.saving = dict(data.get("saving") or {})
        self.after = dict(data.get("after") or {})
        self.water = dict(data.get("water") or {})
        self._raised = dict(data.get("raised") or {})
        for entity_id, memory in self.applied.items():
            heater = self.rotation.heaters.get(entity_id)
            if heater is not None and memory.get("action") == "off":
                heater.vacation_off = True

    def summary(self, now: datetime) -> dict[str, Any]:
        """Til siden."""
        trip = self.active(now)
        return {
            "active": trip.as_dict() if trip else None,
            "away": self.away_now(now),
            "eta": self.eta.isoformat() if self.eta else None,
            "trips": [t.as_dict() for t in self.upcoming(now)],
            "plan": self.plan(now),
            "devices": [
                {"entity_id": e, "name": self.name(e), **dev}
                for e, dev in self.devices().items()
            ],
            "history": list(reversed(self.history)),
            "saving": self.saving_summary(),
            "water": {
                "mode": self.option(OPT_VAC_WATER),
                "boost": self.water.get("boost"),
                "last_full": self.water.get("last_full"),
                "spot": self.rotation.price_settings().agreement == "spot",
                "blocks": self._water_blocks(now),
            },
            "configured": {
                "calendar": self.data.get(CONF_VAC_CALENDAR),
                "extra": self.data.get(CONF_VAC_EXTRA) or [],
                "keyword": self.data.get(CONF_VAC_KEYWORD) or "ferie",
                "persons": self.data.get(CONF_VAC_PERSONS) or [],
                "proximity": self.data.get(CONF_VAC_PROXIMITY) or [],
            },
            "domain": DOMAIN,
        }
