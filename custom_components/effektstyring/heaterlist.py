"""Ovnene i én liste: de med størst avvik under settpunktet slås på først.

Antall ovner som er på begrenses av en effektgrense (W). Hver ovn regnes med
merkeeffekten (lært fra effektsensoren), så grensen holder også når alle
termostatene slår inn samtidig.

Bytte:
- «setpoint»: en ovn står på til den har nådd settpunktet, så får den neste
  plassen.
- «deviation»: i tillegg byttes en ovn ut hvis en annen har minst
  «list_swap_diff» grader mer avvik.

Når en kald ovn venter og det ikke er plass, gir ovner som har nådd
settpunktet (avvik 0 eller mer) fra seg plassen. Termostaten regulerer rundt
settpunktet, så ellers kunne de blitt stående i timevis.

Når noen sover (en bryter eller sensor er på, eller i nattvinduet), kommer
ovnene som er valgt for det (soverom), først. En ovn kan også ha egne
sove-signaler (f.eks. «Baby sover» bare for barnerommet); de gjelder bare den. De gir ikke fra seg plassen, og
mangler de plass, byttes en vanlig ovn ut uten krav om avviksforskjell.

Grensen kan være effekt (W), antall ovner, eller begge (den som nås først).
Effektgrensen kan være fast (W), en andel av den lærte merkeeffekten (%),
automatisk etter det timen tåler (mellom et gulv og et tak i %), eller lært:
en andel som står fast, går opp hver 3. time hvis mange ovner har vært for
kalde mer enn en time, og ned om natten etter et varmt døgn (mellom gulvet og
taket). Er mange ovner
kalde samtidig, kan grensen økes med en boost, så langt timen tåler det.

Hver ovn kan også settes til «alltid på» eller «alltid av». De holdes slik.
Ovner som alltid er på teller med i grensen bare hvis det er valgt.

Minste tid på og av skåner releer og termostater. Laststyringen og
sikringsvernet ligger over dette og kan koble ut alt.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import math
from typing import TYPE_CHECKING, Any

from homeassistant.const import SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.util import dt as dt_util

from .const import (
    CAR_CHARGING_W,
    DOMAIN,
    OPT_COLD_LIMIT,
    OPT_HEATER_CONTROL,
    OPT_LIST_BOOST,
    OPT_LIST_BOOST_VACATION,
    OPT_LIST_BUDGET,
    OPT_LIST_BUDGET_CAR,
    OPT_LIST_BUDGET_CAR_PCT,
    OPT_LIST_BUDGET_MAX_PCT,
    OPT_LIST_BUDGET_MIN_PCT,
    OPT_LIST_BUDGET_MODE,
    OPT_LIST_BUDGET_PCT,
    OPT_LIST_COUNT,
    OPT_LIST_FIXED_COUNTS,
    OPT_LIST_LIMIT,
    OPT_LIST_SWAP,
    OPT_LIST_SWAP_DIFF,
    OPT_NEED,
    OPT_SLEEP_END,
    OPT_SLEEP_ENTITIES,
    OPT_SLEEP_HEATERS,
    OPT_SLEEP_NIGHT,
    OPT_SLEEP_START,
)
from .night_temp import in_window, parse_clock

if TYPE_CHECKING:
    from .controller import Heater, RotationController

_LOGGER = logging.getLogger(__name__)

MIN_ON = 600  # s minst på før den kan slås av for en annen
MIN_OFF = 600  # s minst av før den slås på igjen
ADD_EVERY = 60  # s mellom hver ovn som slås på
WARM_ABOVE = 0.2  # ° over settpunkt: ferdig
RELEASE_AT = 0.0  # ° avvik: gir fra seg plassen når en kald ovn venter
COLD_SWAP_FACTOR = 0.5  # under kulde-grensen holder halve bytteforskjellen
AUTO_MARGIN_W = 500  # W luft under det timen tåler (Automatisk og boost)
AUTO_DROP_W = 300  # W fall før automatisk grense senkes (unngår flimring)
BOOST_ON = 1.0  # ° under settpunkt: teller som kald for boost
BOOST_OFF = 0.5  # ° under settpunkt: boosten holdes til færre er så kalde
BOOST_MIN_COUNT = 2  # minst så mange kalde ovner
BOOST_SHARE = 0.25  # eller denne andelen av ovnene, det som er størst
LEARN_STEP = 5.0  # %-poeng per justering
LEARN_WINDOW_S = 3 * 3600  # opp vurderes hver 3. time
LEARN_UP_S = 3600  # mer enn så lenge med mange kalde ovner i vinduet: opp
LEARN_DOWN_H = 0.25  # under så mange timer i døgnet: ned om natten
QUIET_AFTER = 300  # s uten komfyr, bereder og billading før grensen går opp
WARM_RESERVE_W = 2500  # W til resten av huset når huset varmes opp etter ferie
WATER_ON_W = 200  # over dette varmer berederen


class HeaterList:
    """Styrer ovnene som én liste etter avvik."""

    def __init__(self, rotation: RotationController) -> None:
        """Knytt til rotasjonen."""
        self.rotation = rotation
        self.last_action: str | None = None
        self._changed: dict[str, datetime] = {}
        self._last_add: datetime | None = None
        self._task: asyncio.Task | None = None
        self._auto_w: float | None = None
        self.boosting = False
        self._reserved: str | None = None  # byttet inn, slås på neste steg
        self._again = False  # nytt steg med en gang (ovn byttet ut)
        self.learned_pct: float | None = None  # Lært: andel nå
        self.cold_s = 0.0  # sekunder i døgnet med mange kalde ovner
        self._learn_day: str | None = None
        self._learn_at: datetime | None = None
        self.window_s = 0.0  # kalde sekunder i dette 3-timersvinduet
        self._window_start: datetime | None = None
        self._busy_at: datetime | None = None  # sist noe annet stort var på

    # ------------------------------------------------------------------ verdier

    @property
    def budget_mode(self) -> str:
        """«fixed», «percent» eller «auto»."""
        return str(self.rotation.option(OPT_LIST_BUDGET_MODE) or "fixed")

    @property
    def total_rated(self) -> float:
        """Summen av lært merkeeffekt for ovnene som kan telle i grensen."""
        counts = self.rotation.option(OPT_LIST_FIXED_COUNTS)
        return sum(
            self.rated(h)
            for h in self.rotation.heaters.values()
            if h.mode == "auto" or (counts and h.mode == "on")
        )

    def _pct(self, key: str) -> float:
        return float(self.rotation.option(key) or 0) / 100 * self.total_rated

    @property
    def room(self) -> float | None:
        """Det timen tåler til ovnene (W): tillatt minus resten av huset.

        Resten er huset uten bil og uten ovnene (bereder og annet teller med).
        Uavhengig av hvor mange ovner som står på, så grensen ikke jager seg selv.
        """
        load = self.rotation.load
        if load is None or load.allowed is None or load.base is None:
            return None
        heaters = self.rotation.heater_power or 0.0
        others = max(load.base - heaters, 0.0)
        return max(load.allowed - others - AUTO_MARGIN_W, 0.0)

    @property
    def base_budget(self) -> float:
        """Grensen etter valgt type, uten boost."""
        mode = self.budget_mode
        if mode == "percent":
            return self._pct(OPT_LIST_BUDGET_PCT)
        if mode == "auto":
            if self._auto_w is None:
                return self._pct(OPT_LIST_BUDGET_PCT)
            return self._auto_w
        if mode == "learned":
            return self.learned_share / 100 * self.total_rated
        return float(self.rotation.option(OPT_LIST_BUDGET))

    @property
    def _car_charging(self) -> bool:
        load = self.rotation.load
        return load is not None and load.car_w > CAR_CHARGING_W

    @property
    def warming(self) -> bool:
        """Huset varmes opp etter ferie, og bilen lader ikke: ovnene får mer."""
        return not self._car_charging and self.rotation.vacation.warming

    @property
    def warm_budget(self) -> float:
        """Grensen starttidene til hjemkomst regner med (W).

        Den økte grensen, men ikke mer enn timesgrensen har plass til når resten
        av huset har fått sitt. Aldri under den vanlige.
        """
        base = self.base_budget
        budget = base + self._pct(OPT_LIST_BOOST_VACATION)
        load = self.rotation.load
        limit = load.hour_limit_used if load is not None else None
        if limit:
            budget = min(budget, limit * 1000 - WARM_RESERVE_W)
        return max(budget, base)

    @property
    def _busy(self) -> bool:
        """Komfyren, berederen eller billaderen er på."""
        load = self.rotation.load
        water = load.water.power if load is not None else None
        return (
            self._car_charging
            or self.rotation.cooking.active
            or (water or 0.0) > WATER_ON_W
        )

    @property
    def quiet(self) -> bool:
        """Ingenting annet stort er på, og har ikke vært det på litt."""
        if self._busy:
            return False
        last = self._busy_at
        return (
            last is None or (dt_util.utcnow() - last).total_seconds() >= QUIET_AFTER
        )

    @property
    def boost_max(self) -> float:
        """Det grensen kan økes med nå (W), før det timen tåler."""
        return max(
            self._pct(OPT_LIST_BOOST) if self.quiet else 0.0,
            self._pct(OPT_LIST_BOOST_VACATION) if self.warming else 0.0,
        )

    @property
    def boost_w(self) -> float:
        """Ekstra grense nå (W), så langt timen tåler det."""
        boost = self.boost_max
        room = self.room
        if not self.boosting or boost <= 0 or room is None:
            return 0.0
        return max(min(boost, room - self.base_budget), 0.0)

    @property
    def normal_budget(self) -> float:
        """Effektgrensen for ovnene (W) som vanlig (med boost)."""
        return round(self.base_budget + self.boost_w)

    @property
    def car_budget(self) -> float | None:
        """Lavere grense mens bilen trenger plassen, ellers None."""
        load = self.rotation.load
        if self.budget_mode == "fixed":
            car = float(self.rotation.option(OPT_LIST_BUDGET_CAR) or 0)
        else:
            car = self._pct(OPT_LIST_BUDGET_CAR_PCT)
        if load is None or not load.heat_yield or car <= 0:
            return None
        return min(car, self.normal_budget)

    @property
    def learned_share(self) -> float:
        """Lært andel (%), innenfor gulv og tak."""
        start = float(self.rotation.option(OPT_LIST_BUDGET_PCT) or 0)
        low = float(self.rotation.option(OPT_LIST_BUDGET_MIN_PCT) or 0)
        high = max(float(self.rotation.option(OPT_LIST_BUDGET_MAX_PCT) or 0), low)
        value = self.learned_pct if self.learned_pct is not None else start
        return min(max(value, low), high)

    def _cold_count(self) -> float:
        """Kalde ovner nå (soverom mens noen sover teller dobbelt)."""
        return sum(
            2 if self.priority(h) else 1
            for h in self.rotation.heaters.values()
            if h.mode == "auto"
            and h.available
            and h.deviation is not None
            and h.deviation <= -BOOST_ON
        )

    def _learn(self, now: datetime) -> None:
        """Tell tid med mange kalde ovner, og juster Lært én gang i døgnet."""
        day = dt_util.as_local(now).date().isoformat()
        if self._learn_day is None:
            self._learn_day = day
        if day != self._learn_day:
            self._close_learn_day(now)
            self._learn_day = day
        if self._window_start is None:
            self._window_start = now
        elif (now - self._window_start).total_seconds() >= LEARN_WINDOW_S:
            if self.window_s > LEARN_UP_S:
                self._adjust(
                    LEARN_STEP,
                    f"{self.window_s / 3600:.1f} t med mange kalde ovner siste 3 timer",
                    now,
                )
            self.window_s = 0.0
            self._window_start = now
        last, self._learn_at = self._learn_at, now
        if last is None:
            return
        seconds = (now - last).total_seconds()
        if not 0 < seconds <= 300:
            return
        auto = [h for h in self.rotation.heaters.values() if h.mode == "auto"]
        need = max(BOOST_MIN_COUNT, math.ceil(BOOST_SHARE * len(auto)))
        if self._cold_count() >= need:
            self.cold_s += seconds
            self.window_s += seconds

    def _pause_learn(self, now: datetime) -> None:
        """Start på nytt etterpå, så pausen ikke teller som et varmt døgn."""
        if self.rotation.vacation.active(now):
            self.cold_s = self.window_s = 0.0
            self._window_start = self._learn_day = None
        self._learn_at = None

    def _close_learn_day(self, now: datetime) -> None:
        """Om natten: ned etter et varmt døgn."""
        hours = self.cold_s / 3600
        self.cold_s = 0.0
        if hours < LEARN_DOWN_H:
            self._adjust(
                -LEARN_STEP, f"bare {hours:.1f} t med mange kalde ovner i går", now
            )

    def _adjust(self, step: float, why: str, now: datetime) -> None:
        if self.budget_mode != "learned":
            return
        before = self.learned_share
        self.learned_pct = before + step
        after = self.learned_pct = self.learned_share  # innenfor gulv og tak
        if after != before:
            self.rotation.learn.note(
                "heaters", "Effektgrense for ovnene", before, after, "%", why, now
            )
            self.rotation._save()

    def learn_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "pct": self.learned_pct,
            "cold_s": round(self.cold_s),
            "window_s": round(self.window_s),
            "window_start": self._window_start.isoformat()
            if self._window_start
            else None,
            "day": self._learn_day,
        }

    def restore_learn(self, data: dict[str, Any] | None) -> None:
        """Fra lagring."""
        data = data or {}
        pct = data.get("pct")
        self.learned_pct = float(pct) if pct is not None else None
        self.cold_s = float(data.get("cold_s") or 0)
        self._learn_day = data.get("day")
        self.window_s = float(data.get("window_s") or 0)
        ws = dt_util.parse_datetime(str(data.get("window_start") or ""))
        self._window_start = dt_util.as_utc(ws) if ws else None

    def _update_budget(self) -> None:
        """Automatisk grense og boost, med litt treghet så det ikke flimrer."""
        if self._busy:
            self._busy_at = dt_util.utcnow()
        if self.budget_mode == "auto":
            room = self.room
            if room is None:
                self._auto_w = None
            else:
                low = self._pct(OPT_LIST_BUDGET_MIN_PCT)
                high = max(self._pct(OPT_LIST_BUDGET_MAX_PCT), low)
                new = min(max(room, low), high)
                if (
                    self._auto_w is None
                    or new > self._auto_w
                    or new < self._auto_w - AUTO_DROP_W
                    or new <= low
                ):
                    self._auto_w = round(new)
        else:
            self._auto_w = None
        auto = [
            h
            for h in self.rotation.heaters.values()
            if h.mode == "auto" and h.available and h.deviation is not None
        ]
        need = max(BOOST_MIN_COUNT, math.ceil(BOOST_SHARE * len(auto)))
        limit = BOOST_OFF if self.boosting else BOOST_ON
        cold = sum(1 for h in auto if h.deviation <= -limit)
        self.boosting = cold >= need

    @property
    def budget(self) -> float:
        """Effektgrensen for ovnene (W) akkurat nå."""
        car = self.car_budget
        return self.normal_budget if car is None else car

    def is_cold(self, heater: Heater) -> bool:
        """Under kulde-grensen: slipper inn selv når bilen har fått plassen."""
        cold = float(self.rotation.option(OPT_COLD_LIMIT) or 0)
        return cold > 0 and heater.deviation is not None and heater.deviation <= -cold

    @property
    def limit_mode(self) -> str:
        """«power», «count» eller «both»."""
        return str(self.rotation.option(OPT_LIST_LIMIT) or "power")

    @property
    def max_count(self) -> int:
        """Høyeste antall ovner på."""
        return int(float(self.rotation.option(OPT_LIST_COUNT)))

    def fits(self, heaters: list[Heater], fixed: list[Heater]) -> bool:
        """Er disse ovnene (pluss de faste, hvis de teller) innenfor grensen?"""
        counted = list(heaters)
        if self.rotation.option(OPT_LIST_FIXED_COUNTS):
            counted += fixed
        # Lager mat: ovnene deler det komfyren og resten av huset ikke trenger
        cooking = self.rotation.cooking.heater_budget
        if cooking is not None:
            exempt = self.rotation.cooking.exempt
            keep = sum(self.rated(h) for h in heaters if exempt(h))
            if sum(self.rated(h) for h in heaters) > max(cooking, keep):
                return False
        mode = self.limit_mode
        if mode in ("power", "both"):
            total = sum(self.rated(h) for h in counted)
            limit = self.normal_budget
            car = self.car_budget
            if car is not None:
                # Kalde ovner får plass likevel, de andre deler det som er igjen
                cold = sum(self.rated(h) for h in counted if self.is_cold(h))
                limit = min(limit, max(car, cold))
            if total > limit:
                return False
        return not (mode in ("count", "both") and len(counted) > self.max_count)

    def rated(self, heater: Heater) -> float:
        """Merkeeffekt, ellers snittet av de kjente, ellers 1000 W."""
        if heater.max_power:
            return heater.max_power
        known = [h.max_power for h in self.rotation.heaters.values() if h.max_power]
        return sum(known) / len(known) if known else 1000.0

    def is_on(self, entity_id: str) -> bool:
        """Står på (alt annet enn av)."""
        state = self.rotation.hass.states.get(entity_id)
        if state is None or state.state in ("off", "unavailable", "unknown"):
            return False
        heater = self.rotation.heaters.get(entity_id)
        # Senk-styring: termostaten står på, men listen har senket den = av
        return not (
            heater is not None and heater.control == "setpoint" and heater.lowered
        )

    def is_powered(self, entity_id: str) -> bool:
        """Termostaten står på (også senket)."""
        state = self.rotation.hass.states.get(entity_id)
        return state is not None and state.state not in (
            "off",
            "unavailable",
            "unknown",
        )

    @property
    def on(self) -> list[str]:
        """Ovnene som er på nå."""
        return [e for e in self.rotation.heaters if self.is_on(e)]

    @property
    def used(self) -> float:
        """Merkeeffekten til ovnene som teller i grensen og er på."""
        counts = self.rotation.option(OPT_LIST_FIXED_COUNTS)
        return sum(
            self.rated(h)
            for e in self.on
            if (h := self.rotation.heaters[e]).mode == "auto" or counts
        )

    @property
    def sleeping(self) -> bool:
        """Noen sover: en valgt bryter/sensor er på, eller nattvinduet."""
        return self.sleep_signal_on or self.night_window

    @property
    def sleep_signal_on(self) -> bool:
        """En av de felles «Noen sover»-bryterne/sensorene er på."""
        for entity_id in self.rotation.option(OPT_SLEEP_ENTITIES) or []:
            state = self.rotation.hass.states.get(entity_id)
            if state is not None and state.state == "on":
                return True
        return False

    @property
    def night_window(self) -> bool:
        """Innenfor nattvinduet (hvis det teller som søvn)."""
        if not self.rotation.option(OPT_SLEEP_NIGHT):
            return False
        start = parse_clock(self.rotation.option(OPT_SLEEP_START))
        end = parse_clock(self.rotation.option(OPT_SLEEP_END))
        if start is None or end is None:
            return False
        return in_window(dt_util.now().time(), start, end)

    def sleep_signals(self, entity_id: str) -> list[str]:
        """Egne sove-signaler for én ovn (Styring per ovn)."""
        settings = self.rotation.option(OPT_HEATER_CONTROL) or {}
        return list((settings.get(entity_id) or {}).get("sleep") or [])

    def priority(self, heater: Heater) -> bool:
        """Soverom mens noen sover.

        Egne signaler for ovnen («Sover når»), ellers de felles signalene for
        de valgte soverommene. Har ovnen egne signaler, gjelder ikke de felles
        for den, bare nattvinduet.
        """
        own = self.sleep_signals(heater.entity_id)
        for entity_id in own:
            state = self.rotation.hass.states.get(entity_id)
            if state is not None and state.state == "on":
                return True
        chosen = self.rotation.option(OPT_SLEEP_HEATERS) or []
        if heater.entity_id not in chosen:
            return False
        if own:
            # Egne signaler erstatter de felles («Baby sover» gjelder ikke
            # rommet til en som har sitt eget); nattvinduet gjelder fortsatt
            return self.night_window
        return self.sleeping

    def ranked(self) -> list[Heater]:
        """Alle ovner, soverom først når noen sover, så størst avvik under settpunkt."""
        return sorted(
            self.rotation.heaters.values(),
            key=lambda h: (
                not self.priority(h),
                h.deviation if h.deviation is not None else 99,
            ),
        )

    def _since(self, entity_id: str, now: datetime) -> float:
        changed = self._changed.get(entity_id)
        return (now - changed).total_seconds() if changed else 1e9

    def needs_heat(self, heater: Heater) -> bool:
        """Under settpunkt med minst terskelen."""
        need = float(self.rotation.option(OPT_NEED))
        return (
            heater.mode == "auto"
            and not heater.held_off
            and heater.available
            and heater.deviation is not None
            and heater.deviation <= -need
        )

    def as_dict(self) -> dict[str, str]:
        """Siste bytte per ovn, til lagring."""
        return {e: t.isoformat() for e, t in self._changed.items()}

    def restore(self, data: dict[str, str]) -> None:
        """Minste tid på og av gjelder også etter omstart."""
        for entity_id, value in (data or {}).items():
            parsed = dt_util.parse_datetime(str(value))
            if parsed is not None and entity_id in self.rotation.heaters:
                self._changed[entity_id] = dt_util.as_utc(parsed)

    # ------------------------------------------------------------------ kjøring

    def request(self) -> None:
        """Vurder på nytt (kalles hvert minutt og når noe endres)."""
        r = self.rotation
        if (
            not r.auto("heaters")
            and not r.fire
            and not any(h.hot for h in r.heaters.values())
        ):
            return
        if self._task is not None and not self._task.done():
            return
        self._task = r.entry.async_create_task(r.hass, self._run(), f"{DOMAIN} liste")

    @property
    def swapping(self) -> bool:
        """En ovn er byttet ut, og den som får plassen er ikke slått på ennå."""
        return self._reserved is not None

    async def async_stop(self) -> None:
        """Vent på pågående vurdering."""
        if self._task is not None and not self._task.done():
            await self._task

    async def _run(self) -> None:
        try:
            await self.step()
            if self._again:
                # request() herfra ville ikke gjort noe: denne oppgaven kjører ennå
                self._again = False
                await self.step()
        except Exception:
            _LOGGER.exception("Listestyringen av ovnene feilet")

    async def step(self) -> None:
        """Ett steg: ta ut ferdige, hold grensen, bytt, legg til én."""
        r = self.rotation
        if r._stopping.is_set():
            return
        urgent = r.fire or any(h.hot for h in r.heaters.values())
        if r._lock.locked() and not urgent:
            return
        now = dt_util.utcnow()
        if r.fire:
            # Brannalarm: alle ovner av, også de som står «alltid på»
            burning = [e for e in r.heaters if self.is_powered(e)]
            if burning:
                await self._set(burning, False, now, "brannalarm", hard=True)
            return
        # Brannfare i et rom: ovnen der av, også når automatikken er av.
        # En ovn som ikke lar seg slå av skal ikke stoppe resten av huset.
        hot = [
            h.entity_id
            for h in r.heaters.values()
            if h.hot and self.is_powered(h.entity_id)
        ]
        if hot:
            await self._set(hot, False, now, "brannfare", hard=True)
        if not r.auto("heaters"):
            return
        blocked = r.load.blocked_entities if r.load is not None else set()
        if hot:
            blocked = blocked | set(hot)
        heaters = r.heaters
        on = [heaters[e] for e in self.on if e not in blocked]

        # 0. Dør eller vindu åpent, og faste ovner: alltid av slås av, alltid på på
        # Helt av (også termostater med senk-styring): dør, ferie, alltid av
        powered = [
            h for e, h in heaters.items() if e not in blocked and self.is_powered(e)
        ]
        # Slås av og fortsetter: en ovn som ikke lar seg slå av (termostat uten
        # av, enhet som nekter), skal ikke stoppe varmen i resten av huset.
        forced_off: set[str] = set()
        for reason, test in (
            ("dør eller vindu åpent", lambda h: h.paused),
            ("ferie", lambda h: h.vacation_off),
            ("alltid av", lambda h: h.mode == "off"),
        ):
            ids = [
                h.entity_id
                for h in powered
                if h.entity_id not in forced_off and test(h)
            ]
            if ids:
                await self._set(ids, False, now, reason, hard=True)
                forced_off.update(ids)
        if forced_off:
            blocked = blocked | forced_off
            on = [h for h in on if h.entity_id not in forced_off]
        wrong_on = [
            h.entity_id
            for h in heaters.values()
            if h.mode == "on"
            and h.available
            and not h.held_off
            and h.entity_id not in blocked
            and not self.is_on(h.entity_id)
        ]
        if wrong_on:
            await self._set(wrong_on, True, now, "alltid på")
            if any(self.is_on(e) for e in wrong_on):
                return
        fixed = [h for h in on if h.mode == "on"]
        on = [h for h in on if h.mode == "auto"]
        # Lager mat eller på ferie: kaldt eller senket da sier ikke noe om grensen
        if r.cooking.active or r.vacation.active(now):
            self._pause_learn(now)
        else:
            self._learn(now)
        self._update_budget()

        candidates = [
            h
            for h in self.ranked()
            if h.entity_id not in blocked
            and not self.is_on(h.entity_id)
            and self.needs_heat(h)
            and self._since(h.entity_id, now) >= MIN_OFF
        ]
        if self._reserved is not None:
            reserved = [h for h in candidates if h.entity_id == self._reserved]
            if reserved:
                candidates = [*reserved, *(h for h in candidates if h not in reserved)]
            else:
                self._reserved = None

        cooking = r.cooking
        if cooking.active:
            # For kalde rom og soverom der noen sover får plassen først
            candidates.sort(key=lambda h: not cooking.exempt(h))
        # Ovner som ga plass til komfyren: ferdige med det når det er plass igjen
        cooking.waiting = {
            e
            for e in cooking.waiting
            if e in heaters
            and not self.fits([*on, heaters[e]], fixed)
            and (heaters[e].deviation or 0) < WARM_ABOVE
        }

        # 1. Ferdige ovner av (har nådd settpunktet)
        done = [
            h
            for h in on
            if h.deviation is not None
            and h.deviation >= WARM_ABOVE
            and self._since(h.entity_id, now) >= MIN_ON
        ]
        # 1b. En kald ovn venter uten plass: de som står på settpunktet gir plass
        released: list[Heater] = []
        if candidates:
            keep = [h for h in on if h not in done]
            for heater in sorted(
                (
                    h
                    for h in keep
                    if h.deviation is not None
                    and h.deviation >= RELEASE_AT
                    and self._since(h.entity_id, now) >= MIN_ON
                    and not self.priority(h)
                ),
                key=lambda h: h.deviation,
                reverse=True,
            ):
                if self.fits([*keep, candidates[0]], fixed):
                    break
                keep.remove(heater)
                released.append(heater)
            if not self.fits([*keep, candidates[0]], fixed):
                released = []  # hjelper ikke: la dem stå
            done += released
        # 2. Over grensen: de varmeste av først, uansett minste tid
        rest = [h for h in on if h not in done]
        for heater in sorted(
            rest,
            key=lambda h: (
                not self.priority(h),
                not cooking.exempt(h),
                h.deviation if h.deviation is not None else 99,
            ),
        )[::-1]:
            if self.fits(rest, fixed):
                break
            done.append(heater)
            rest.remove(heater)
        if done:
            reached = [
                h.entity_id
                for h in done
                if (h.deviation or 0) >= WARM_ABOVE and h not in released
            ]
            if reached:
                await self._set(reached, False, now, "nådd settpunktet")
            if released:
                await self._set(
                    [h.entity_id for h in released],
                    False,
                    now,
                    "nådd settpunktet, gir plass",
                )
                reached += [h.entity_id for h in released]
            over = [h.entity_id for h in done if h.entity_id not in reached]
            if over:
                limit = cooking.heater_budget
                for_stove = limit is not None and limit < self.budget
                if for_stove:
                    cooking.waiting.update(over)
                await self._set(
                    over,
                    False,
                    now,
                    "gir plass til komfyren"
                    if for_stove
                    else "over antallet"
                    if self.limit_mode == "count"
                    else "gir plass til bilen"
                    if self.car_budget is not None
                    else "over grensen",
                )
            self.last_action = "off"
            return

        if not candidates:
            return
        limit = cooking.heater_budget
        if limit is not None and limit < self.budget:
            cooking.waiting.update(
                h.entity_id for h in candidates if not self.fits([*rest, h], fixed)
            )
        coldest = candidates[0]

        # 3. Plass: slå på den kaldeste (én om gangen, myk innkobling)
        if self.fits([*rest, coldest], fixed):
            if (
                self._last_add is not None
                and (now - self._last_add).total_seconds() < ADD_EVERY
            ):
                return
            if r.load is not None and r.load.recent_switch_on(now):
                return
            self._last_add = now
            self._reserved = None
            await self._set([coldest.entity_id], True, now)
            self.last_action = "on"
            return

        # 4. Ikke plass: bytt ut en varmere hvis avviket er stort nok.
        # Soverom når noen sover, byttes inn også uten bytte etter avvik.
        by_deviation = self.rotation.option(OPT_LIST_SWAP) == "deviation"
        if not by_deviation and not self.priority(coldest):
            return
        if self._reserved is not None:
            # Fikk ikke plass likevel: prøv på nytt neste steg
            self._reserved = None
            return
        diff = float(self.rotation.option(OPT_LIST_SWAP_DIFF))
        warm = sorted(
            (
                h
                for h in rest
                if self._since(h.entity_id, now) >= MIN_ON and not self.priority(h)
            ),
            key=lambda h: h.deviation if h.deviation is not None else 99,
            reverse=True,
        )
        # Prøv alle par: kaldeste først, mot den varmeste som gir nok plass
        for cold in candidates:
            if cold.deviation is None:
                continue
            if self.priority(cold):
                need = -math.inf  # soverommet går foran, uansett avvik
            elif not by_deviation:
                continue
            else:
                need = diff * COLD_SWAP_FACTOR if self.is_cold(cold) else diff
            for heater in warm:
                dev = heater.deviation if heater.deviation is not None else 99
                if dev - cold.deviation < need:
                    break  # resten er kaldere
                if not self.fits([*(h for h in rest if h is not heater), cold], fixed):
                    continue
                # Den som byttes inn, slås på i neste steg
                self._reserved = cold.entity_id
                await self._set(
                    [heater.entity_id],
                    False,
                    now,
                    f"byttet med {r.load.name(cold.entity_id) if r.load else cold.entity_id}",
                )
                self.last_action = "swap"
                # Plassen er ledig: neste ovn på nå, ikke ved neste minutt-tikk.
                # Melder termostaten «av» først senere, tar controlleren det da.
                self._again = not self.is_on(heater.entity_id)
                return

    async def _set(
        self,
        entity_ids: list[str],
        on: bool,
        now: datetime,
        reason: str = "",
        hard: bool = False,
    ) -> None:
        r = self.rotation
        service = SERVICE_TURN_ON if on else SERVICE_TURN_OFF
        async with r._lock:
            failed = await r.async_command(entity_ids, service, hard=hard)
        for entity_id in entity_ids:
            if entity_id not in failed:
                self._changed[entity_id] = now
                heater = r.heaters[entity_id]
                name = r.load.name(entity_id) if r.load is not None else entity_id
                dev = heater.deviation
                dev_text = f"avvik {dev:+.1f}°" if dev is not None else "ukjent avvik"
                if on:
                    text = f"{name} på ({reason or dev_text})"
                else:
                    text = f"{name} av ({reason or dev_text})"
                r.note_switch(entity_id, on, text, "heater_on" if on else "heater_off")
        if on and r.load is not None:
            r.load.note_switch_on()
        r.refresh()
        r._save()
