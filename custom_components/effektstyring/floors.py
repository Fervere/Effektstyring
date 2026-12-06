"""Gulvvarme som veksler: to gulv skal helst ikke varme samtidig.

Termostatene styrer seg selv. Hver gulvvarme lærer hvor lenge den varmer og
hvor lenge den står av. Mens én varmer, regnes det ut når de andre ventes å
starte. Faller det innenfor varmeperioden pluss luft (så mye som varmetiden
pleier å variere), senkes settpunktet LOWER grader litt før (så mye som
pausen pleier å variere), og settes tilbake straks den første er ferdig.
Ellers gjøres ingenting. Starter en likevel mens en annen
varmer, senkes den med en gang (effektsensoren følges direkte).

Den som har ventet går først neste gang. Ingen venter mer enn MAX_WAIT, og
ikke hvis gulvet er mer enn COLD under settpunktet.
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

_LOGGER = logging.getLogger(__name__)

ON_W = 100.0
LOWER = 2.0  # grader
COLD = 1.0  # grader under settpunktet: får gå uansett
MAX_WAIT = timedelta(minutes=60)
MAX_REMAINING = timedelta(minutes=45)
DEFAULT_RUN = 50.0  # min før noe er lært
# Luften rundt en varmeperiode og hvor tidlig det senkes, regnes ut fra hvor
# mye varmetiden og pausen pleier å variere (median avvik). Disse gjelder til
# det er lært, og som grenser.
BUFFER = timedelta(minutes=5)
BUFFER_MIN, BUFFER_MAX = timedelta(minutes=1), timedelta(minutes=10)
LEAD = timedelta(minutes=10)
LEAD_MIN, LEAD_MAX = timedelta(minutes=2), timedelta(minutes=15)
CONFIRM_WITHIN = timedelta(minutes=3)  # termostaten melder nytt settpunkt innen
RELEASE_AFTER = timedelta(minutes=1)
# Bytte: har et gulv ventet så lenge at det ventes å ha falt SWAP_DROP grader
# (lært nedkjøling), byttes det med det som varmer
SWAP_DROP = 0.5  # grader
SWAP_DEFAULT = timedelta(minutes=30)  # før nedkjølingen er lært
SWAP_MIN, SWAP_MAX = timedelta(minutes=15), timedelta(minutes=60)
COOL_MIN_OFF = timedelta(
    minutes=20
)  # kortere av-perioder gir for usikker måling  # den andre er ferdig: bare la effekten falle
KEEP_RUNS = 10
KEEP_DAYS = 14


@dataclass
class Floor:
    """Én gulvvarme."""

    entity_id: str
    source: str | None
    heating: bool = False
    since: datetime | None = None
    runs: list[float] = field(default_factory=list)  # minutter per varmeperiode
    restore: float | None = None  # settpunktet før vi senket
    lowered_to: float | None = None
    waiting_since: datetime | None = None
    priority: bool = False  # har ventet: går først neste gang
    peak: float = 0.0  # høyeste målte effekt (W)
    offs: list[float] = field(default_factory=list)  # minutter av mellom periodene
    held_off: bool = False  # har vært senket i denne av-perioden (teller ikke)
    others_done: datetime | None = None  # når ingen andre varmet lenger
    cools: list[float] = field(default_factory=list)  # °C per time mens den står av
    off_temp: float | None = None  # gulvtemperatur da den sluttet å varme

    @property
    def expected_run(self) -> float:
        """Vanlig varmeperiode i minutter (median av de siste)."""
        return median(self.runs) if len(self.runs) >= 3 else DEFAULT_RUN

    @property
    def expected_off(self) -> float | None:
        """Vanlig tid av mellom periodene (None til det er lært)."""
        return median(self.offs) if len(self.offs) >= 3 else None

    @staticmethod
    def _spread(values: list[float]) -> float | None:
        """Median avvik fra medianen (minutter)."""
        if len(values) < 3:
            return None
        mid = median(values)
        return median(abs(v - mid) for v in values)

    @property
    def run_buffer(self) -> timedelta:
        """Luft rundt varmeperioden: så mye som varmetiden pleier å variere."""
        spread = self._spread(self.runs)
        if spread is None:
            return BUFFER
        return min(BUFFER_MAX, max(BUFFER_MIN, timedelta(minutes=2 * spread)))

    @property
    def lead(self) -> timedelta:
        """Hvor tidlig den senkes før ventet start: så mye som pausen varierer."""
        spread = self._spread(self.offs)
        if spread is None:
            return LEAD
        return min(LEAD_MAX, max(LEAD_MIN, timedelta(minutes=2 * spread)))

    @property
    def cool_rate(self) -> float | None:
        """Hvor fort gulvet faller når det ikke varmer (°C/t), lært."""
        return median(self.cools) if len(self.cools) >= 3 else None

    @property
    def swap_after(self) -> timedelta:
        """Hvor lenge det kan vente før det byttes: til det ventes å ha falt litt."""
        rate = self.cool_rate
        if not rate or rate <= 0:
            return SWAP_DEFAULT
        wait = timedelta(hours=SWAP_DROP / rate)
        return min(SWAP_MAX, max(SWAP_MIN, wait))

    def next_start(self) -> datetime | None:
        """Når den ventes å starte igjen (står av nå)."""
        off = self.expected_off
        if self.heating or self.since is None or off is None:
            return None
        return self.since + timedelta(minutes=off)


class FloorAlternator:
    """Vekslingen og statistikken."""

    def __init__(self, hass: HomeAssistant, floors: dict[str, str | None]) -> None:
        """Gulvvarmene med effektsensor."""
        self.hass = hass
        self.floors = {e: Floor(e, s) for e, s in floors.items() if s}
        self._last: datetime | None = None
        self._lock = asyncio.Lock()
        self.cold = COLD  # grader under vanlig settpunkt før den får gå (innstilling)
        self._day: str | None = None
        self.overlap_today = 0.0  # s med to eller flere samtidig
        self.waited_today = 0.0  # s med ventende gulv
        self.days: dict[str, dict[str, float]] = {}  # dato: {"overlap", "waited"} min
        # Kalles når varmetiden for en gulvvarme er lært på nytt (entitet, minutter)
        self.on_learn: Callable[[str, float], None] | None = None

    @property
    def possible(self) -> bool:
        """Minst to gulv med effektsensor."""
        return len(self.floors) >= 2

    def normal(self, entity_id: str) -> float | None:
        """Settpunktet før vi senket (None når det ikke er senket)."""
        f = self.floors.get(entity_id)
        return f.restore if f is not None and f.lowered_to is not None else None

    def _power(self, source: str | None) -> float | None:
        state = self.hass.states.get(source) if source else None
        try:
            return float(state.state) if state is not None else None
        except ValueError:
            return None

    def _attr(self, entity_id: str, attr: str) -> float | None:
        state = self.hass.states.get(entity_id)
        try:
            return float(state.attributes.get(attr)) if state is not None else None
        except TypeError, ValueError:
            return None

    def _available(self, entity_id: str) -> bool:
        state = self.hass.states.get(entity_id)
        return state is not None and state.state not in ("unavailable", "unknown")

    async def _set(self, entity_id: str, value: float) -> bool:
        """Sett settpunktet. False når det ikke gikk (prøves igjen neste gang)."""
        try:
            await self.hass.services.async_call(
                "climate",
                "set_temperature",
                {ATTR_ENTITY_ID: entity_id, "temperature": value},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Kunne ikke sette %s til %s: %s", entity_id, value, err)
            return False
        return True

    def _roll_day(self, now: datetime) -> None:
        today = dt_util.as_local(now).date().isoformat()
        if self._day is None:
            self._day = today
        if today != self._day:
            self.days[self._day] = {
                "overlap": round(self.overlap_today / 60),
                "waited": round(self.waited_today / 60),
            }
            self.days = dict(sorted(self.days.items())[-KEEP_DAYS:])
            self.overlap_today = self.waited_today = 0.0
            self._day = today

    async def async_step(
        self, now: datetime, enabled: bool, skip: set[str] | frozenset = frozenset()
    ) -> None:
        """Hvert minutt og når en effektsensor endrer seg. skip: ferien styrer."""
        if not self.floors:
            return
        async with self._lock:
            await self._step(now, enabled, skip)

    async def _step(
        self, now: datetime, enabled: bool, skip: set[str] | frozenset
    ) -> None:
        self._roll_day(now)
        dt = (
            min(max((now - self._last).total_seconds(), 0.0), 300.0)
            if self._last
            else 0.0
        )
        self._last = now
        for f in self.floors.values():
            power = self._power(f.source)
            if power is None:
                continue  # sensoren er borte et øyeblikk (omstart): ingen endring
            if power > f.peak:
                f.peak = power
            heating = power >= ON_W
            if heating != f.heating:
                temp = self._attr(f.entity_id, "current_temperature")
                if heating and f.off_temp is not None and f.since is not None:
                    hours = (now - f.since).total_seconds() / 3600
                    if (
                        temp is not None
                        and now - f.since >= COOL_MIN_OFF
                        and f.off_temp - temp > 0
                    ):
                        rate = round((f.off_temp - temp) / hours, 2)
                        if 0 < rate < 10:
                            f.cools = [*f.cools, rate][-KEEP_RUNS:]
                f.off_temp = temp if not heating else None
                if (
                    not f.heating
                    and f.since is not None
                    and not f.held_off
                    and f.lowered_to is None
                ):
                    off = (now - f.since).total_seconds() / 60
                    if 5 <= off <= 600:
                        f.offs = [*f.offs, round(off, 1)][-KEEP_RUNS:]
                if heating:
                    f.held_off = False
                if f.heating and f.since is not None and f.lowered_to is None:
                    minutes = (now - f.since).total_seconds() / 60
                    if 5 <= minutes <= 240:
                        f.runs = [*f.runs, round(minutes, 1)][-KEEP_RUNS:]
                        if self.on_learn is not None:
                            self.on_learn(f.entity_id, f.expected_run)
                    f.priority = False  # fikk gå ferdig
                f.heating = heating
                f.since = now
        if sum(1 for f in self.floors.values() if f.heating) >= 2:
            self.overlap_today += dt
        for f in self.floors.values():
            if f.lowered_to is not None:
                self.waited_today += dt
        # Ferien styrer: glem vår senking uten å sette tilbake
        for entity_id in skip:
            f = self.floors.get(entity_id)
            if f is not None and f.lowered_to is not None:
                f.restore = f.lowered_to = f.waiting_since = None
        if not enabled or not self.possible:
            await self.async_restore_all()
            return
        await self._release(now)
        await self._hold(now, skip)
        await self._plan(now, skip)

    async def _release(self, now: datetime) -> None:
        for f in self.floors.values():
            if f.lowered_to is None:
                continue
            if not self._available(f.entity_id):
                continue  # termostaten er borte: vent, husk settpunktet
            setpoint = self._attr(f.entity_id, "temperature")
            if setpoint is not None and abs(setpoint - f.lowered_to) > 0.05:
                fresh = (
                    f.waiting_since is not None
                    and now - f.waiting_since < CONFIRM_WITHIN
                    and f.restore is not None
                    and abs(setpoint - f.restore) <= 0.05
                )
                if fresh:
                    continue  # termostaten har ikke meldt det nye settpunktet ennå
                # Noen har endret settpunktet (eller det kom aldri fram): deres
                # verdi gjelder, vi slipper taket
                f.restore = f.lowered_to = f.waiting_since = f.others_done = None
                continue
            others = any(o.heating for o in self.floors.values() if o is not f)
            if others:
                f.others_done = None
            elif f.others_done is None:
                f.others_done = now
            # Den andre er ferdig: et øyeblikk så effekten har falt
            done = f.others_done is not None and now - f.others_done >= RELEASE_AFTER
            temp = self._attr(f.entity_id, "current_temperature")
            cold = (
                temp is not None
                and f.restore is not None
                and temp < f.restore - self.cold
            )
            waited = f.waiting_since is not None and now - f.waiting_since >= MAX_WAIT
            if (
                others
                and not (done or waited or cold)
                and f.waiting_since is not None
                and now - f.waiting_since >= f.swap_after
            ):
                # Har ventet lenge nok: bytt med den som varmer
                for o in self.floors.values():
                    if o is not f and o.heating and o.lowered_to is None:
                        await self._lower(o, now)
                if not any(
                    o.heating and o.lowered_to is None
                    for o in self.floors.values()
                    if o is not f
                ):
                    done = True
            if (done or waited or cold) and await self._set(f.entity_id, f.restore):
                f.restore = f.lowered_to = f.waiting_since = f.others_done = None
                f.priority = True

    async def _lower(self, f: Floor, now: datetime) -> bool:
        setpoint = self._attr(f.entity_id, "temperature")
        if setpoint is None:
            return False
        temp = self._attr(f.entity_id, "current_temperature")
        if temp is not None and temp < setpoint - self.cold:
            return False  # kaldt gulv: får gå
        if not await self._set(f.entity_id, setpoint - LOWER):
            return False
        f.restore = setpoint
        f.lowered_to = setpoint - LOWER
        f.waiting_since = now
        f.others_done = None
        if not f.heating:
            f.held_off = True
        return True

    async def _plan(self, now: datetime, skip: set[str] | frozenset) -> None:
        """Senk på forhånd den som ventes å starte mens en annen varmer."""
        running = [
            f
            for f in self.floors.values()
            if f.heating and f.lowered_to is None and f.entity_id not in skip
        ]
        if len(running) != 1:
            return
        a = running[0]
        end = (a.since or now) + timedelta(minutes=a.expected_run)
        for b in self.floors.values():
            if b is a or b.heating or b.lowered_to is not None or b.entity_id in skip:
                continue
            start = b.next_start()
            if start is None:
                continue
            # Ventes å starte før den andre er ferdig (med lært luft), og snart
            if start <= end + a.run_buffer and start - now <= b.lead:
                if end - now > MAX_WAIT:
                    continue  # den andre går for lenge: ikke vent
                await self._lower(b, now)

    async def _hold(self, now: datetime, skip: set[str] | frozenset) -> None:
        heating = [
            f
            for f in self.floors.values()
            if f.heating and f.lowered_to is None and f.entity_id not in skip
        ]
        if len(heating) < 2:
            return
        candidates = [f for f in heating if not f.priority] or heating
        victim = max(candidates, key=lambda f: f.since or now)
        others = [o for o in heating if o is not victim]
        remaining = max(
            timedelta(minutes=o.expected_run) - (now - (o.since or now)) for o in others
        )
        if remaining > MAX_REMAINING:
            return
        await self._lower(victim, now)

    async def async_set_normal(self, entity_id: str, value: float) -> bool:
        """Nytt vanlig settpunkt. Venter gulvet, holdes det senket til det får tur."""
        async with self._lock:
            state = self.hass.states.get(entity_id)
            step = (state.attributes.get("target_temp_step") if state else None) or 0.5
            value = round(round(value / step) * step, 2)
            f = self.floors.get(entity_id)
            if f is not None and f.lowered_to is not None:
                if not await self._set(entity_id, value - LOWER):
                    return False
                f.restore = value
                f.lowered_to = value - LOWER
                return True
            return await self._set(entity_id, value)

    async def async_restore_all(self) -> None:
        """Sett tilbake alt vi har senket."""
        for f in self.floors.values():
            if f.lowered_to is not None and f.restore is not None:
                setpoint = self._attr(f.entity_id, "temperature")
                if (
                    setpoint is None or abs(setpoint - f.lowered_to) <= 0.05
                ) and not await self._set(f.entity_id, f.restore):
                    continue  # gikk ikke: husk det, prøv igjen senere
            f.restore = f.lowered_to = f.waiting_since = None

    def info(self) -> dict[str, Any]:
        """Til siden."""
        return {
            "possible": self.possible,
            "overlap_today": round(self.overlap_today / 60),
            "waited_today": round(self.waited_today / 60),
            "days": self.days,
            "floors": {
                f.entity_id: {
                    "waiting": f.lowered_to is not None,
                    "waiting_since": f.waiting_since.isoformat()
                    if f.waiting_since
                    else None,
                    "expected_run": round(f.expected_run),
                    "expected_off": None
                    if f.expected_off is None
                    else round(f.expected_off),
                    "next_start": f.next_start().isoformat()
                    if f.next_start()
                    else None,
                    "buffer": round(f.run_buffer.total_seconds() / 60),
                    "cool_rate": f.cool_rate,
                    "cools": len(f.cools),
                    "swap_after": round(f.swap_after.total_seconds() / 60),
                    "lead": round(f.lead.total_seconds() / 60),
                    "runs": len(f.runs),
                    "run_list": f.runs,
                    "priority": f.priority,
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
            "days": self.days,
            "floors": {
                f.entity_id: {
                    "runs": f.runs,
                    "restore": f.restore,
                    "lowered_to": f.lowered_to,
                    "waiting_since": f.waiting_since.isoformat()
                    if f.waiting_since
                    else None,
                    "priority": f.priority,
                    "peak": f.peak,
                    "offs": f.offs,
                    "cools": f.cools,
                }
                for f in self.floors.values()
            },
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fra lagring."""
        data = data or {}
        self._day = data.get("day")
        self.overlap_today = float(data.get("overlap_today") or 0.0)
        self.waited_today = float(data.get("waited_today") or 0.0)
        self.days = dict(data.get("days") or {})
        for entity_id, item in (data.get("floors") or {}).items():
            f = self.floors.get(entity_id)
            if f is None:
                continue
            f.runs = [float(x) for x in item.get("runs") or []][-KEEP_RUNS:]
            f.restore = item.get("restore")
            f.lowered_to = item.get("lowered_to")
            since = dt_util.parse_datetime(str(item.get("waiting_since") or ""))
            f.waiting_since = dt_util.as_utc(since) if since else None
            f.priority = bool(item.get("priority"))
            f.peak = float(item.get("peak") or 0.0)
            f.offs = [float(x) for x in item.get("offs") or []][-KEEP_RUNS:]
            f.cools = [float(x) for x in item.get("cools") or []][-KEEP_RUNS:]
            if f.lowered_to is None or f.restore is None:
                f.restore = f.lowered_to = f.waiting_since = None
