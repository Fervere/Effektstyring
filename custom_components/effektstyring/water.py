"""Varmtvannsbereder som fleksibel last.

- Må varme: temperaturen er under minimum, eller (uten temperatursensor)
  berederen har gått færre timer enn minimum i døgnet og tiden begynner å bli knapp.
  Da går den foran bilen, men aldri foran sikringen.
- Kan varme: i billige timer når det er plass etter at bilen har fått sitt.
- Over grensen kobles den ut først, før noen ovner.

Smart: varmer i en blokk om natten (billig periode) og en kort blokk på dagen,
lagt der huset ellers bruker minst. Lengden læres: når termostaten bryter er
tanken full, og tiden den faktisk varmet brukes neste gang (snitt av de siste
gangene, pluss margin). Ble den ikke full, blir blokken lengre. Spotpris: det
samme behovet legges i de billigste timene fra Nord Pool-sensoren.

Døgnet regnes fra kl. 12, så en hel natt telles sammen.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfPower,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .const import (
    CONF_SPOT,
    CONF_WATER_HEATER,
    CONF_WATER_POWER,
    CONF_WATER_TEMP,
    OPT_CHARGE_MODE,
    OPT_CHEAP_END,
    OPT_CHEAP_START,
    OPT_MARGIN,
    OPT_VAC_WATER_CHEAP,
    OPT_WATER_DAY,
    OPT_WATER_DAY_END,
    OPT_WATER_FINISH_W,
    OPT_WATER_HOURS,
    OPT_WATER_MAX_TEMP,
    OPT_WATER_MIN_TEMP,
    OPT_WATER_MODE,
    OPT_WATER_OFF_WINDOWS,
    OPT_WATER_TEMP_DROP,
    OPT_WATER_YIELD,
)
from .controller import _number
from .learn import PowerLearner
from .vacation import WATER_BOOST_MAX
from .water_plan import (
    best_block,
    cheapest_hours,
    hours_between,
    profile,
)

if TYPE_CHECKING:
    from .load import LoadController

_LOGGER = logging.getLogger(__name__)

MIN_SWITCH = 300  # s mellom av og på (skåner releet), unntatt ved overlast
RUNNING_W = 100  # over dette trekker berederen strøm
MARGIN_W = 300
DAY_START_HOUR = 12

REASONS = [
    "off",
    "needed",
    "opportunity",
    "no_room",
    "shed",
    "satisfied",
    "waiting",
    "scheduled_on",
    "scheduled_off",
    "finishing",
    "yield_car",
    "staggered",
    "planned",
    "full",
    "vacation",
    "vacation_boost",
    "vacation_cheap",
    "vacation_wait",
    "extending",
    "checking",
    "cooking",
    "manual",
]
# Moduser som planlegger blokker, lærer varmetid og tar sjekkrunder
PLANNED = ("smart", "spot", "learned")
DAY_WINDOW_START = 10  # dagblokken legges mellom kl. 10 og «ferdig til»
NIGHT_MARGIN = timedelta(minutes=30)
DAY_MARGIN = timedelta(minutes=20)
PROBE = timedelta(minutes=15)  # korteste dagblokk: sjekker om vannet er varmt
FULL_AFTER = 180  # s uten strømtrekk etter varming: termostaten har brutt
HOT_AFTER = 300  # s på uten å varme: allerede varm
KEEP_NEEDS = 7
FINISH_MAX = 3600  # s: venter høyst så lenge på at termostaten blir ferdig
# Sjekkrunder utenfor blokkene (Smart/spot med effektsensor): slå på et par
# minutter og se om den trekker strøm. Avstanden læres: kortere når den trengte
# varme, lengre når den var full.
CHECK_START_H = 3.0
CHECK_MIN_H, CHECK_MAX_H = 1.0, 12.0
CHECK_SOONER, CHECK_LATER = 0.7, 1.4
CHECK_BEFORE_BLOCK = 5400  # s: ingen sjekk rett før en blokk
CHECK_RETRY = 1800  # s: prøv igjen så lenge etter når det ikke var plass
KEEP_CHECKS = 30
# Har den verken varmet eller vist seg varm på så lenge, sjekkes den uansett
# (også i av-perioder og travle timer), så vannet aldri blir kaldt av en feil
GUARD_AFTER = timedelta(hours=12)
# Sjekk i av-perioder og travle timer (f.eks. hverdagskvelden): når den ikke har
# varmet på så mange timer. Læres: kortere når den trengte varme, lengre når den
# var full. På maks (12 t) tar vakten over, så sjekken faller bort av seg selv.
QUIET_START_H = 5.0
QUIET_MIN_H, QUIET_MAX_H = 3.0, 12.0
# Kortere varming enn dette i en blokk: den var allerede varm, ingenting å lære
LEARN_MIN_S = 60
# Lært tidsplan: på fra kl. 22 til den er mettet, påfylling som er ferdig kl. 06,
# sjekkrunder om dagen og av de siste timene før kl. 22 på hverdager. Hvor lenge
# den kan stå av læres fra hvor lenge den må varme kl. 22.
MORNING_MARGIN = timedelta(minutes=15)
EVENING_START_H = 5.0
EVENING_MIN_H, EVENING_MAX_H = 1.0, 8.0
EVENING_STEP_H = 0.5
EVENING_LONG_S = 3600  # varmer den lenger kl. 22: kortere av-periode
EVENING_SHORT_S = 1200  # kortere: lengre av-periode


DEFAULT_RATED_W = 2000.0  # uten effektsensor: antatt merkeeffekt


def _real_needs(values: list[float]) -> list[float]:
    """Uten målinger der den allerede var varm (eldre versjoner lærte 0 min)."""
    return [v for v in values if v >= LEARN_MIN_S] or values


class WaterHeater:
    """Styrer én bereder."""

    def __init__(self, load: LoadController) -> None:
        """Les oppsett."""
        self.load = load
        data = load.entry.data
        self.entity_id: str | None = data.get(CONF_WATER_HEATER)
        self.power_source: str | None = data.get(CONF_WATER_POWER)
        self.temp_source: str | None = data.get(CONF_WATER_TEMP)
        self.learned_power: float | None = None
        self._learner = PowerLearner()
        self.runtime = 0.0  # sekunder i inneværende døgn
        self.day: str | None = None
        self.reason = "off"
        self._last_switch: datetime | None = None
        self._last_sample: datetime | None = None
        self._was_running = False
        self._finish_start: datetime | None = None
        self.cooking_cut = False  # slått av for å gi plass til komfyren
        self.yielding = False
        # Smart/spot: lært behov (sekunder varming per blokk), plan og økt
        self.needs: dict[str, list[float]] = {
            "night": [],
            "day": [],
            "spot": [],
            "morning": [],
        }
        self.evening_off = EVENING_START_H  # timer av før kl. 22 (lært tidsplan)
        self.full_temp: float | None = None  # temperatur ved full tank (lært)
        self.plan: dict[str, list[str]] = {}
        self._plan_at: datetime | None = None
        self.session: dict[str, Any] | None = None
        self._smart_last: datetime | None = None
        self._vac_last: datetime | None = None
        self._vac_on = 0.0  # s på i billige timer på ferie
        self._vac_idle = 0.0  # s på uten strømtrekk (termostaten har brutt)
        self._cheap_key: tuple[Any, ...] | None = None
        self._cheap: list[tuple[datetime, datetime]] = []
        self.last_full: datetime | None = None
        self.history: list[dict[str, Any]] = []  # siste målinger av varmetid
        self.plan_reason: dict[str, dict[str, Any]] = {}
        self.check_interval = CHECK_START_H  # timer mellom sjekkrunder (lært)
        self.next_check: datetime | None = None
        self.check: dict[str, Any] | None = None  # sjekkrunde som pågår
        self.checks: list[dict[str, Any]] = []  # siste sjekkrunder
        self.last_ok: datetime | None = None  # sist den varmet eller var varm
        self.quiet_after = QUIET_START_H  # timer uten varme før sjekk i av-tid (lært)

    @property
    def configured(self) -> bool:
        """Bereder valgt."""
        return bool(self.entity_id)

    def option(self, key: str) -> Any:
        """Innstilling."""
        return self.load.option(key)

    # ------------------------------------------------------------------ data

    def as_dict(self) -> dict[str, Any]:
        """Lagring."""
        return {
            "learned_power": self.learned_power,
            "runtime": self.runtime,
            "day": self.day,
            "last_switch": self._last_switch.isoformat() if self._last_switch else None,
            "finish_start": self._finish_start.isoformat()
            if self._finish_start
            else None,
            "needs": self.needs,
            "full_temp": self.full_temp,
            "plan": self.plan,
            "session": self.session,
            "last_full": self.last_full.isoformat() if self.last_full else None,
            "history": self.history,
            "check_interval": self.check_interval,
            "next_check": self.next_check.isoformat() if self.next_check else None,
            "check": self.check,
            "checks": self.checks,
            "last_ok": self.last_ok.isoformat() if self.last_ok else None,
            "quiet_after": self.quiet_after,
            "evening_off": self.evening_off,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Gjenopprett."""
        self.learned_power = data.get("learned_power")
        self.runtime = data.get("runtime", 0.0)
        self.day = data.get("day")
        last = dt_util.parse_datetime(str(data.get("last_switch") or ""))
        self._last_switch = dt_util.as_utc(last) if last else None
        finish = dt_util.parse_datetime(str(data.get("finish_start") or ""))
        self._finish_start = dt_util.as_utc(finish) if finish else None
        needs = data.get("needs") or {}
        self.needs = {
            k: _real_needs(list(needs.get(k) or []))
            for k in ("night", "day", "spot", "morning")
        }
        self.full_temp = data.get("full_temp")
        self.plan = data.get("plan") or {}
        self.session = data.get("session")
        full = dt_util.parse_datetime(str(data.get("last_full") or ""))
        self.last_full = dt_util.as_utc(full) if full else None
        self.history = list(data.get("history") or [])
        self.check_interval = float(data.get("check_interval") or CHECK_START_H)
        nxt = dt_util.parse_datetime(str(data.get("next_check") or ""))
        self.next_check = dt_util.as_utc(nxt) if nxt else None
        self.check = (
            dict(data["check"]) if isinstance(data.get("check"), dict) else None
        )
        self.checks = list(data.get("checks") or [])
        ok = dt_util.parse_datetime(str(data.get("last_ok") or ""))
        self.last_ok = dt_util.as_utc(ok) if ok else None
        self.quiet_after = float(data.get("quiet_after") or QUIET_START_H)
        self.evening_off = float(data.get("evening_off") or EVENING_START_H)

    def held(self, now: datetime) -> bool:
        """Byttet nylig: vent før neste bytte (skåner releet)."""
        return (
            self._last_switch is not None
            and (now - self._last_switch).total_seconds() < MIN_SWITCH
        )

    @property
    def is_on(self) -> bool:
        """Slått på (relé)."""
        state = self.load.hass.states.get(self.entity_id) if self.entity_id else None
        return state is not None and state.state not in (
            STATE_OFF,
            STATE_UNAVAILABLE,
            STATE_UNKNOWN,
        )

    @property
    def power(self) -> float | None:
        """Målt effekt (W)."""
        if not self.power_source:
            return None
        state = self.load.hass.states.get(self.power_source)
        if state is None:
            return None
        value = _number(state.state)
        if value is None:
            return None
        unit = state.attributes.get("unit_of_measurement", UnitOfPower.WATT)
        if unit not in PowerConverter.VALID_UNITS:
            return None
        return PowerConverter.convert(value, unit, UnitOfPower.WATT)

    @property
    def rated(self) -> float:
        """Effekt når den varmer: lært, ellers innstillingen."""
        return self.learned_power or DEFAULT_RATED_W

    @property
    def temperature(self) -> float | None:
        """Vanntemperatur hvis sensor finnes."""
        if not self.temp_source:
            return None
        state = self.load.hass.states.get(self.temp_source)
        return _number(state.state) if state is not None else None

    @property
    def running(self) -> bool:
        """Trekker strøm nå (termostaten i berederen kan ha slått av)."""
        power = self.power
        if power is not None:
            return power > RUNNING_W
        return self.is_on

    @property
    def hours_today(self) -> float:
        """Timer i drift dette døgnet."""
        return round(self.runtime / 3600, 2)

    def _day_key(self, now: datetime) -> str:
        local = dt_util.as_local(now)
        if local.hour < DAY_START_HOUR:
            local -= timedelta(days=1)
        return local.date().isoformat()

    def sample(self, now: datetime) -> None:
        """Tell driftstid og lær effekten."""
        day = self._day_key(now)
        if day != self.day:
            if (
                self.day is not None
                and self.option(OPT_WATER_MODE) == "spot"
                and self.runtime
            ):
                # Behovet for et døgn: driftstiden, mer hvis den aldri ble full
                full = (
                    self.last_full is not None
                    and self._day_key(self.last_full) == self.day
                )
                self._learn("spot", self.runtime + (0 if full else 1800), "day")
            self.day = day
            self.runtime = 0.0
        if self._last_sample is not None and self._was_running:
            seconds = (now - self._last_sample).total_seconds()
            if 0 < seconds <= 300:
                self.runtime += seconds
        self._last_sample = now
        self._was_running = self.running
        if self._was_running or self.last_ok is None:
            self.last_ok = now
        # Høyeste målte effekt. Mye høyere må holde seg et minutt (se learn.py).
        self.learned_power = self._learner.update(self.learned_power, self.power, now)
        if self.learned_power:
            self.load.rotation.learn.track(
                "water",
                "water_power",
                "Bereder: effekt",
                self.learned_power,
                "W",
                "høyeste effekt berederen har trukket",
            )

    # ------------------------------------------------------------------ behov

    def needed(self, now: datetime) -> bool:
        """Må varme nå."""
        temp = self.temperature
        if self.temp_source and temp is not None:
            return temp < float(self.option(OPT_WATER_MIN_TEMP))
        # Ingen temperatursensor, eller den svarer ikke: styr etter driftstimer
        deficit = float(self.option(OPT_WATER_HOURS)) * 3600 - self.runtime
        if deficit <= 0:
            return False
        local = dt_util.as_local(now)
        end = local.replace(hour=DAY_START_HOUR, minute=0, second=0, microsecond=0)
        if end <= local:
            end += timedelta(days=1)
        left = (end - local).total_seconds()
        if self.load.is_cheap_hour(now):
            return True
        # Utenfor billige timer: bare når resten av døgnet så vidt rekker
        return left <= deficit + 3600

    def satisfied(self) -> bool:
        """Varm nok til at mer varme ikke trengs."""
        temp = self.temperature
        if self.temp_source and temp is not None:
            return temp >= float(self.option(OPT_WATER_MAX_TEMP))
        return False

    # ------------------------------------------------------------------ styring

    async def async_step(
        self, now: datetime, base: float, allowed: float, car_wanted_w: float
    ) -> None:
        """Bestem av/på. Kalles fra laststyringen hvert steg."""
        if not self.configured:
            return
        self.sample(now)
        on = self.is_on
        load = self.load
        held = (
            self._last_switch is not None
            and (now - self._last_switch).total_seconds() < MIN_SWITCH
        )
        # Berederens trinn er koblet ut (laststyringen holder den av)
        water_level = load.water_level
        if water_level is not None and load.level >= water_level:
            self.reason = "shed"
            self._count_blocked(now)
            return
        rated = self.rated
        own = rated if on and self.running else (self.power or 0.0)
        room = allowed - (base - own)  # plass for berederen
        cooking = load.rotation.cooking.active
        if cooking:
            limit = await self._cooking_step(now, on, held, room)
            if limit is None:
                return
            room = limit
        else:
            self.cooking_cut = False
        if await self._vacation_step(now, on, held, room, rated):
            return
        if not cooking and await self._yield_to_car(now, on):
            self._count_blocked(now)
            return
        mode = self.option(OPT_WATER_MODE)
        if mode == "schedule":
            await self._schedule_step(now, on, held, room, rated)
            return
        if mode in PLANNED:
            await self._smart_step(now, on, held, room, rated, mode)
            return
        if self.satisfied():
            self.reason = "satisfied"
            if on and not held:
                await self._soft_off(now)
            return
        if self.needed(now):
            if room >= rated + MARGIN_W:
                self.reason = "needed"
                self._finish_start = None
                if not on and not held:
                    await self._turn_on(now)
            else:
                # Står den på, får den stå: laststyringen kobler ut i riktig rekkefølge
                self.reason = "needed" if on else "no_room"
            return
        # Kan varme: billig time og plass etter bilen
        if load.is_cheap_hour(now) and room - car_wanted_w >= rated + self._margin(
            False
        ):
            self.reason = "opportunity"
            self._finish_start = None
            if not on and not held:
                await self._turn_on(now)
            return
        self.reason = "waiting"
        if on and not held:
            await self._soft_off(now)

    # ------------------------------------------------------------------ smart

    def need(self, block: str) -> timedelta:
        """Lært varmetid for en blokk (snitt av de siste), ellers innstillingen."""
        values = self.needs.get(block) or []
        if values:
            return timedelta(seconds=sum(values) / len(values))
        if block == "day":
            return timedelta(0)
        if block == "morning":
            return timedelta(minutes=30)
        return timedelta(hours=float(self.option(OPT_WATER_HOURS)))

    def forget(self) -> None:
        """Glem det lærte (ny bereder)."""
        self.needs = {"night": [], "day": [], "spot": [], "morning": []}
        self.evening_off = EVENING_START_H
        self.full_temp = None
        self.learned_power = None
        self._learner = PowerLearner()
        self.history = []
        self.plan = {}
        self.session = None
        self.last_full = None
        self.quiet_after = QUIET_START_H

    def _learn(self, block: str, seconds: float, why: str = "") -> None:
        before = self.need(block) if self.needs.get(block) else None
        values = [*self.needs.get(block, []), max(0.0, min(seconds, 12 * 3600))]
        self.needs[block] = values[-KEEP_NEEDS:]
        self.history.append(
            {
                "time": dt_util.utcnow().isoformat(),
                "block": block,
                "minutes": round(seconds / 60),
                "full": why == "full",
            }
        )
        self.history = self.history[-30:]
        names = {
            "night": "natt",
            "day": "dagpåfylling",
            "spot": "behov per døgn",
            "morning": "påfylling før kl. 06",
        }
        self.load.rotation.learn.note(
            "water",
            f"Bereder {names.get(block, block)}",
            None if before is None else before.total_seconds() / 60,
            self.need(block).total_seconds() / 60,
            "min",
            {
                "full": f"ble full etter {seconds / 60:.0f} min",
                "not_full": "ble ikke full i tide, trenger mer",
                "day": "driftstid forrige døgn",
            }.get(why, why),
        )

    def _windows(self, now: datetime) -> dict[str, tuple[datetime, datetime]]:
        """Neste (eller nåværende) natt- og dagvindu."""
        local = dt_util.as_local(now)
        start_h = int(self.load.option(OPT_CHEAP_START))
        end_h = int(self.load.option(OPT_CHEAP_END))
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight + timedelta(hours=start_h)
        end = midnight + timedelta(hours=end_h)
        if end <= start:
            if local < end:
                start -= timedelta(days=1)
            else:
                end += timedelta(days=1)
        if end <= local:
            start += timedelta(days=1)
            end += timedelta(days=1)
        windows = {"night": (start, end)}
        if self.option(OPT_WATER_DAY):
            day_end = midnight + timedelta(hours=float(self.option(OPT_WATER_DAY_END)))
            day_start = midnight + timedelta(hours=DAY_WINDOW_START)
            if day_end <= local:
                day_start += timedelta(days=1)
                day_end += timedelta(days=1)
            if day_end > day_start:
                windows["day"] = (day_start, day_end)
        return windows

    def _make_plan(self, now: datetime, mode: str) -> None:
        """Legg blokkene der huset ellers bruker minst (eller billigst med spot)."""
        rotation = self.load.rotation
        prof = profile(rotation.normal_hourly(now), now)
        rated_kw = self.rated / 1000
        plan: dict[str, list[str]] = {}
        reasons: dict[str, dict[str, Any]] = {}
        prices = self._prices(now) if mode == "spot" else []
        if mode == "learned":
            plan, reasons = self._learned_plan(now)
        elif prices:
            need = (
                self.need("spot")
                if self.needs.get("spot")
                else (self.need("night") + self.need("day"))
            )
            chosen = cheapest_hours(
                prices,
                now,
                need + NIGHT_MARGIN,
                prof,
                rated_kw,
                self.load.hour_limit_used,
            )
            # Sammenhengende timer blir én blokk, med snittprisen (kr/kWh, alt med)
            price_at = {e: p for _s, e, p in prices}
            blocks: list[list[Any]] = []
            for start, end in chosen:
                price = price_at.get(end)
                if blocks and blocks[-1][1] == start:
                    blocks[-1][1] = end
                    blocks[-1][2].append(price)
                else:
                    blocks.append([start, end, [price]])
            for i, (start, end, block_prices) in enumerate(blocks):
                plan[f"spot{i}"] = [start.isoformat(), end.isoformat()]
                known = [p for p in block_prices if p is not None]
                if known:
                    reasons[f"spot{i}"] = {"price": round(sum(known) / len(known), 3)}
        else:
            for block, (start, end) in self._windows(now).items():
                margin = NIGHT_MARGIN if block == "night" else DAY_MARGIN
                length = self.need(block) + margin
                if block == "day":
                    length = max(length, PROBE)
                current = self.plan.get(block)
                if current and dt_util.parse_datetime(
                    current[0]
                ) <= now < dt_util.parse_datetime(current[1]):
                    plan[block] = current  # ikke flytt en blokk som pågår
                    continue
                # Hverdag eller fridag for døgnet blokken slutter i
                prof = profile(
                    rotation.normal_hourly(now),
                    now,
                    workday=self._workday(end),
                    workdays=rotation.workdays,
                )
                s, e = best_block(max(start, now), end, length, prof, rated_kw)
                plan[block] = [s.isoformat(), e.isoformat()]
                window = {
                    h: prof[h] for h in hours_between(max(start, now), end) if h in prof
                }
                inside = hours_between(s, e)
                if window and inside:
                    busiest = max(window, key=window.get)
                    reasons[block] = {
                        "at_block": round(
                            sum(prof.get(h, 0.0) for h in inside) / len(inside), 2
                        ),
                        "busiest_hour": busiest,
                        "busiest": round(window[busiest], 2),
                    }
        self.plan = plan
        self.plan_reason = reasons
        self._plan_at = now

    def _learned_plan(
        self, now: datetime
    ) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
        """Natt fra kl. 22 og påfylling som er ferdig kl. 06."""
        start, end = self._windows(now)["night"]
        plan: dict[str, list[str]] = {}
        current = self.plan.get("night")
        if current and dt_util.parse_datetime(
            current[0]
        ) <= now < dt_util.parse_datetime(current[1]):
            night_end = dt_util.parse_datetime(current[1])
            plan["night"] = current  # ikke flytt en blokk som pågår
        else:
            night_end = min(end, start + self.need("night") + NIGHT_MARGIN)
            # Ble den mettet i natt, slås den ikke på igjen før påfyllingen
            done = self.last_full is not None and self.last_full >= start
            if night_end > now and not done:
                plan["night"] = [max(start, now).isoformat(), night_end.isoformat()]
        morning_start = max(end - (self.need("morning") + MORNING_MARGIN), night_end)
        topped = self.last_full is not None and self.last_full >= morning_start
        if morning_start < end and end > now and not topped:
            plan["morning"] = [max(morning_start, now).isoformat(), end.isoformat()]
        return plan, {}

    def evening_window(self, now: datetime) -> bool:
        """Lært tidsplan: de siste timene før billig periode på hverdager."""
        if not self._workday(now):
            return False
        local = dt_util.as_local(now)
        end = local.replace(
            hour=int(self.load.option(OPT_CHEAP_START)),
            minute=0,
            second=0,
            microsecond=0,
        )
        return end - timedelta(hours=self.evening_off) <= local < end

    def _learn_evening(self, now: datetime, heat: float, started: datetime) -> None:
        """Hvor lenge den kan stå av før kl. 22, fra hvor lenge den varmet kl. 22."""
        local = dt_util.as_local(started)
        start_h = int(self.load.option(OPT_CHEAP_START))
        if local.hour != start_h or local.minute > 15:
            return  # startet ikke ved billig periode: sier ingenting om kvelden
        if not self._workday(started - timedelta(hours=1)):
            return  # ingen av-periode i kveld
        before = self.evening_off
        if heat > EVENING_LONG_S:
            self.evening_off = max(EVENING_MIN_H, before - EVENING_STEP_H)
            why = f"varmet {round(heat / 60)} min kl. {start_h}"
        elif heat < EVENING_SHORT_S:
            self.evening_off = min(EVENING_MAX_H, before + EVENING_STEP_H)
            why = f"bare {round(heat / 60)} min kl. {start_h}"
        else:
            return
        if self.evening_off != before:
            self.load.rotation.learn.note(
                "water", "Bereder av før kl. 22", before, self.evening_off, "t", why
            )

    def _prices(
        self, now: datetime, until: datetime | None = None
    ) -> list[tuple[datetime, datetime, float]]:
        """Hele prisen per time etter avtalen din (energi + nettleie + avgifter).

        Timesnitt av kvarterprisene, så berederen går i hele timer og ikke slås
        av og på hvert kvarter. Med Norgespris eller fastpris er energiprisen lik
        hele døgnet, så det er nettleien (dag/natt) som skiller; med spotavtale
        brukes de kjente Nord Pool-prisene.
        """
        rotation = self.load.rotation
        agreement = rotation.price_settings().agreement
        if agreement == "spot":
            source = rotation.data.get(CONF_SPOT)
            if not source or self.load.hass.states.get(source) is None:
                return []
        slots = rotation.slot_prices(
            now, until or now + timedelta(hours=36), known_only=True
        )
        hours: dict[datetime, list[tuple[datetime, datetime, float]]] = {}
        for start, end, price in slots:
            hours.setdefault(
                start.replace(minute=0, second=0, microsecond=0), []
            ).append((start, end, price))
        out = []
        for _hour, items in sorted(hours.items()):
            out.append(
                (
                    items[0][0],
                    items[-1][1],
                    sum(p for *_, p in items) / len(items),
                )
            )
        return out

    def cheap_blocks(self, now: datetime) -> list[tuple[datetime, datetime]]:
        """Billige timer berederen får gå i på ferie, fra i dag og fremover.

        Spotavtale: de billigste timene hvert døgn (kl. 00–24), så valget ligger
        fast hele døgnet. Ellers, eller uten kjente priser: billig periode (natt).
        """
        local = dt_util.as_local(now)
        count = int(float(self.option(OPT_VAC_WATER_CHEAP)))
        spot = self.load.rotation.price_settings().agreement == "spot"
        night = self._windows(now)["night"]
        key = (local.date(), local.hour, local.minute // 10, count, spot, night)
        if key == self._cheap_key:
            return self._cheap
        blocks: list[tuple[datetime, datetime]] = []
        if spot:
            today = dt_util.start_of_local_day(local)
            tomorrow = dt_util.start_of_local_day(local.date() + timedelta(days=1))
            after = dt_util.start_of_local_day(local.date() + timedelta(days=2))
            for start, end in ((today, tomorrow), (tomorrow, after)):
                prices = self._prices(dt_util.as_utc(start), dt_util.as_utc(end))
                chosen = sorted(prices, key=lambda p: (p[2], p[0]))[:count]
                for s, e, _price in sorted(chosen):
                    if blocks and blocks[-1][1] == s:
                        blocks[-1] = (blocks[-1][0], e)
                    else:
                        blocks.append((s, e))
                if not prices and start == today:
                    break
        self._cheap_key = key
        self._cheap = blocks or [night]
        return self._cheap

    def _active_block(self, now: datetime) -> str | None:
        for name, (start, end) in self.plan.items():
            s, e = dt_util.parse_datetime(start), dt_util.parse_datetime(end)
            if s and e and s <= now < e:
                return name
        return None

    def _temp_need(self) -> bool:
        """Med temperatursensor: for kaldt i forhold til full tank (eller minimum)."""
        temp = self.temperature
        if temp is None:
            return False
        if self.full_temp is not None:
            return temp < self.full_temp - float(self.option(OPT_WATER_TEMP_DROP))
        return temp < float(self.option(OPT_WATER_MIN_TEMP))

    def _finish(self, now: datetime, full: bool) -> None:
        s = self.session
        if s is None or s.get("done"):
            return
        s["done"] = True
        block = "spot" if s["block"].startswith("spot") else s["block"]
        if full:
            self.last_full = now
            self.last_ok = now
            # Nettopp full: neste sjekkrunde tidligst om en vanlig avstand
            self.next_check = now + timedelta(hours=self.check_interval)
            if self.temperature is not None:
                t = self.temperature
                self.full_temp = (
                    t
                    if self.full_temp is None
                    else round(0.7 * self.full_temp + 0.3 * t, 1)
                )
        if block != "spot" and self.power_source:
            if full:
                # Var den allerede varm (termostaten brøt med en gang), sier det
                # ingenting om hvor lenge den må varme. Bare første gang, så
                # startverdien ikke blir stående.
                if s["heat"] >= LEARN_MIN_S or not self.needs.get(block):
                    self._learn(block, s["heat"], "full")
                if block == "night" and self.option(OPT_WATER_MODE) == "learned":
                    started = dt_util.parse_datetime((s.get("plan") or [""])[0])
                    if started is not None:
                        self._learn_evening(now, s["heat"], started)
            elif s["blocked"] < 600:
                # Ble ikke full: trenger mer neste gang
                self._learn(block, s["heat"] + 1800, "not_full")
        self.load._save()

    def _count_blocked(self, now: datetime) -> None:
        """Utkoblet eller vike for bilen i en planlagt blokk: tell som sperret.

        Ellers lærer den at blokken trenger mer tid, når det var laststyringen
        som holdt den av.
        """
        if self.option(OPT_WATER_MODE) not in PLANNED:
            return
        dt = (now - self._smart_last).total_seconds() if self._smart_last else 0.0
        self._smart_last = now
        s = self.session
        if s is not None and not s["done"] and 0 < dt <= 300:
            s["blocked"] += dt

    async def _cooking_step(
        self, now: datetime, on: bool, held: bool, room: float
    ) -> float | None:
        """Lager mat: viker når det ikke er plass til den ved siden av komfyren.

        Gir plassen den har å gå på, eller None når den må vike. Da slås den av
        med en gang, også mens den varmer: vannet holder varmen, og den vanlige
        myke utkoblingen kan vente i en time.
        """
        limit = self.load.rotation.cooking.water_room
        if limit is None:
            return room  # ukjent forbruk: som vanlig
        if limit >= self.rated + (0 if on else MARGIN_W):
            self.cooking_cut = False
            return min(room, limit)
        self.reason = "cooking"
        self._finish_start = None
        self._count_blocked(now)
        if on and not held:
            self.cooking_cut = True
            await self._set(False, now)
        return None

    async def _vacation_step(
        self, now: datetime, on: bool, held: bool, room: float, rated: float
    ) -> bool:
        """Ferie: av eller bare i billige timer, og fylles før hjemkomst ved behov."""
        vacation = self.load.rotation.vacation
        mode = vacation.water_hold(now)
        last = self._vac_last
        self._vac_last = now
        if mode is None:
            return False
        seconds = (now - last).total_seconds() if last else 0.0
        seconds = seconds if 0 < seconds <= 300 else 0.0
        if mode == "cheap":
            await self._cheap_step(now, seconds, on, held, room, rated)
            return True
        if mode == "hold" or (vacation.water.get("boost") or {}).get("done"):
            self.reason = "vacation"
            if on and not held:
                await self._soft_off(now)
            return True
        if on and vacation.water_sample(
            now, seconds, self.running, self.power_source is not None
        ):
            self.reason = "full"
            if not held:
                await self._soft_off(now)
            return True
        self.reason = "vacation_boost"
        if not on and not held:
            if room >= rated + MARGIN_W:
                await self._turn_on(now)
            else:
                self.reason = "no_room"
        return True

    async def _cheap_step(
        self,
        now: datetime,
        seconds: float,
        on: bool,
        held: bool,
        room: float,
        rated: float,
    ) -> None:
        """Ferie: på i de billige timene (termostaten styrer), ellers av."""
        if not any(start <= now < end for start, end in self.cheap_blocks(now)):
            self._vac_on = self._vac_idle = 0.0
            self.reason = "vacation_wait"
            if on and not held:
                # Ikke myk utkobling: den kan vare en time inn i den dyre tiden
                self._finish_start = None
                await self._set(False, now)
            return
        self.reason = "vacation_cheap"
        if on:
            was_full = self._vac_full()
            self._vac_on += seconds
            self._vac_idle = 0.0 if self.running else self._vac_idle + seconds
            if self._vac_full() and not was_full:
                self.load.rotation.vacation.water_full(now)
            return
        self._vac_on = self._vac_idle = 0.0
        if room < rated + MARGIN_W:
            self.reason = "no_room"
        elif not held:
            await self._turn_on(now)

    def _vac_full(self) -> bool:
        """Termostaten har brutt, eller (uten effektsensor) lenge nok på."""
        if self.power_source:
            return self._vac_idle >= HOT_AFTER
        return self._vac_on >= WATER_BOOST_MAX

    async def _smart_step(
        self, now: datetime, on: bool, held: bool, room: float, rated: float, mode: str
    ) -> None:
        dt = (now - self._smart_last).total_seconds() if self._smart_last else 0.0
        self._smart_last = now
        dt = dt if 0 < dt <= 300 else 0.0
        stale = self._plan_at is None or (now - self._plan_at).total_seconds() > 600
        if not self.plan or (stale and self._active_block(now) is None):
            self._make_plan(now, mode)
        block = self._active_block(now)
        s = self.session
        if block is not None and (
            s is None
            or s.get("block") != block
            or s.get("plan") != self.plan.get(block)
        ):
            if s is not None and not s.get("done"):
                self._finish(now, full=False)
            self.session = s = {
                "block": block,
                "plan": self.plan.get(block),
                "heat": 0.0,
                "blocked": 0.0,
                "on_s": 0.0,
                "idle": 0.0,
                "done": False,
            }
        if block is not None and s is not None and not s["done"]:
            if on:
                s["on_s"] += dt
                if self.running:
                    s["heat"] += dt
                    s["idle"] = 0.0
                else:
                    s["idle"] += dt
                # Termostaten har brutt etter varming, eller den var allerede varm
                if self.power_source and (
                    (s["heat"] >= 60 and s["idle"] >= FULL_AFTER)
                    or (s["heat"] < 60 and s["on_s"] >= HOT_AFTER)
                ):
                    self._finish(now, full=True)
                    self.reason = "full"
                    if not held:
                        await self._soft_off(now)
                    return
                self.reason = "planned"
                return
            if room >= rated + MARGIN_W:
                self.reason = "planned"
                if not held:
                    await self._turn_on(now)
            else:
                s["blocked"] += dt
                self.reason = "no_room"
            return
        if s is not None and not s["done"] and block is None:
            # Blokken er slutt, men den varmer fortsatt: la den gå til
            # termostaten bryter, så læres hvor lang tid som trengtes
            if self.power_source and on and s["heat"] >= 60:
                s["extended"] = s.get("extended", 0.0) + dt
                s["on_s"] += dt
                if self.running:
                    s["heat"] += dt
                    s["idle"] = 0.0
                else:
                    s["idle"] += dt
                if s["idle"] >= FULL_AFTER:
                    self._finish(now, full=True)
                    self.reason = "full"
                    if not held:
                        await self._soft_off(now)
                    return
                self.reason = "extending"
                return
            self._finish(now, full=False)
        if block is not None:
            self.check = None  # blokken tar over
        elif await self._check_step(now, dt, on, held, room, rated):
            return
        if self._temp_need():
            if on:
                self.reason = "needed"
            elif room >= rated + MARGIN_W:
                self.reason = "needed"
                if not held:
                    await self._turn_on(now)
            else:
                self.reason = "no_room"
            return
        self.reason = (
            "full"
            if s is not None
            and s.get("done")
            and self.last_full
            and (now - self.last_full).total_seconds() < 3600
            else "waiting"
        )
        if on and not held:
            await self._soft_off(now)

    # ------------------------------------------------------------------ sjekkrunder

    def _check_ok(self, now: datetime, room: float, rated: float) -> bool:
        """Kan vi sjekke nå: plass, ikke av-periode, ikke rett før en blokk, lavt forbruk."""
        return self._check_room(now, room, rated) and not self._quiet_hour(now)

    def _check_room(self, now: datetime, room: float, rated: float) -> bool:
        """Plass til berederen, og ikke rett før en blokk."""
        if room < rated + MARGIN_W:
            return False
        for start, _end in self.plan.values():
            begin = dt_util.parse_datetime(start)
            if begin and 0 <= (begin - now).total_seconds() < CHECK_BEFORE_BLOCK:
                return False
        return True

    def _quiet_hour(self, now: datetime) -> bool:
        """Av-periode eller en av de travleste timene: vanlige sjekker venter."""
        if self.option(OPT_WATER_MODE) == "learned":
            return self.evening_window(now)  # ellers skal vannet holdes varmt
        if self.in_off_window(now):
            return True
        prof = profile(self.load.rotation.normal_hourly(now), now)
        if len(prof) >= 12:
            hour = dt_util.as_local(now).hour
            ordered = sorted(prof.values())
            median = ordered[len(ordered) // 2]
            if prof.get(hour, 0.0) > median:
                return True  # en av de travleste timene
        return False

    def _quiet_due(self, now: datetime, room: float, rated: float) -> bool:
        """Sjekk i av-tid: lenge nok siden den varmet (lært), og plass."""
        if self.option(OPT_WATER_MODE) == "learned":
            return False  # av-perioden læres selv, fra hvor lenge den varmer kl. 22
        return (
            self.last_ok is not None
            and now - self.last_ok >= timedelta(hours=self.quiet_after)
            and self._quiet_hour(now)
            and self._check_room(now, room, rated)
        )

    async def _check_step(
        self, now: datetime, dt: float, on: bool, held: bool, room: float, rated: float
    ) -> bool:
        """Sjekkrunde: slå på og se om berederen trekker strøm. Gir True når den styrer."""
        if not self.power_source or (self.temp_source and self.temperature is not None):
            return False  # uten effektsensor ser vi ingenting; med temperatur trengs det ikke
        c = self.check
        if c is None:
            if self.next_check is None:
                self.next_check = now + timedelta(hours=self.check_interval)
            overdue = self.overdue(now)
            quiet = False
            if overdue:
                # Lenge siden sist: sjekk nå, bare det er plass
                if room < rated + MARGIN_W:
                    return False
            elif now < self.next_check or not self._check_ok(now, room, rated):
                # Av-periode eller travel time: sjekk likevel når det er lenge
                # nok siden den varmet (f.eks. hverdagskvelden etter dusjen)
                if not self._quiet_due(now, room, rated):
                    return False
                quiet = True
            self.check = c = {
                "start": now.isoformat(),
                "heat": 0.0,
                "idle": 0.0,
                "on_s": 0.0,
                "quiet": quiet,
            }
            self.reason = "checking"
            if not on and not held:
                await self._turn_on(now)
            return True
        if on:
            c["on_s"] += dt
            if self.running:
                c["heat"] += dt
                c["idle"] = 0.0
            else:
                c["idle"] += dt
        elif not held:
            if room >= rated + MARGIN_W:
                await self._turn_on(now)
            else:
                # Ikke plass likevel: prøv igjen senere
                self.check = None
                self.next_check = now + timedelta(seconds=CHECK_RETRY)
                return False
        if c["heat"] < 60 and c["on_s"] >= HOT_AFTER:
            await self._end_check(now, False, held)
            return True
        if c["heat"] >= 60 and c["idle"] >= FULL_AFTER:
            await self._end_check(now, True, held)
            return True
        self.reason = "checking"
        return True

    def overdue(self, now: datetime) -> bool:
        """Verken varmet eller vist seg varm på lenge."""
        return self.last_ok is not None and now - self.last_ok >= GUARD_AFTER

    async def _end_check(self, now: datetime, needed: bool, held: bool) -> None:
        c, self.check = self.check, None
        self.last_ok = now
        quiet = bool((c or {}).get("quiet"))
        factor = CHECK_SOONER if needed else CHECK_LATER
        if quiet:
            before = self.quiet_after
            self.quiet_after = round(
                min(QUIET_MAX_H, max(QUIET_MIN_H, self.quiet_after * factor)), 2
            )
            after, event = self.quiet_after, "Bereder sjekk i av-tid"
        else:
            before = self.check_interval
            self.check_interval = round(
                min(CHECK_MAX_H, max(CHECK_MIN_H, self.check_interval * factor)), 2
            )
            after, event = self.check_interval, "Bereder sjekkrunde"
        self.next_check = now + timedelta(hours=self.check_interval)
        minutes = round((c or {}).get("heat", 0.0) / 60)
        entry: dict[str, Any] = {
            "time": now.isoformat(),
            "needed": needed,
            "minutes": minutes,
        }
        if quiet:
            entry["quiet"] = True
        self.checks = [*self.checks, entry][-KEEP_CHECKS:]
        if needed:
            self.last_full = now
        self.load.rotation.learn.note(
            "water",
            event,
            before,
            after,
            "t",
            f"trengte varme ({minutes} min)" if needed else "var full",
        )
        self.reason = "full"
        if not held:
            await self._soft_off(now)
        self.load._save()

    # ------------------------------------------------------------------ bil foran

    def must_heat(self, now: datetime) -> bool:
        """Vannet trenger varme uansett (går foran bilen)."""
        temp_known = self.temp_source is not None and self.temperature is not None
        if self.overdue(now) and self.power_source and not temp_known:
            return True  # lenge siden den var varm: sjekkrunden går foran bilen
        temp = self.temperature
        if self.temp_source and temp is not None:
            return temp < float(self.option(OPT_WATER_MIN_TEMP))
        if self.option(OPT_WATER_MODE) == "schedule":
            return False
        return self.needed(now)

    async def _yield_to_car(self, now: datetime, on: bool) -> bool:
        """Pause når bilen må lade fortere (planmodus eller «Lad nå»).

        Låses til bilen er ferdig eller slutter å lade, så berederen ikke går av og på.
        """
        load = self.load
        mode = load.option(OPT_CHARGE_MODE)
        car_on = load.reason in ("limited", "planned", "charging")
        if self.yielding and (
            not self.option(OPT_WATER_YIELD) or mode not in ("plan", "on") or not car_on
        ):
            self.yielding = False
        if (
            not self.yielding
            and self.option(OPT_WATER_YIELD)
            and mode in ("plan", "on")
            and load.reason == "limited"
        ):
            self.yielding = True
        if not self.yielding or self.must_heat(now):
            return False
        self.reason = "yield_car"
        if on:
            await self._soft_off(now)
            self.reason = "yield_car" if not self.is_on else "finishing"
        return True

    # ------------------------------------------------------------------ tidsplan

    def off_windows(self) -> list[tuple[int, int]]:
        """«03:00-05:00,17:00-22:00» -> [(180, 300), (1020, 1320)] i minutter."""
        windows = []
        for part in str(self.option(OPT_WATER_OFF_WINDOWS)).split(","):
            if "-" not in part:
                continue
            start, end = (p.strip() for p in part.split("-", 1))
            try:
                sh, sm = (int(x) for x in (start.split(":") + ["0"])[:2])
                eh, em = (int(x) for x in (end.split(":") + ["0"])[:2])
            except ValueError:
                continue
            if 0 <= sh < 24 and 0 <= eh <= 24:
                windows.append((sh * 60 + sm, eh * 60 + em))
        return windows

    def _workday(self, now: datetime) -> bool:
        day = dt_util.as_local(now).date()
        if self.load.workday_source:
            return self.load.is_workday(day)
        return day.weekday() < 5

    def in_off_window(self, now: datetime) -> bool:
        """Av-periode på arbeidsdager. Fridager: på hele døgnet."""
        if not self._workday(now):
            return False
        local = dt_util.as_local(now)
        minute = local.hour * 60 + local.minute
        for start, end in self.off_windows():
            if start <= end and start <= minute < end:
                return True
            if start > end and (minute >= start or minute < end):
                return True
        return False

    async def _schedule_step(
        self, now: datetime, on: bool, held: bool, room: float, rated: float
    ) -> None:
        """Tidsplan som «VVB – sparing»: av i periodene, på ellers."""
        temp = self.temperature
        too_cold = (
            self.temp_source is not None
            and temp is not None
            and temp < float(self.option(OPT_WATER_MIN_TEMP))
        )
        if self.in_off_window(now) and not too_cold:
            if not on:
                self.reason = "scheduled_off"
                return
            if await self._soft_off(now):
                self.reason = "scheduled_off"
            return
        self._finish_start = None
        if self.satisfied():
            self.reason = "satisfied"
            if on and not held:
                await self._soft_off(now)
            return
        if on:
            self.reason = "needed" if too_cold else "scheduled_on"
            return
        # Slå på bare med god plass, ellers kobles den ut igjen med en gang.
        # Kaldt vann trenger bare litt margin.
        if room >= rated + self._margin(too_cold):
            self.reason = "needed" if too_cold else "scheduled_on"
            if not held:
                await self._turn_on(now)
        else:
            self.reason = "no_room"

    def _margin(self, urgent: bool) -> float:
        """Plass i tillegg til berederen før den slås på."""
        return MARGIN_W if urgent else float(self.option(OPT_MARGIN))

    async def _turn_on(self, now: datetime) -> bool:
        """Myk innkobling: aldri samtidig med andre laster som slås på."""
        if self.load.recent_switch_on(now):
            self.reason = "staggered"
            return False
        await self._set(True, now)
        self.load.note_switch_on(now, water=True)
        return True

    async def _soft_off(self, now: datetime) -> bool:
        """Slå av først når termostaten har brutt, så releet ikke bryter last.

        Venter til effekten er under grensen, høyst én time. Uten effektsensor
        slås den av med en gang. Er effektsensoren valgt men svarer ikke, ventes
        hele timen (den kan varme). Ved overlast brukes ikke dette: sikringen går foran.
        """
        power = self.power
        unknown = power is None and self.power_source is not None
        if unknown or (
            power is not None and power > float(self.option(OPT_WATER_FINISH_W))
        ):
            self._finish_start = self._finish_start or now
            if (now - self._finish_start).total_seconds() < FINISH_MAX:
                self.reason = "finishing"
                return False
        self._finish_start = None
        await self._set(False, now)
        return True

    async def async_set(self, on: bool, now: datetime) -> None:
        """Slå berederen av eller på."""
        await self._set(on, now)

    async def _set(self, on: bool, now: datetime) -> None:
        self._last_switch = now
        self.load._save()
        self.load.timeline.add(
            "water_on" if on else "water_off",
            "Bereder på" if on else "Bereder av",
            reason=self.reason,
        )
        try:
            await self.load.hass.services.async_call(
                self.entity_id.split(".", 1)[0],
                SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: self.entity_id},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
            _LOGGER.warning("Bereder %s feilet: %s", self.entity_id, err)
