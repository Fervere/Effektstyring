"""Gulvvarme som veksler: to gulv skal helst ikke varme samtidig.

Hvert gulv har en fast temperatur som Effektstyring husker: den du har valgt
på siden eller på termostaten. Endres termostaten av noen andre enn oss, blir
det den nye faste temperaturen.

To regler, samme virkemiddel (senke LOWER grader under den faste temperaturen):
- Tur: varmer ett gulv og et annet starter også, venter det siste.
- Effekttopp: ser timen ut til å gå over timesgrensen, venter gulvet som
  startet sist, til det er plass i timen (ofte neste time).
Gulvet settes tilbake når grunnen er borte, når det har ventet så lenge at
det ventes å ha falt SWAP_DROP grader (lært nedkjøling), eller når det er mer
enn `cold` grader under. Den som har ventet, går først neste gang.

Varmetid, hviletid og nedkjøling læres og vises på Læring-siden.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from statistics import median
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .pacer import Pacer

_LOGGER = logging.getLogger(__name__)

ON_W = 100.0
LOWER = 2.0  # grader under den faste temperaturen mens den venter
COLD = 1.0  # grader under den faste temperaturen: får gå uansett (innstilling)
SWAP_DROP = 0.5  # grader gulvet kan falle mens det venter
WAIT_DEFAULT = timedelta(minutes=30)  # før nedkjølingen er lært
WAIT_MIN, WAIT_MAX = timedelta(minutes=15), timedelta(minutes=60)
ECHO = timedelta(minutes=3)  # så lenge termostaten kan bruke på å melde tilbake
TOLERANCE = 0.05
COOL_MIN_OFF = timedelta(minutes=20)  # kortere pauser gir for usikker nedkjøling
# Forrang gjelder bare om gulvet faktisk vil varme snart etter at det slapp inn
PRIORITY_GRACE = timedelta(minutes=10)
RESTORE_TRIES = 3  # så mange ganger vi setter tilbake vårt eget senkede settpunkt
PEAK_MIN_LEFT = timedelta(minutes=5)  # mindre igjen av timen: ikke vits å senke
PEAK_MARGIN = 0.1  # kWh: plass som må til før et gulv slipper inn igjen
DEFAULT_RUN = 50.0  # min varmetid før noe er lært
KEEP_RUNS = 10
KEEP_DAYS = 14


@dataclass
class Peak:
    """Timen akkurat nå, for å la gulv vente ved effekttopp.

    Regner med gulvets lærte varmetid: et gulv som bare trenger 20 min, teller
    20 min, ikke resten av timen. Samme regel for å senke og slippe inn (med
    PEAK_MARGIN imellom), så det ikke går av og på.
    """

    limit: float  # kWh i timen
    projected: float  # kWh ved timens slutt med dagens effekt
    hour_end: datetime

    def left(self, now: datetime) -> timedelta:
        """Igjen av timen."""
        return max(self.hour_end - now, timedelta(0))

    def _hours(self, now: datetime) -> float:
        return self.left(now).total_seconds() / 3600

    def without(self, f: Floor, now: datetime) -> float:
        """Timen uten dette gulvet."""
        return self.projected - max(f.power, 0.0) / 1000 * self._hours(now)

    def need(self, f: Floor, now: datetime) -> float:
        """kWh gulvet bruker resten av timen (lært varmetid)."""
        ran = (
            (now - f.since).total_seconds() / 60
            if f.heating and not f.waiting and f.since
            else 0.0
        )
        minutes = min(self._hours(now) * 60, max(f.expected_run - ran, 5.0))
        return max(f.peak, f.power, 0.0) / 1000 * minutes / 60

    def too_much(self, f: Floor, now: datetime) -> bool:
        """Gulvet gjør at timen går over grensen."""
        return (
            self.left(now) >= PEAK_MIN_LEFT
            and self.without(f, now) + self.need(f, now) > self.limit
        )

    def fits(self, f: Floor, now: datetime, added: float = 0.0) -> bool:
        """Det er plass til gulvet i timen (med margin)."""
        return (
            self.without(f, now) + added + self.need(f, now) + PEAK_MARGIN <= self.limit
        )


@dataclass
class Floor:
    """Én gulvvarme."""

    entity_id: str
    source: str | None
    normal: float | None = None  # den faste temperaturen
    waiting_since: datetime | None = None  # senket nå
    sent: float | None = None  # det vi sendte sist
    sent_at: datetime | None = None
    echo: float | None = None  # det termostaten meldte tilbake (avrundet)
    priority: bool = False  # har ventet: går først neste gang
    priority_at: datetime | None = None  # når den slapp inn (nyeste vinner)
    reason: str | None = None  # hvorfor den venter: "turn" eller "peak"
    lowered_to: float | None = None  # settpunktet mens den venter
    restore_tries: int = 0  # tilbakesettinger av vårt eget senkede settpunkt
    free: bool = False  # nettopp justert for hånd: senkes ikke før den er ferdig
    heating: bool = False
    since: datetime | None = None
    peak: float = 0.0  # høyeste målte effekt (W)
    power: float = 0.0  # effekt nå (W)
    held_off: bool = False  # har ventet i denne pausen (hviletiden teller ikke)
    off_temp: float | None = None  # gulvtemperatur da den sluttet å varme
    runs: list[float] = field(default_factory=list)  # min per varmeperiode
    offs: list[float] = field(default_factory=list)  # min av mellom periodene
    cools: list[float] = field(default_factory=list)  # °C per time av

    @property
    def waiting(self) -> bool:
        """Senket og venter på tur."""
        return self.waiting_since is not None

    @property
    def low(self) -> float | None:
        """Settpunktet mens den venter."""
        if self.lowered_to is not None:
            return self.lowered_to
        return self.normal - LOWER if self.normal is not None else None

    @property
    def expected_run(self) -> float:
        """Vanlig varmetid i minutter (median av de siste)."""
        return median(self.runs) if len(self.runs) >= 3 else DEFAULT_RUN

    @property
    def expected_off(self) -> float | None:
        """Vanlig tid av mellom periodene (None til det er lært)."""
        return median(self.offs) if len(self.offs) >= 3 else None

    @property
    def cool_rate(self) -> float | None:
        """Hvor fort gulvet faller når det ikke varmer (°C/t), lært."""
        return median(self.cools) if len(self.cools) >= 3 else None

    @property
    def max_wait(self) -> timedelta:
        """Hvor lenge det kan vente: til det ventes å ha falt SWAP_DROP grader."""
        rate = self.cool_rate
        if not rate or rate <= 0:
            return WAIT_DEFAULT
        return min(WAIT_MAX, max(WAIT_MIN, timedelta(hours=SWAP_DROP / rate)))


class FloorAlternator:
    """Vekslingen og læringen."""

    def __init__(
        self,
        hass: HomeAssistant,
        floors: dict[str, str | None],
        pacer: Pacer | None = None,
    ) -> None:
        """Gulvvarmene med effektsensor."""
        self.hass = hass
        self.pacer = pacer or Pacer()
        self.floors = {e: Floor(e, s) for e, s in floors.items() if s}
        self._last: datetime | None = None
        self._lock = asyncio.Lock()
        self._skipped: set[str] = set()
        self.cold = COLD
        self._day: str | None = None
        self.overlap_today = 0.0  # s med to eller flere samtidig
        self.waited_today = 0.0  # s med ventende gulv
        self.peak_waited_today = 0.0  # s med gulv som venter på effekttopp
        self.days: dict[str, dict[str, float]] = {}  # dato: {"overlap", "waited"}
        # Kalles når varmetiden er lært på nytt (entitet, minutter)
        self.on_learn: Callable[[str, float], None] | None = None

    @property
    def possible(self) -> bool:
        """Minst to gulv med effektsensor."""
        return len(self.floors) >= 2

    def normal(self, entity_id: str) -> float | None:
        """Den faste temperaturen."""
        f = self.floors.get(entity_id)
        return f.normal if f is not None else None

    def waiting(self, entity_id: str) -> bool:
        """Senket og venter på tur."""
        f = self.floors.get(entity_id)
        return f is not None and f.waiting

    # ------------------------------------------------------------ hjelpere

    def _state_float(
        self, entity_id: str | None, attr: str | None = None
    ) -> float | None:
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        try:
            return float(state.attributes.get(attr) if attr else state.state)
        except (TypeError, ValueError):
            return None

    def _cold(self, f: Floor) -> bool:
        temp = self._state_float(f.entity_id, "current_temperature")
        return temp is not None and f.normal is not None and temp < f.normal - self.cold

    async def _send(self, f: Floor, value: float, now: datetime) -> bool:
        """Alle endringer går hit: vi husker hva vi sendte."""
        await self.pacer.wait()
        if self.pacer.rush:
            return False  # brannalarm mens vi ventet på tur
        f.sent, f.sent_at, f.echo = value, now, None
        try:
            await self.hass.services.async_call(
                "climate",
                "set_temperature",
                {ATTR_ENTITY_ID: f.entity_id, "temperature": value},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Kunne ikke sette %s til %s: %s", f.entity_id, value, err)
            f.sent = f.sent_at = None
            return False
        return True

    def _low_for(self, f: Floor) -> float | None:
        """Senket settpunkt, ikke under termostatens minste. None: kan ikke senkes."""
        if f.normal is None:
            return None
        low = f.normal - LOWER
        minimum = self._state_float(f.entity_id, "min_temp")
        if minimum is not None:
            low = max(low, minimum)
        return low if low <= f.normal - 0.5 else None

    async def _lower(self, f: Floor, now: datetime, reason: str) -> bool:
        low = self._low_for(f)
        if low is None or self._cold(f):
            return False
        if await self._send(f, low, now):
            f.waiting_since = now
            f.lowered_to = low
            f.reason = reason
            f.priority = False
            f.priority_at = None
            if not f.heating:
                f.held_off = True
            return True
        return False

    async def _release(self, f: Floor, now: datetime) -> None:
        if f.normal is not None and await self._send(f, f.normal, now):
            f.waiting_since = None
            f.reason = None
            f.lowered_to = None
            f.priority = True
            f.priority_at = now

    # ------------------------------------------------------------ læring

    def _learn(self, f: Floor, heating: bool, now: datetime) -> None:
        """Varmetid, hviletid og nedkjøling når gulvet starter eller stopper."""
        temp = self._state_float(f.entity_id, "current_temperature")
        if f.since is not None:
            minutes = (now - f.since).total_seconds() / 60
            if heating:
                # Var av: hviletid og nedkjøling
                if not f.held_off and 5 <= minutes <= 600:
                    f.offs = [*f.offs, round(minutes, 1)][-KEEP_RUNS:]
                if (
                    temp is not None
                    and f.off_temp is not None
                    and now - f.since >= COOL_MIN_OFF
                    and f.off_temp > temp
                ):
                    rate = round((f.off_temp - temp) / (minutes / 60), 2)
                    if 0 < rate < 10:
                        f.cools = [*f.cools, rate][-KEEP_RUNS:]
            elif not f.waiting and 5 <= minutes <= 240:
                # Varmet ferdig uten å bli stoppet: varmetid
                f.runs = [*f.runs, round(minutes, 1)][-KEEP_RUNS:]
                if self.on_learn is not None:
                    self.on_learn(f.entity_id, f.expected_run)
        if heating:
            f.held_off = False
            f.off_temp = None
        else:
            f.off_temp = temp
            f.priority = False  # fikk gå ferdig
            f.priority_at = None
            f.free = False

    # ------------------------------------------------------------ settpunkt

    async def _sync(self, f: Floor, now: datetime) -> None:
        """Les termostaten: en endring som ikke kom fra oss, blir den faste."""
        setpoint = self._state_float(f.entity_id, "temperature")
        if setpoint is None:
            return  # borte et øyeblikk: husk det vi har
        if f.normal is None:
            f.normal = setpoint + (LOWER if f.waiting else 0.0)
            return
        expected = f.low if f.waiting else f.normal
        if expected is not None and abs(setpoint - expected) <= TOLERANCE:
            f.restore_tries = 0
            return
        if f.sent_at is not None and now - f.sent_at < ECHO:
            # Termostaten har ikke meldt tilbake ennå, eller runder av
            if f.sent is not None and abs(setpoint - f.sent) <= 0.5 + TOLERANCE:
                f.echo = setpoint
            return
        if f.echo is not None and abs(setpoint - f.echo) <= TOLERANCE:
            return  # termostaten runder av det vi sendte
        low = f.low
        if not f.waiting and low is not None and abs(setpoint - low) <= TOLERANCE:
            # Vårt eget senkede settpunkt står igjen (tilbakesettingen kom ikke
            # fram, eller omstart før det ble lagret). Det skal aldri bli den nye
            # faste temperaturen, ellers kryper den nedover. Prøv noen ganger,
            # så la det være (vil du ha det lavere, sett det på siden).
            if f.restore_tries < RESTORE_TRIES:
                f.restore_tries += 1
                _LOGGER.info(
                    "%s står fortsatt senket (%s): setter tilbake til %s",
                    f.entity_id,
                    setpoint,
                    f.normal,
                )
                await self._send(f, f.normal, now)
                if f.restore_tries == RESTORE_TRIES:
                    _LOGGER.warning(
                        "%s blir stående på %s selv om vi setter den tilbake til %s",
                        f.entity_id,
                        setpoint,
                        f.normal,
                    )
            return
        # Endret for hånd (eller av en automasjon): det gjelder
        _LOGGER.info("%s endret til %s: ny fast temperatur", f.entity_id, setpoint)
        f.normal = setpoint
        f.waiting_since = None
        f.reason = None
        f.lowered_to = None
        f.restore_tries = 0
        f.free = True
        f.sent = f.sent_at = f.echo = None

    async def async_set_normal(self, entity_id: str, value: float) -> bool:
        """Ny fast temperatur fra siden."""
        async with self._lock:
            f = self.floors.get(entity_id)
            state = self.hass.states.get(entity_id)
            step = (state.attributes.get("target_temp_step") if state else None) or 0.5
            value = round(round(value / step) * step, 2)
            if f is None:
                return False
            f.normal = value
            f.free = True
            now = dt_util.utcnow()
            if f.waiting:
                f.lowered_to = None
                low = self._low_for(f)
                if low is None:
                    f.waiting_since = None
                    f.reason = None
                    return await self._send(f, value, now)
                f.lowered_to = low
                return await self._send(f, low, now)
            return await self._send(f, value, now)

    async def async_set_floors(self, floors: dict[str, str | None]) -> None:
        """Ta gulv inn og ut uten omstart. De som blir, beholder det de har lært."""
        async with self._lock:
            for entity_id in self.floors.keys() - {e for e, s in floors.items() if s}:
                f = self.floors[entity_id]
                if f.waiting:
                    await self._release(f, dt_util.utcnow())
                del self.floors[entity_id]
            for entity_id, source in floors.items():
                if source and entity_id not in self.floors:
                    self.floors[entity_id] = Floor(entity_id, source)

    async def async_restore_all(self) -> None:
        """Sett tilbake alle som venter."""
        now = dt_util.utcnow()
        for f in self.floors.values():
            if f.waiting:
                await self._release(f, now)
                f.priority = False

    # ------------------------------------------------------------ steget

    def _roll_day(self, now: datetime) -> None:
        today = dt_util.as_local(now).date().isoformat()
        if self._day is None:
            self._day = today
        if today != self._day:
            self.days[self._day] = {
                "overlap": round(self.overlap_today / 60),
                "waited": round(self.waited_today / 60),
                "peak": round(self.peak_waited_today / 60),
            }
            self.days = dict(sorted(self.days.items())[-KEEP_DAYS:])
            self.overlap_today = self.waited_today = self.peak_waited_today = 0.0
            self._day = today

    async def async_step(
        self,
        now: datetime,
        enabled: bool,
        skip: set[str] | frozenset = frozenset(),
        peak: Peak | None = None,
    ) -> None:
        """Hvert minutt og når en effektsensor endrer seg.

        enabled: hver sin tur. skip: ferien styrer. peak: timen og grensen, når
        gulvene skal vente ved effekttopp (None: av).
        """
        if not self.floors:
            return
        async with self._lock:
            await self._step(now, enabled, skip, peak)

    async def _step(
        self,
        now: datetime,
        enabled: bool,
        skip: set[str] | frozenset,
        peak: Peak | None = None,
    ) -> None:
        self._roll_day(now)
        dt = (
            min(max((now - self._last).total_seconds(), 0.0), 300.0)
            if self._last
            else 0.0
        )
        self._last = now
        for f in self.floors.values():
            power = self._state_float(f.source)
            if power is None:
                continue  # sensoren er borte et øyeblikk
            f.peak = max(f.peak, power)
            f.power = power
            heating = power >= ON_W
            if heating != f.heating:
                self._learn(f, heating, now)
                f.heating = heating
                f.since = now
        if sum(f.heating for f in self.floors.values()) >= 2:
            self.overlap_today += dt
        self.waited_today += dt * sum(f.waiting for f in self.floors.values())
        self.peak_waited_today += dt * sum(
            f.waiting and f.reason == "peak" for f in self.floors.values()
        )
        for f in self.floors.values():
            # Slapp inn, men ville ikke varme: forrangen er brukt opp
            if (
                f.priority
                and not f.heating
                and f.priority_at is not None
                and now - f.priority_at > PRIORITY_GRACE
            ):
                f.priority = False
                f.priority_at = None

        mine = [f for f in self.floors.values() if f.entity_id not in skip]
        for f in self.floors.values():
            if f.entity_id in skip:
                # Ferien styrer termostaten: vi rører den ikke, og glemmer ventingen
                f.waiting_since = None
                f.reason = None
                f.lowered_to = None
                f.sent = f.sent_at = f.echo = None
            elif f.entity_id in self._skipped and f.normal is not None:
                # Ferien har satt tilbake: gi termostaten tid til å melde det
                f.sent, f.sent_at, f.echo = f.normal, now, None
        self._skipped = set(skip)
        for f in mine:
            await self._sync(f, now)
        turns = enabled and self.possible
        if not turns and peak is None:
            for f in mine:
                if f.waiting:
                    await self._release(f, now)
                    f.priority = False
            return

        # Slipp inn: grunnen er borte, ventet lenge nok, eller for kaldt
        added = 0.0  # kWh fra gulv som slipper inn i samme runde
        for f in mine:
            if not f.waiting:
                continue
            others = turns and any(
                o.heating for o in self.floors.values() if o is not f
            )
            peak_ok = peak is None or peak.fits(f, now, added)
            if (
                (not others and peak_ok)
                or now - f.waiting_since >= f.max_wait
                or self._cold(f)
            ):
                if peak is not None:
                    added += peak.need(f, now)
                await self._release(f, now)
            elif others and peak_ok:
                f.reason = "turn"  # plass i timen, men det andre varmer
            elif not peak_ok:
                f.reason = "peak"

        heating = [f for f in mine if f.heating and not f.waiting]

        # Hold igjen: varmer to samtidig, venter alle unntatt én. Justert for
        # hånd går foran; ellers den som slapp inn sist, ellers den som startet først.
        if turns and len(heating) >= 2:
            free = [f for f in heating if f.free]
            rest = [f for f in heating if not f.free]
            if free:
                losers = [f for f in rest if not f.priority]
            else:
                waited = [f for f in rest if f.priority]
                winner = (
                    max(waited, key=lambda f: f.priority_at or now)
                    if waited
                    else min(rest, key=lambda f: f.since or now)
                )
                losers = [f for f in rest if f is not winner]
            for f in losers:
                await self._lower(f, now, "turn")
            heating = [f for f in heating if not f.waiting]

        # Effekttopp: et gulv gjør at timen går over grensen. Det sist startede
        # av dem venter (ett per runde; neste runde ser om det holdt)
        if peak is not None:
            candidates = [
                f
                for f in heating
                if not f.free
                and not f.priority
                and not self._cold(f)
                and peak.too_much(f, now)
            ]
            if candidates:
                await self._lower(
                    max(candidates, key=lambda f: f.since or now), now, "peak"
                )

    # ------------------------------------------------------------ til siden og lagring

    def info(self) -> dict[str, Any]:
        """Til siden."""
        return {
            "possible": self.possible,
            "overlap_today": round(self.overlap_today / 60),
            "waited_today": round(self.waited_today / 60),
            "peak_today": round(self.peak_waited_today / 60),
            "days": self.days,
            "floors": {
                f.entity_id: {
                    "normal": f.normal,
                    "waiting": f.waiting,
                    "waiting_since": f.waiting_since.isoformat()
                    if f.waiting_since
                    else None,
                    "lowered_to": f.low if f.waiting else None,
                    "reason": f.reason if f.waiting else None,
                    "free": f.free,
                    "priority": f.priority,
                    "expected_run": round(f.expected_run),
                    "expected_off": None
                    if f.expected_off is None
                    else round(f.expected_off),
                    "cool_rate": f.cool_rate,
                    "cools": len(f.cools),
                    "max_wait": round(f.max_wait.total_seconds() / 60),
                    "runs": len(f.runs),
                    "run_list": f.runs,
                }
                for f in self.floors.values()
            },
        }

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "day": self._day,
            "overlap_today": self.overlap_today,
            "waited_today": self.waited_today,
            "peak_waited_today": self.peak_waited_today,
            "days": self.days,
            "floors": {
                f.entity_id: {
                    "normal": f.normal,
                    "waiting_since": f.waiting_since.isoformat()
                    if f.waiting_since
                    else None,
                    "reason": f.reason,
                    "lowered_to": f.lowered_to,
                    "priority": f.priority,
                    "priority_at": f.priority_at.isoformat() if f.priority_at else None,
                    "peak": f.peak,
                    "runs": f.runs,
                    "offs": f.offs,
                    "cools": f.cools,
                }
                for f in self.floors.values()
            },
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fra lagring. Eldre versjoner lagret «restore»/«lowered_to»."""
        data = data or {}
        self._day = data.get("day")
        self.overlap_today = float(data.get("overlap_today") or 0.0)
        self.waited_today = float(data.get("waited_today") or 0.0)
        self.peak_waited_today = float(data.get("peak_waited_today") or 0.0)
        self.days = dict(data.get("days") or {})
        for entity_id, item in (data.get("floors") or {}).items():
            f = self.floors.get(entity_id)
            if f is None:
                continue
            normal = item.get("normal", item.get("restore"))
            f.normal = float(normal) if isinstance(normal, (int, float)) else None
            since = dt_util.parse_datetime(str(item.get("waiting_since") or ""))
            f.waiting_since = dt_util.as_utc(since) if since and f.normal else None
            f.priority = bool(item.get("priority"))
            at = dt_util.parse_datetime(str(item.get("priority_at") or ""))
            f.priority_at = dt_util.as_utc(at) if at else None
            if f.priority and f.priority_at is None:
                f.priority = False  # eldre lagring: forrangen kan være gammel
            f.reason = item.get("reason") if f.waiting_since else None
            if f.waiting_since and f.reason is None:
                f.reason = "turn"
            low = item.get("lowered_to")
            f.lowered_to = (
                float(low)
                if f.waiting_since and isinstance(low, (int, float))
                else None
            )
            f.peak = float(item.get("peak") or 0.0)
            f.runs = [float(x) for x in item.get("runs") or []][-KEEP_RUNS:]
            f.offs = [float(x) for x in item.get("offs") or []][-KEEP_RUNS:]
            f.cools = [float(x) for x in item.get("cools") or []][-KEEP_RUNS:]
