"""Varmtvannsbereder som fleksibel last.

- Må varme: temperaturen er under minimum, eller (uten temperatursensor)
  berederen har gått færre timer enn minimum i døgnet og tiden begynner å bli knapp.
  Da går den foran bilen, men aldri foran sikringen.
- Kan varme: i billige timer når det er plass etter at bilen har fått sitt.
- Over grensen kobles den ut først, før noen ovner.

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
    CONF_WATER_HEATER,
    CONF_WATER_POWER,
    CONF_WATER_TEMP,
    OPT_CHARGE_MODE,
    OPT_MARGIN,
    OPT_WATER_FINISH_W,
    OPT_WATER_HOURS,
    OPT_WATER_MAX_TEMP,
    OPT_WATER_MIN_TEMP,
    OPT_WATER_MODE,
    OPT_WATER_OFF_WINDOWS,
    OPT_WATER_YIELD,
)
from .controller import _number
from .learn import PowerLearner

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
]
MODES = ["auto", "schedule"]
FINISH_MAX = 3600  # s: venter høyst så lenge på at termostaten blir ferdig


DEFAULT_RATED_W = 2000.0  # uten effektsensor: antatt merkeeffekt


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
        self.yielding = False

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
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Gjenopprett."""
        self.learned_power = data.get("learned_power")
        self.runtime = data.get("runtime", 0.0)
        self.day = data.get("day")
        last = dt_util.parse_datetime(str(data.get("last_switch") or ""))
        self._last_switch = dt_util.as_utc(last) if last else None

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
    def drawing_power(self) -> float:
        """Effekt berederen trekker nå (W)."""
        if not self.is_on:
            return 0.0
        power = self.power
        if power is None:
            return self.rated
        return power if power > RUNNING_W else 0.0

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
            self.day = day
            self.runtime = 0.0
        if self._last_sample is not None and self._was_running:
            seconds = (now - self._last_sample).total_seconds()
            if 0 < seconds <= 300:
                self.runtime += seconds
        self._last_sample = now
        self._was_running = self.running
        # Høyeste målte effekt. Mye høyere må holde seg et minutt (se learn.py).
        self.learned_power = self._learner.update(self.learned_power, self.power, now)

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
            return
        rated = self.rated
        own = rated if on and self.running else (self.power or 0.0)
        room = allowed - (base - own)  # plass for berederen
        if await self._yield_to_car(now, on):
            return
        if self.option(OPT_WATER_MODE) == "schedule":
            await self._schedule_step(now, on, held, room, rated)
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

    # ------------------------------------------------------------------ bil foran

    def must_heat(self, now: datetime) -> bool:
        """Vannet trenger varme uansett (går foran bilen)."""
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
        source = self.load.workday_source
        if source:
            state = self.load.hass.states.get(source)
            # Ukjent arbeidsdag: regnes som arbeidsdag
            return state is None or state.state != STATE_OFF
        return dt_util.as_local(now).weekday() < 5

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
