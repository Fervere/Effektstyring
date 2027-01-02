"""Ovnene: målinger, avvik, merkeeffekt og timesmåleren for Effektstyring."""

from __future__ import annotations

import asyncio
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging
import time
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
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from .analysis import Inputs, analyse
from .const import (
    CONF_CONSUMERS,
    CONF_HEATER_POWER,
    CONF_HEATERS,
    CONF_HOUSE_POWER,
    CONF_METER_ENERGY,
    CONF_METER_MODE,
    CONF_NORGES_SENSOR,
    CONF_OPENINGS,
    CONF_OUTDOOR_TEMP,
    CONF_SMOKE,
    CONF_SPOT,
    CONF_STOVE,
    CONF_STOVE_DEVICES,
    CONF_VAC_EXTRA,
    CONF_VENT_OUTDOOR,
    CONF_WORKDAY,
    DEFAULTS,
    DOMAIN,
    EVENT_DEVIATION,
    GROUP_NAMES,
    GROUPS,
    HEATER_CONTROLS,
    HEATER_MODES,
    OPT_AGREEMENT,
    OPT_ALARM_DELAY,
    OPT_CHARGE_MODE,
    OPT_COLD_IDLE,
    OPT_COLD_LIMIT,
    OPT_CONSUMPTION_TAX,
    OPT_ENOVA,
    OPT_FIRE_TEMP,
    OPT_FIXED_FEE,
    OPT_FIXED_PRICE,
    OPT_FLOOR_ALTERNATE,
    OPT_FLOOR_MAX_DROP,
    OPT_FLOOR_PEAK,
    OPT_GRID_DAY,
    OPT_GRID_NIGHT,
    OPT_GRID_VAT,
    OPT_HEATER_CONTROL,
    OPT_HEATER_RATED,
    OPT_HOUR_LIMIT,
    OPT_MARKUP,
    OPT_NORGES_CAP,
    OPT_NORGES_EX,
    OPT_SPOT_INCL_VAT,
    OPT_SPOT_TOTAL,
    OPT_SUPPLIER_MONTHLY,
    OPT_SUPPLIER_VAT,
    OPT_SUPPORT_CAP,
    OPT_SUPPORT_SHARE,
    OPT_SUPPORT_THRESHOLD,
    OPT_TIERS,
    OPT_VAT,
    OPT_WARM_LIMIT,
    OPT_WATER_MODE,
    TIER_WARN_FROM,
)
from .cooking import Cooking
from .cost import CostTracker
from .energy import EnergyCounter
from .floors import FloorAlternator, Peak
from .forecast import (
    day_peaks,
    day_totals,
    hour_profile,
    month_energy,
    rest_of_day,
    tier_forecast,
)
from .heaterlist import HeaterList
from .learn import PowerLearner
from .learning import LearnLog
from .night_temp import PHASE_NIGHT, night_plan, wanted_phase
from .notify import tts_fire_sensors
from .pacer import Pacer
from .prices import Price, PriceSettings, PricesNow, price, prices_now, support
from .rates import local_day, rate, take_over
from .tariff import parse_numbers
from .vacation import Vacation, is_heat_pump
from .ventilation import Ventilation
from .water_plan import spot_prices

_LOGGER = logging.getLogger(__name__)

_MISSING = (STATE_UNAVAILABLE, STATE_UNKNOWN)
NORMAL_MIN_HOURS = 8 * 24  # timer utenom ferie før de regnes som «vanlig»
HOT_BACK = 5.0  # grader under grensen før ovnen styres igjen
HOT_RESUME = 600  # s under det før den styres igjen
PENDING_RETRY = 60  # s mellom hvert forsøk på å sende et settpunkt på nytt
PENDING_TRIES = 3  # forsøk mens ovnen står på før termostatens verdi gjelder
COOL_SETTLE = 600  # s av før nedkjølingen måles (ovnen er fortsatt varm)
COOL_MIN = 1800  # s korteste måling
COOL_MAX = 3 * 3600  # s lengste måling
# Varmetap mot utetemperaturen: grader per time per grad forskjell inne–ute.
# Læres bare når forskjellen er stor nok til å si noe, og brukes først når
# det finnes nok målinger; før det gjelder det vanlige snittet (cool_rate).
LOSS_MIN_DIFF = 3.0
LOSS_MIN_N = 5
# Åpen dør eller vindu (rom uten dørsensor): faller rommet mye raskere enn
# ventet ut fra utetemperaturen (eller snittet), varsles det én gang per gang.
OPEN_AFTER = 1800  # s med nedkjøling før det vurderes
OPEN_FACTOR = 2.5  # minst så mange ganger raskere enn ventet
OPEN_EXTRA = 1.5  # og minst så mange grader i timen mer
OPEN_MIN_DROP = 1.5  # og falt minst så mange grader (tre steg på en 0,5°-føler)
# Termostaten i ovnen blir varm når ovnen står på, og viser for høyt en stund etter.
# Etter en kort oppvarming måles fallet fra temperaturen før ovnen startet.
OPEN_PREHEAT_MAX = 3 * 3600  # s: oppvarming kortere enn dette regnes som kort
OPEN_REPEAT = 6 * 3600  # s før samme rom kan varsle igjen
OPEN_PAUSE = 120  # s åpent før ovnen slås av
CLOSED_RESUME = 60  # s lukket før den styres igjen
OPEN_WARN = 1800  # s åpent før varsel
GOOD_TIME_ROOM = 1.5  # kWh igjen i timen for «god tid for strøm»
DOOR_AFTER = 1800  # s etter lukket som fortsatt regnes som «dør» for oppstarter
# «Fare for effekttopp»: må vare så lenge før varselet går på og av
PEAK_ON_FOR = 60  # s
PEAK_OFF_FOR = 120  # s
DOOR_MODES = ("off", "log", "warn")  # slå av / bare registrer / registrer og varsle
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


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


@dataclass
class Heater:
    """Måledata for én ovn."""

    entity_id: str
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
    mode: str = "auto"  # «auto», «on» (alltid på) eller «off» (alltid av)
    openings: list[str] = field(default_factory=list)  # dører og vinduer
    open_since: datetime | None = None
    closed_since: datetime | None = None
    paused: bool = False  # av fordi dør eller vindu står åpent
    open_warned: bool = False
    door_mode: str = "off"  # «off» slår av, «log» registrerer, «warn» varsler også
    last_closed: datetime | None = None
    open_tick: datetime | None = None
    door_on_today: int = 0  # oppstarter med døren åpen eller like etter
    opened_today: int = 0  # ganger døren er åpnet i dag
    open_seconds_today: float = 0.0
    on_seconds_today: float = 0.0  # tid på i dag (varmer)
    was_on: bool = False  # varmet ved forrige måling
    vacation_off: bool = False  # av mens dere er på ferie
    hot: bool = False  # av for brannfare (rommet over grensen)
    # Styring: «switch» (av og på) eller «setpoint» (senk settpunktet)
    control: str = "switch"
    lower: float = 2.0  # grader senket når listen vil ha den av
    boost: float = 2.0  # grader over settpunktet når listen vil ha den på (med sensor)
    temp_sensor: str | None = None  # ekstern temperatursensor
    normal: float | None = None  # det vanlige settpunktet (det du har valgt)
    lowered: bool = False  # settpunktet er senket av listen
    # Settpunkt valgt på siden som termostaten ikke har tatt imot ennå
    # (mange tar ikke imot ny temperatur mens de står av)
    pending: float | None = None
    pending_tries: int = 0
    pending_sent: float = 0.0

    @property
    def managed(self) -> bool:
        """Effektstyring endrer settpunktet (senk eller ekstern sensor)."""
        return self.control == "setpoint" or bool(self.temp_sensor)

    # Nedkjøling når ovnen er av: glidende snitt i grader per time
    cool_rate: float | None = None
    cool_n: int = 0
    cool_last: float | None = None
    off_since: datetime | None = None
    cool_episode: tuple[datetime, float] | None = None
    cool_outdoor: float | None = None  # ute da målingen startet
    # Varmetap per grad forskjell inne–ute (°/t per °C), glidende snitt
    loss_k: float | None = None
    loss_n: int = 0
    open_suspect: datetime | None = None  # falt mistenkelig fort: dør eller vindu?
    suspect_warned: datetime | None = None  # siste varsel om mistenkt åpen dør
    heat_from: tuple[datetime, float] | None = None  # da ovnen sist begynte å varme

    def cool_at(
        self, outdoor: float | None, inside: float | None = None
    ) -> float | None:
        """Forventet nedkjøling (°/t) ved en utetemperatur, ellers snittet."""
        inside = self.temperature if inside is None else inside
        if (
            self.loss_k is not None
            and self.loss_n >= LOSS_MIN_N
            and outdoor is not None
            and inside is not None
        ):
            return round(max(0.0, self.loss_k * (inside - outdoor)), 2)
        return self.cool_rate

    def door_related(self, now: datetime) -> bool:
        """Døren er åpen, eller lukket for under en halvtime siden."""
        if not self.openings:
            return False
        if self.open_since is not None:
            return True
        return (
            self.last_closed is not None
            and (now - self.last_closed).total_seconds() < DOOR_AFTER
        )

    @property
    def held_off(self) -> bool:
        """Holdes av: dør eller vindu åpent, eller ferie."""
        return self.paused or self.vacation_off or self.hot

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
        self._last_power: float | None = None  # siste effekt før omstart
        # (timestart, kWh, delvis estimert) for siste hele time
        self.completed: tuple[datetime, float, bool] | None = None

    def update(self, now: datetime, power: float | None) -> None:
        """Legg til forbruk frem til nå og husk ny effekt (W)."""
        hour_start = now.replace(minute=0, second=0, microsecond=0)
        value = self._power if self._power is not None else power
        if self._power is None and self._last_power is not None and power is not None:
            # Etter omstart: snittet av effekten før stopp og etter start
            value = (self._last_power + power) / 2
        if power is not None:
            self._last_power = None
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
            "power": self._power,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Gjenopprett etter omstart."""
        if not data.get("hour_start") or not data.get("until"):
            return
        self.hour_start = dt_util.parse_datetime(data["hour_start"])
        self._until = dt_util.parse_datetime(data["until"])
        self.energy = data.get("energy", 0.0)
        self.estimated = data.get("estimated", False)
        self._last_power = data.get("power")


class RotationController:
    """Ovnene i én oppføring: målinger, avvik og listestyringen."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Sett opp tilstand."""
        self.hass = hass
        self.entry = entry
        self.data = dict(entry.data)
        self.house_source: str | None = entry.data.get(CONF_HOUSE_POWER)
        self.heaters: dict[str, Heater] = {
            entity_id: Heater(entity_id)
            for entity_id in entry.data.get(CONF_HEATERS) or []
        }
        openings = entry.data.get(CONF_OPENINGS) or {}
        for heater in self.heaters.values():
            heater.openings = list(openings.get(heater.entity_id) or [])
        self.fire = False
        self.pacer = Pacer()
        # Natt-temperatur per ovn: gjeldende fase og komforttemperaturen som
        # settes tilbake når natten er over
        self.night_phase: dict[str, str] = {}
        self.night_comfort: dict[str, float] = {}
        self.night_applied: dict[str, float] = {}  # natt-temperaturen som er satt
        self.fire_since: datetime | None = None
        self.vacation = Vacation(self)
        # Brannfare per rom: {entitet: {"since", "active", "temp", "cool_since"}}
        self._hot: dict[str, dict[str, Any]] = {}
        configured = entry.data.get(CONF_HEATER_POWER) or {}
        for heater in self.heaters.values():
            heater.power_source = configured.get(heater.entity_id) or find_power_sensor(
                hass, heater.entity_id
            )
        # Gulvvarme som styrer seg selv (bare ferien rører dem): {entitet: effektsensor}
        self.floors: dict[str, str | None] = self.find_floors()
        self._floor_unsub: CALLBACK_TYPE | None = None
        self.floor_alt = FloorAlternator(hass, self.floors, self.pacer)
        self.ventilation = Ventilation(self, entry.data)
        self.floor_alt.on_learn = self._floor_learned
        # Automatikk per gruppe: ovner, gulvvarme, bereder, billader, laststyring
        self.groups: dict[str, bool] = dict.fromkeys(GROUPS, True)
        self.energy_today = 0.0  # kWh for alle ovner
        self.command_failures: list[str] = []
        self.hour = HourMeter()
        self._peak_risk: bool | None = None
        self._peak_since: datetime | None = None  # da estimatet sist skiftet side
        self._peak_hour: datetime | None = None
        self.cost = CostTracker()
        self.energy = EnergyCounter()
        self.learn = LearnLog()
        self._tips: tuple[datetime, list[dict[str, Any]]] | None = None
        self._forecast: tuple[datetime, dict[str, Any]] | None = None
        # Arbeidsdag per dato fra arbeidsdag-sensoren (helligdager), til prognosene
        self.workdays: dict[date, bool] = {}
        self._workdays_at: datetime | None = None
        self._hour_seen: tuple[datetime | None, float] = (None, 0.0)
        self._cost_last: datetime | None = None
        self._meter_stale = False
        # Avvik mot måleren per døgn: [dag, estimert, målt]
        self._meter_day: list = [None, 0.0, 0.0]
        # Laststyringen (load.LoadController) settes av __init__.py
        self.load: Any = None
        # Ovnene i én liste etter avvik
        self.heater_list = HeaterList(self)
        self.cooking = Cooking(self)
        self._learners: dict[str, PowerLearner] = {}

        self._day = dt_util.now().date().isoformat()
        self._last_sample: datetime | None = None
        # Varme totalt (ovner, gulvvarme, bereder): kWh i dag og per døgn
        self.heat_kwh_today = 0.0
        self.heat_days: dict[str, float] = {}
        self._last_heat: float | None = None
        self._last_power: float | None = None
        self._store: Store[dict[str, Any]] = Store(
            hass, _STORE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._lock = asyncio.Lock()
        self._stopping = asyncio.Event()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._smoke_unsub: CALLBACK_TYPE | None = None
        self._smoke_watched: list[str] = []

    # ------------------------------------------------------------------ oppsett

    def option(self, key: str) -> Any:
        """Hent innstilling med standardverdi."""
        return self.entry.options.get(key, DEFAULTS[key])

    @property
    def power_sources(self) -> list[str]:
        """Ovnenes egne effektsensorer."""
        return [h.power_source for h in self.heaters.values() if h.power_source]

    async def async_start(self) -> None:
        """Gjenopprett lagret tilstand og start lyttere."""
        stored = await self._store.async_load()
        if stored:
            self._restore(stored)
        watched = {*self.heaters, *self.power_sources}
        self._watch_smoke()
        for heater in self.heaters.values():
            watched.update(heater.openings)
        if self.house_source:
            watched.add(self.house_source)
        for sensors in self._stove_candidates().values():
            watched.update(sensors)
        self._unsubs.append(
            async_track_state_change_event(self.hass, list(watched), self._handle_state)
        )
        self._watch_floors()
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._handle_tick, timedelta(seconds=60)
            )
        )
        self._unsubs.append(
            self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._handle_stop)
        )
        self.apply_rated()
        self.apply_control(initial=True)
        self.cooking.schedule()
        self.refresh()

    def find_floors(self) -> dict[str, str | None]:
        """Gulvvarmene med effektsensor. Varmepumper er ikke med."""
        configured = self.data.get(CONF_HEATER_POWER) or {}
        return {
            entity_id: configured.get(entity_id)
            or find_power_sensor(self.hass, entity_id)
            for entity_id in self.data.get(CONF_VAC_EXTRA) or []
            if entity_id not in self.heaters
            and not is_heat_pump(self.entry, entity_id)
        }

    @callback
    def _watch_floors(self) -> None:
        if self._floor_unsub is not None:
            self._floor_unsub()
            self._floor_unsub = None
        sources = [f.source for f in self.floor_alt.floors.values() if f.source]
        if sources and not self._stopping.is_set():
            self._floor_unsub = async_track_state_change_event(
                self.hass, sources, self._handle_floor_power
            )

    async def async_floors_changed(self) -> None:
        """En termostat har byttet type til eller fra varmepumpe."""
        self.floors = self.find_floors()
        await self.floor_alt.async_set_floors(self.floors)
        self._watch_floors()

    async def _handle_stop(self, _event: Event) -> None:
        """Lagre ved omstart av Home Assistant."""
        await self._store.async_save(self._as_dict())
        if self.load is not None:
            await self.load.async_save_now()

    async def async_stop(self) -> None:
        """Fullfør pågående kommandoer, stopp lyttere og lagre."""
        self._stopping.set()
        self.cooking.cancel()
        async with self._lock:
            pass
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._floor_unsub is not None:
            self._floor_unsub()
            self._floor_unsub = None
        if self._smoke_unsub is not None:
            self._smoke_unsub()
            self._smoke_unsub = None
        if not self.fire and not self.hass.is_stopping:
            try:
                await self.floor_alt.async_restore_all()
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Kunne ikke sette gulvvarmen tilbake ved stopp")
        await self._store.async_save(self._as_dict())

    def _restore(self, data: dict[str, Any]) -> None:
        stored = data.get("groups") or {}
        for group in GROUPS:
            # Før gruppene gjaldt «Automatikk» bare ovnene
            old = data.get("enabled", True) if group == "heaters" else True
            self.groups[group] = bool(stored.get(group, old))
        self.fire = bool(data.get("fire"))
        self.pacer.rush = self.fire
        since = dt_util.parse_datetime(str(data.get("fire_since") or ""))
        self.fire_since = dt_util.as_utc(since) if since else None
        self.vacation.restore(data.get("vacation"))
        self.cooking.restore(data.get("cooking"))
        self.floor_alt.restore(data.get("floor_alt"))
        self.ventilation.restore(data.get("ventilation"))
        heat = data.get("heat") or {}
        self.heat_days = dict(heat.get("days") or {})
        if heat.get("day") == self._day:
            self.heat_kwh_today = float(heat.get("today") or 0.0)
        self._hot = dict(data.get("hot") or {})
        for entity_id, info in (data.get("control") or {}).items():
            h = self.heaters.get(entity_id)
            if h is not None and isinstance(info, dict):
                h.normal = info.get("normal")
                h.lowered = bool(info.get("lowered"))
        for entity_id, value in (data.get("pending") or {}).items():
            h = self.heaters.get(entity_id)
            if h is not None and isinstance(value, (int, float)):
                h.pending = h.normal = float(value)
        for entity_id, info in self._hot.items():
            if info.get("active") and entity_id in self.heaters:
                self.heaters[entity_id].hot = True
        for entity_id, value in (data.get("cooling") or {}).items():
            if (
                entity_id in self.heaters
                and isinstance(value, list)
                and len(value) == 3
            ):
                h = self.heaters[entity_id]
                h.cool_rate, h.cool_n, h.cool_last = value[0], int(value[1]), value[2]
            elif (
                entity_id in self.heaters
                and isinstance(value, list)
                and len(value) == 5
            ):
                h = self.heaters[entity_id]
                h.cool_rate, h.cool_n, h.cool_last = value[0], int(value[1]), value[2]
                h.loss_k, h.loss_n = value[3], int(value[4])
        for entity_id in data.get("paused") or []:
            if entity_id in self.heaters and self.heaters[entity_id].openings:
                self.heaters[entity_id].paused = True
        for entity_id in data.get("open_warned") or []:
            if entity_id in self.heaters and self.heaters[entity_id].openings:
                self.heaters[entity_id].open_warned = True
        for entity_id, since in (data.get("open_since") or {}).items():
            heater = self.heaters.get(entity_id)
            parsed = dt_util.parse_datetime(str(since))
            if heater is not None and heater.openings and parsed is not None:
                # Døren var åpen før omstart: ikke en ny åpning
                heater.open_since = dt_util.as_utc(parsed)
        if data.get("day") == self._day:
            energy = data.get("energy_today", 0.0)
            # Eldre versjoner lagret per gruppe
            self.energy_today = (
                sum(energy.values()) if isinstance(energy, dict) else float(energy)
            )
            for entity_id, values in data.get("switches_today", {}).items():
                if entity_id in self.heaters:
                    h = self.heaters[entity_id]
                    h.on_today, h.extra_today = values[0], values[1]
                    if len(values) >= 5:
                        h.door_on_today, h.opened_today = values[2], values[3]
                        h.open_seconds_today = float(values[4])
                    if len(values) >= 6:
                        h.on_seconds_today = float(values[5])
        for entity_id, setpoint in data.get("setpoints", {}).items():
            if entity_id in self.heaters:
                self.heaters[entity_id].setpoint = setpoint
        self.night_phase = {
            str(k): str(v) for k, v in (data.get("night_phase") or {}).items()
        }
        self.night_comfort = {
            str(k): float(v) for k, v in (data.get("night_comfort") or {}).items()
        }
        self.night_applied = {
            str(k): float(v) for k, v in (data.get("night_applied") or {}).items()
        }
        for entity_id, value in data.get("max_power", {}).items():
            if entity_id in self.heaters:
                self.heaters[entity_id].learned_power = value
        for entity_id, mode in data.get("modes", {}).items():
            if entity_id in self.heaters and mode in HEATER_MODES:
                self.heaters[entity_id].mode = mode
        self.hour.restore(data.get("hour", {}))
        self.cost.restore(data.get("cost") or {})
        self.cost.fold(self.car_doubles())
        self.energy.restore(data.get("energy") or {})
        self.learn.restore(data.get("learn") or {})
        self.heater_list.restore(data.get("list_changed") or {})
        self.heater_list.restore_learn(data.get("list_learned"))
        self._hour_seen = (self.hour.hour_start, self.hour.energy)

    def _as_dict(self) -> dict[str, Any]:
        return {
            "groups": self.groups,
            "day": self._day,
            "switches_today": {
                h.entity_id: [
                    h.on_today,
                    h.extra_today,
                    h.door_on_today,
                    h.opened_today,
                    round(h.open_seconds_today),
                    round(h.on_seconds_today),
                ]
                for h in self.heaters.values()
            },
            "energy_today": self.energy_today,
            "setpoints": {
                h.entity_id: h.setpoint
                for h in self.heaters.values()
                if h.setpoint is not None
            },
            "night_phase": self.night_phase,
            "night_comfort": self.night_comfort,
            "night_applied": self.night_applied,
            "hour": self.hour.as_dict(),
            "cost": self.cost.as_dict(),
            "energy": self.energy.as_dict(),
            "learn": self.learn.as_dict(),
            "list_changed": self.heater_list.as_dict(),
            "list_learned": self.heater_list.learn_dict(),
            "modes": {
                h.entity_id: h.mode for h in self.heaters.values() if h.mode != "auto"
            },
            "paused": [h.entity_id for h in self.heaters.values() if h.paused],
            "open_warned": [
                h.entity_id for h in self.heaters.values() if h.open_warned
            ],
            "open_since": {
                h.entity_id: h.open_since.isoformat()
                for h in self.heaters.values()
                if h.open_since is not None
            },
            "control": {
                h.entity_id: {"normal": h.normal, "lowered": h.lowered}
                for h in self.heaters.values()
                if h.managed
            },
            "pending": {
                h.entity_id: h.pending
                for h in self.heaters.values()
                if h.pending is not None
            },
            "hot": self._hot,
            "cooling": {
                h.entity_id: [h.cool_rate, h.cool_n, h.cool_last, h.loss_k, h.loss_n]
                for h in self.heaters.values()
                if h.cool_rate is not None or h.loss_k is not None
            },
            "vacation": self.vacation.as_dict(),
            "cooking": self.cooking.as_dict(),
            "floor_alt": self.floor_alt.as_dict(),
            "ventilation": self.ventilation.as_dict(),
            "heat": {
                "day": self._day,
                "today": self.heat_kwh_today,
                "days": self.heat_days,
            },
            "fire": self.fire,
            "fire_since": self.fire_since.isoformat() if self.fire_since else None,
            "max_power": {
                h.entity_id: h.learned_power
                for h in self.heaters.values()
                if h.learned_power is not None
            },
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._as_dict, 10)

    def save_now(self) -> None:
        """Lagre med en gang (det som må overleve en omstart)."""
        self._store.async_delay_save(self._as_dict, 0)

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
            if heater.door_related(dt_util.utcnow()):
                heater.door_on_today += 1
        if (
            heater is not None
            and new is not None
            and new.state == STATE_OFF
            and (old is None or old.state != STATE_OFF)
            and self.heater_list.swapping
        ):
            # Byttet ut, og termostaten meldte «av» først nå: neste ovn slipper å vente
            self.heater_list.request()

    @callback
    def _handle_tick(self, now: datetime) -> None:
        self._watch_smoke()
        self._take_over_rates(now)
        self.refresh()
        if self.vacation.configured:
            self.entry.async_create_background_task(
                self.hass, self.vacation.async_step(now), f"{DOMAIN} ferie"
            )
        self.entry.async_create_background_task(
            self.hass, self._check_hot(now), f"{DOMAIN} brannfare"
        )
        self._schedule_floors(now)
        self._schedule_night(now)
        if self.ventilation.configured:
            self.entry.async_create_background_task(
                self.hass, self.ventilation.async_step(now), f"{DOMAIN} ventilasjon"
            )
        if self._workdays_at is None or now - self._workdays_at > timedelta(hours=24):
            self._workdays_at = now
            self.entry.async_create_background_task(
                self.hass, self.async_refresh_workdays(), f"{DOMAIN} arbeidsdager"
            )
        self.heater_list.request()
        # Sjelden nok til å skåne SD-kort
        if now.minute % 5 == 0:
            self._save()

    @callback
    def _take_over_rates(self, now: datetime) -> None:
        """Nye satser gjelder fra i dag: flytt dem til de vanlige innstillingene.

        Prisene følger datoen uansett. Dette er for at feltene skal vise det som
        gjelder, og kunne endres igjen.
        """
        options = take_over(self.entry.options, local_day(now))
        if options is None:
            return
        self.hass.config_entries.async_update_entry(self.entry, options=options)
        self._forecast = None
        if self.load is not None:
            self.load.rates_changed()

    @callback
    def _schedule_night(self, now: datetime) -> None:
        """Natt-temperatur per ovn: bytt settpunkt ved start og slutt på natten."""
        settings = self.option(OPT_HEATER_CONTROL) or {}
        local = dt_util.as_local(now).time()
        for entity_id, heater in self.heaters.items():
            item = settings.get(entity_id) or {}
            phase = wanted_phase(item, local)
            if phase is None:
                # Ikke (lenger) natt-temperatur: tilbake til komfort hvis natten gjaldt
                self.night_applied.pop(entity_id, None)
                if self.night_phase.pop(entity_id, None) == PHASE_NIGHT:
                    comfort = self.night_comfort.pop(entity_id, None)
                    if comfort is not None:
                        self._set_normal_later(entity_id, comfort)
                continue
            if self.night_phase.get(entity_id) == phase:
                plan = night_plan(item)
                # Ny natt-temperatur valgt mens natten pågår: gjelder med en gang
                if (
                    phase == PHASE_NIGHT
                    and plan is not None
                    and self.night_applied.get(entity_id) not in (None, plan[0])
                ):
                    self.night_applied[entity_id] = plan[0]
                    self._set_normal_later(entity_id, plan[0])
                    self._save()
                continue
            first = entity_id not in self.night_phase
            self.night_phase[entity_id] = phase
            if phase == PHASE_NIGHT:
                plan = night_plan(item)
                if plan is None:
                    continue
                if heater.normal is not None and entity_id not in self.night_comfort:
                    self.night_comfort[entity_id] = heater.normal
                self.night_applied[entity_id] = plan[0]
                self._set_normal_later(entity_id, plan[0])
            elif not first:
                self.night_applied.pop(entity_id, None)
                comfort = self.night_comfort.pop(entity_id, None)
                if comfort is not None:
                    self._set_normal_later(entity_id, comfort)
            self._save()

    def night_info(self, entity_id: str) -> dict[str, Any]:
        """Natt-temperaturen for panelet."""
        item = (self.option(OPT_HEATER_CONTROL) or {}).get(entity_id) or {}
        return {
            "night": item.get("night"),
            "night_from": item.get("night_from"),
            "night_to": item.get("night_to"),
            "night_now": self.night_phase.get(entity_id) == PHASE_NIGHT,
            "comfort": self.night_comfort.get(entity_id),
            # Dagtemperaturen: det vanlige settpunktet, om natten det som
            # settes tilbake om morgenen
            "day": self.night_comfort.get(entity_id)
            if self.night_phase.get(entity_id) == PHASE_NIGHT
            else self.heaters[entity_id].normal
            if entity_id in self.heaters
            else None,
        }

    async def async_set_day(self, entity_id: str, value: float) -> None:
        """Dagtemperaturen (komfort). Om natten: settes tilbake om morgenen."""
        if self.night_phase.get(entity_id) == PHASE_NIGHT:
            self.night_comfort[entity_id] = value
            self._save()
            self._notify()
            return
        await self.async_set_normal(entity_id, value)

    def _set_normal_later(self, entity_id: str, value: float) -> None:
        self.entry.async_create_background_task(
            self.hass, self.async_set_normal(entity_id, value), f"{DOMAIN} natt"
        )

    @callback
    def refresh(self) -> None:
        """Oppdater alle beregninger."""
        now = dt_util.utcnow()
        self._sample(now)
        self._check_fire(now)
        self._track_peak(now)
        for heater in self.heaters.values():
            self._update_heater(heater, now)
        if self.load is not None:
            self.cooking.check_stove(now)
        self._notify()

    # ------------------------------------------------------------------ målinger

    def _sensor_value(self, entity_id: str) -> float | None:
        """Tallverdien til en sensor (f.eks. temperatur), None hvis ukjent."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state in _MISSING:
            return None
        return _number(state.state)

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

    @property
    def house_power(self) -> float | None:
        """Husets totale effekt (W)."""
        return self._power_of(self.house_source) if self.house_source else None

    @property
    def heater_power(self) -> float | None:
        """Sum effekt for alle ovner med egen sensor."""
        values = [self._power_of(e) for e in self.power_sources]
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    def _heating_now(self, heater: Heater) -> bool:
        """Varmer ovnen nå: effekt over 50 W, ellers på og ikke senket."""
        if heater.power_source:
            power = self._power_of(heater.power_source)
            if power is not None:
                return power >= 50
        return self.heater_list.is_on(heater.entity_id)

    @property
    def starts_today(self) -> int:
        """Oppstarter i dag for alle ovnene."""
        return sum(h.on_today for h in self.heaters.values())

    @property
    def on_hours_today(self) -> float:
        """Timer på i dag, summert for alle ovnene."""
        return sum(h.on_seconds_today for h in self.heaters.values()) / 3600

    def heat_now(self) -> dict[str, float]:
        """Effekt nå (W): ovner (målt, ellers merkeeffekt når på), gulvvarme, bereder."""
        heaters = 0.0
        for heater in self.heaters.values():
            power = self._power_of(heater.power_source) if heater.power_source else None
            if power is None:
                state = self.hass.states.get(heater.entity_id)
                on = state is not None and state.state not in (STATE_OFF, *_MISSING)
                power = (heater.max_power or 0.0) if on else 0.0
            heaters += max(power, 0.0)
        floors = 0.0
        for source in self.floors.values():
            power = self._power_of(source) if source else None
            floors += max(power or 0.0, 0.0)
        out = {"heaters": heaters, "floors": floors}
        water = self.load.water if self.load is not None else None
        if water is not None and water.configured:
            out["water"] = max(water.power or 0.0, 0.0)
        return out

    def heat_max(self) -> dict[str, float]:
        """Mest mulig (W) per gruppe."""
        heaters = sum(h.max_power or 0.0 for h in self.heaters.values())
        floors = sum(f.peak for f in self.floor_alt.floors.values())
        out = {"heaters": heaters, "floors": floors}
        water = self.load.water if self.load is not None else None
        if water is not None and water.configured:
            out["water"] = water.learned_power or 0.0
        return out

    def missing_power_sources(self) -> list[str]:
        """Effektsensorer uten gyldig verdi."""
        return [e for e in self.power_sources if self._power_of(e) is None]

    @property
    def heaters_on(self) -> list[str]:
        """Ovnene som står på."""
        return [
            e
            for e in self.heaters
            if (state := self.hass.states.get(e)) is not None
            and state.state not in (STATE_OFF, *_MISSING)
        ]

    @property
    def hour_energy(self) -> float | None:
        """kWh så langt i inneværende time."""
        return self.hour.energy if self.hour.hour_start else None

    @property
    def hour_projected(self) -> float | None:
        """Estimert kWh ved timens slutt."""
        return self.hour.projected(dt_util.utcnow())

    @property
    def peak_limit(self) -> float:
        """Grensen for timen (kWh): den laststyringen bruker, ellers den faste.

        Styres det etter kapasitetstrinnet, er det trinnet som gjelder. Med den
        faste grensen ville varselet gått når bilen lader opp mot trinngrensen,
        slik den skal.
        """
        used = self.load.hour_limit_used if self.load is not None else None
        return float(used or self.option(OPT_HOUR_LIMIT))

    @property
    def peak_risk(self) -> bool | None:
        """Sann når timen ser ut til å passere grensen (se _track_peak)."""
        return self._peak_risk

    def _track_peak(self, now: datetime) -> None:
        """Fare for effekttopp, uten å slå ut på korte topper.

        Timen må ha gått en stund (TIER_WARN_FROM), og estimatet må ligge over
        grensen i PEAK_ON_FOR før varselet går på, og under i PEAK_OFF_FOR før
        det går av. Er grensen alt passert i kWh, gjelder det uansett.
        """
        limit = self.peak_limit
        projected = self.hour.projected(now)
        if limit <= 0 or projected is None:
            self._peak_risk = self._peak_since = None
            return
        if self._peak_risk is None or self.hour.hour_start != self._peak_hour:
            # Ny time: forrige times fare er over
            self._peak_hour = self.hour.hour_start
            self._peak_risk = False
            self._peak_since = None
        if self.hour.energy > limit:
            self._peak_risk = True
            self._peak_since = None
            return
        late = dt_util.as_local(now).minute >= TIER_WARN_FROM
        over = late and projected > limit
        if over == self._peak_risk:
            self._peak_since = None
            return
        self._peak_since = self._peak_since or now
        wait = PEAK_ON_FOR if over else PEAK_OFF_FOR
        if (now - self._peak_since).total_seconds() >= wait:
            self._peak_risk = over
            self._peak_since = None

    def _close_day(self) -> None:
        """Døgnet er over: av/på-tellingen går inn i ukestatistikken."""
        stats = self.load.stats if self.load is not None else None
        for heater in self.heaters.values():
            if stats is not None:
                stats.heater_day(heater.entity_id, heater.on_today, heater.extra_today)
            heater.on_today = heater.extra_today = 0
            heater.door_on_today = heater.opened_today = 0
            heater.open_seconds_today = 0.0
            heater.on_seconds_today = 0.0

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
        """Summer energi siden forrige kontroll."""
        today = dt_util.now().date().isoformat()
        if today != self._day:
            self._close_day()
            self.heat_days = dict(
                sorted(
                    {**self.heat_days, self._day: round(self.heat_kwh_today, 2)}.items()
                )[-14:]
            )
            self.heat_kwh_today = 0.0
            self._day = today
            self.energy_today = 0.0
            self._last_sample = dt_util.as_utc(dt_util.start_of_local_day())
        if self._last_sample is not None and self._last_power is not None:
            seconds = (now - self._last_sample).total_seconds()
            if 0 < seconds <= _MAX_GAP:
                self.energy_today += self._last_power * seconds / 3_600_000
        if self._last_sample is not None and self._last_heat is not None:
            seconds = (now - self._last_sample).total_seconds()
            if 0 < seconds <= _MAX_GAP:
                self.heat_kwh_today += self._last_heat * seconds / 3_600_000
                for heater in self.heaters.values():
                    if heater.was_on:
                        heater.on_seconds_today += seconds
        for heater in self.heaters.values():
            heater.was_on = self._heating_now(heater)
        self._last_sample = now
        self._last_power = self.heater_power
        self._last_heat = sum(self.heat_now().values())
        if self.house_source:
            self.hour.update(now, self.house_power)
            self._add_cost(now)

    def _price(self, source: str | None) -> float | None:
        """Pris i kr/kWh fra en sensor (øre regnes om)."""
        state = self.hass.states.get(source) if source else None
        value = _number(state.state) if state is not None else None
        if value is None:
            return None
        unit = str(state.attributes.get("unit_of_measurement") or "").lower()
        return value / 100 if unit.startswith("øre") else value

    @property
    def spot_price(self) -> float | None:
        """Spotprisen nå i kr/kWh."""
        return self._price(self.data.get(CONF_SPOT))

    def price_settings(self, now: datetime | None = None) -> PriceSettings:
        """Satsene fra innstillingene, slik de gjelder på tidspunktet."""
        options = self.entry.options
        day = local_day(now)

        def o(key: str) -> Any:
            return rate(options, key, day)

        def kr(key: str) -> float:
            # Innstillingene er i øre per kWh
            return float(o(key)) / 100

        vat = 1 + float(o(OPT_VAT)) / 100
        # Strømselskap og nettselskap oppgis gjerne med mva; modellen regner uten
        sup = vat if o(OPT_SUPPLIER_VAT) else 1.0
        grid = vat if o(OPT_GRID_VAT) else 1.0
        return PriceSettings(
            agreement=str(o(OPT_AGREEMENT)),
            norgespris=kr(OPT_NORGES_EX),
            fixed=kr(OPT_FIXED_PRICE) / sup,
            markup=kr(OPT_MARKUP) / sup,
            grid_day=kr(OPT_GRID_DAY) / grid,
            grid_night=kr(OPT_GRID_NIGHT) / grid,
            consumption_tax=kr(OPT_CONSUMPTION_TAX),
            enova=kr(OPT_ENOVA),
            vat=float(o(OPT_VAT)),
            support_threshold=kr(OPT_SUPPORT_THRESHOLD),
            support_share=float(o(OPT_SUPPORT_SHARE)),
            support_cap=float(o(OPT_SUPPORT_CAP)),
            norges_cap=float(o(OPT_NORGES_CAP)),
        )

    def prices(self, now: datetime | None = None) -> PricesNow:
        """Prisene nå, alt inkludert. Valgte sensorer går foran utregningen."""
        now = now or dt_util.utcnow()
        settings = self.price_settings(now)
        raw = self.spot_price
        total_spot = bool(self.option(OPT_SPOT_TOTAL))
        spot_ex = None
        if raw is not None and not total_spot:
            spot_ex = (
                raw / (1 + settings.vat / 100)
                if self.option(OPT_SPOT_INCL_VAT)
                else raw
            )
        night = self.load.is_cheap_hour(now) if self.load is not None else False
        month = self.cost.months.get(dt_util.as_local(now).strftime("%Y-%m"))
        result = prices_now(settings, spot_ex, night, month["kwh"] if month else 0.0)
        if raw is not None and total_spot:
            result.spot = result.over_cap = Price(raw, {})
            if settings.agreement == "spot":
                result.agreement = result.spot
        if self.data.get(CONF_NORGES_SENSOR):
            value = self._price(self.data[CONF_NORGES_SENSOR])
            if value is not None:
                result.norgespris = Price(value, {})
                if settings.agreement == "norgespris":
                    result.agreement = result.norgespris
        return result

    def slot_prices(
        self,
        start: datetime,
        end: datetime,
        agreement: str | None = None,
        known_only: bool = False,
    ) -> list[tuple[datetime, datetime, float]]:
        """Hele prisen (kr/kWh) per kvarter fra start til end, med avtalen din.

        Spotavtale: Nord Pool-prisene for hvert kvarter (snittet der de mangler,
        eller hoppes over med known_only). Norgespris og fastpris: lik
        energipris, så det er nettleien (dag/natt) som skiller.
        agreement: regn med en annen avtale enn den valgte (berederens spotmodus).
        """
        settings = self.price_settings(start)
        if agreement is not None:
            settings.agreement = agreement
        day = local_day(start)
        spot: list[tuple[datetime, datetime, float]] = []
        scale = 1.0
        if settings.agreement == "spot":
            source = self.data.get(CONF_SPOT)
            state = self.hass.states.get(source) if source else None
            if state is not None:
                spot = spot_prices(dict(state.attributes))
                unit = str(state.attributes.get("unit_of_measurement") or "")
                scale = 0.01 if unit.lower().startswith("øre") else 1.0
        known = [v * scale for _s, _e, v in spot]
        fallback = sum(known) / len(known) if known else self.spot_price
        total_spot = bool(self.option(OPT_SPOT_TOTAL))
        vat = 1 + settings.vat / 100
        month = self.cost.months.get(dt_util.as_local(start).strftime("%Y-%m"))
        month_kwh = month["kwh"] if month else 0.0
        out: list[tuple[datetime, datetime, float]] = []
        moment = start
        i = 0
        while moment < end:
            boundary = moment.replace(second=0, microsecond=0) + timedelta(
                minutes=15 - moment.minute % 15
            )
            if local_day(moment) != day:
                # Nye satser kan gjelde fra midnatt
                day = local_day(moment)
                settings = self.price_settings(moment)
                if agreement is not None:
                    settings.agreement = agreement
            night = self.load.is_cheap_hour(moment) if self.load is not None else False
            if settings.agreement == "spot":
                while i < len(spot) and spot[i][1] <= moment:
                    i += 1
                found = i < len(spot) and spot[i][0] <= moment
                if known_only and not found:
                    moment = boundary
                    continue
                raw = spot[i][2] * scale if found else fallback
                if raw is None:
                    total = price(settings, 0.0, night).total
                elif total_spot:
                    total = raw
                else:
                    ex = raw / vat if self.option(OPT_SPOT_INCL_VAT) else raw
                    total = price(
                        settings, ex, night, support(settings, ex, month_kwh)
                    ).total
            elif settings.agreement == "fixed":
                total = price(settings, settings.fixed, night).total
            else:
                total = price(settings, settings.norgespris, night).total
            out.append((moment, min(boundary, end), round(total, 4)))
            moment = boundary
        return out

    def monthly_fees(self) -> dict[str, float]:
        """Faste beløp per måned, med mva."""
        vat = 1 + float(self.option(OPT_VAT)) / 100
        supplier = float(self.option(OPT_SUPPLIER_MONTHLY) or 0)
        grid = float(self.option(OPT_FIXED_FEE) or 0)
        return {
            "supplier": supplier if self.option(OPT_SUPPLIER_VAT) else supplier * vat,
            "grid": grid if self.option(OPT_GRID_VAT) else grid * vat,
        }

    @property
    def norgespris(self) -> float | None:
        """Norgespris nå, alt inkludert."""
        return self.prices().norgespris.total

    def car_doubles(self) -> set[str]:
        """Valgte forbrukere som er bilens egen måling av ladingen.

        Laderen måler den samme strømmen. Bilen teller dessuten lading andre steder.
        """
        load = self.load
        if load is None or not load.charger_power_source or not load.soc_source:
            return set()
        registry = er.async_get(self.hass)
        soc = registry.async_get(load.soc_source)
        if soc is None or soc.device_id is None:
            return set()
        return {
            source
            for source in self.data.get(CONF_CONSUMERS) or []
            if source != load.charger_power_source
            and (entry := registry.async_get(source)) is not None
            and entry.device_id == soc.device_id
        }

    def consumers(self) -> dict[str, tuple[str, str]]:
        """Forbrukere med effektsensor: nøkkel -> (sensor, navn)."""
        out: dict[str, tuple[str, str]] = {}
        load = self.load
        for heater in self.heaters.values():
            if heater.power_source:
                name = load.name(heater.entity_id) if load else heater.entity_id
                out[heater.entity_id] = (heater.power_source, name)
        for entity_id, source in self.floors.items():
            if source:
                name = load.name(entity_id) if load else entity_id
                out[entity_id] = (source, name)
        vent = self.ventilation
        if vent.configured and vent.power_source:
            out[vent.fan] = (vent.power_source, "Ventilasjon")
        if load is not None and load.water.power_source:
            out["water"] = (load.water.power_source, "Bereder")
        if load is not None and load.charger_power_source:
            out["charger"] = (load.charger_power_source, "Billader")
        out.update(self.stove_sources())
        used = {source for source, _ in out.values()} | self.car_doubles()
        for source in self.data.get(CONF_CONSUMERS) or []:
            if source not in used:
                out[source] = (source, self._device_name(source))
        return out

    def _stove_candidates(self) -> dict[str, list[str]]:
        """Komfyr, platetopp og stekeovn: valgt sensor eller enhet -> effektsensorer."""
        out = {source: [source] for source in self.data.get(CONF_STOVE) or []}
        registry = er.async_get(self.hass)
        for device_id in self.data.get(CONF_STOVE_DEVICES) or []:
            sensors = sorted(
                e.entity_id
                for e in er.async_entries_for_device(registry, device_id)
                if e.domain == "sensor"
                and (e.device_class or e.original_device_class) == "power"
            )
            if sensors and not any(s in out for s in sensors):
                out[device_id] = sensors  # ikke hvis en av dem er valgt for seg
        return out

    def stove_sources(self) -> dict[str, tuple[str, str]]:
        """Valgt sensor eller enhet -> (sensoren som brukes nå, navn)."""
        out: dict[str, tuple[str, str]] = {}
        for key, sensors in self._stove_candidates().items():
            # Noen enheter måler hver fase eller sone i tillegg til summen
            source = max(sensors, key=lambda s: self._power_of(s) or 0.0)
            out[key] = (source, self._device_name(source))
        return out

    @property
    def has_stove(self) -> bool:
        """Komfyr, platetopp eller stekeovn er valgt."""
        return bool(self.data.get(CONF_STOVE) or self.data.get(CONF_STOVE_DEVICES))

    @property
    def stove_power(self) -> float | None:
        """Effekten til komfyr, platetopp og stekeovn nå (W), None når ukjent."""
        values = [self._power_of(s) for s, _ in self.stove_sources().values()]
        known = [max(v, 0.0) for v in values if v is not None]
        return round(sum(known), 1) if known else None

    def top_consumers(
        self, exclude: tuple[str, ...] = (), limit: int = 3, min_w: float = 500.0
    ) -> list[tuple[str, float]]:
        """De som bruker mest akkurat nå: [(navn, W)], størst først."""
        out = []
        for key, (source, name) in self.consumers().items():
            if key in exclude:
                continue
            watts = self._power_of(source)
            if watts is not None and watts >= min_w:
                out.append((name, watts))
        return sorted(out, key=lambda x: -x[1])[:limit]

    def power_now(self) -> dict[str, Any]:
        """Hva bruker strøm akkurat nå (W), gruppert: ovner, gulv, bereder, bil …

        Resten av huset er husets effekt minus det som måles for seg.
        """
        groups: dict[str, dict[str, Any]] = {}

        def add(key: str, name: str, watts: float) -> None:
            group = groups.setdefault(key, {"key": key, "name": name, "w": 0.0})
            group["w"] += watts

        stove = self.stove_sources()
        for key, (source, name) in self.consumers().items():
            watts = self._power_of(source)
            if watts is None or watts <= 0:
                continue
            if key in stove:
                add("stove", "Komfyr", watts)
            elif key in self.heaters:
                add("heaters", "Ovner", watts)
            elif key in self.floors:
                add("floors", "Gulvvarme", watts)
            else:
                add(key, name, watts)
        load = self.load
        if load is not None and "charger" not in groups and (load.car_w or 0) > 0:
            add("charger", "Billader", float(load.car_w))
        house = load.house if load is not None else None
        measured = sum(g["w"] for g in groups.values())
        items = sorted(groups.values(), key=lambda g: -g["w"])
        for item in items:
            item["w"] = round(item["w"])
        return {
            "house": round(house) if house is not None else None,
            "groups": items,
            "rest": round(max(house - measured, 0.0)) if house is not None else None,
        }

    def top_text(self, exclude: tuple[str, ...] = ()) -> str:
        """«varmepumpe 2,1 kW, bereder 2,0 kW», eller tom."""
        return ", ".join(
            f"{name.lower()} {watts / 1000:.1f} kW".replace(".", ",")
            for name, watts in self.top_consumers(exclude)
        )

    def _device_name(self, entity_id: str) -> str:
        """Enhetens navn (f.eks. «Vaskemaskin»), ellers sensorens."""
        entry = er.async_get(self.hass).async_get(entity_id)
        if entry is not None and entry.device_id:
            device = dr.async_get(self.hass).async_get(entry.device_id)
            if device is not None and (device.name_by_user or device.name):
                return device.name_by_user or device.name
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id

    def tips(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Analyse av forbruket (mellomlagret i 5 minutter)."""
        now = now or dt_util.utcnow()
        cached = self._tips
        if cached is not None and (now - cached[0]).total_seconds() < 300:
            return cached[1]
        load = self.load
        if load is None:
            return []
        names = {k: name for k, (_s, name) in self.consumers().items()}
        flexible = [k for k in ("water", "charger") if k in names]
        flexible += [s for s in self.data.get(CONF_CONSUMERS) or [] if s in names]
        inp = Inputs(
            now=now,
            hourly=self.normal_hourly(now),
            names=names,
            flexible=flexible,
            heaters={
                h.entity_id: {
                    "rated": h.max_power,
                    "deviation": h.deviation,
                    "on_today": h.on_today,
                    "door_on_today": h.door_on_today,
                    "opened_today": h.opened_today,
                    "open_minutes": round(h.open_seconds_today / 60),
                    "cool_rate": h.cool_rate,
                    "cool_n": h.cool_n,
                    "loss_k": h.loss_k,
                    "loss_n": h.loss_n,
                    "cool_now": h.cool_at(self.outdoor_temp),
                }
                for h in self.heaters.values()
            },
            daily_peaks=load.daily_peaks,
            tiers=parse_numbers(load.option(OPT_TIERS)),
            prices=load.tier_prices(),
            status=load.tariff_status(now) if self.house_source else None,
            is_cheap=load.is_cheap_hour,
            water_mode=load.water.option(OPT_WATER_MODE)
            if load.water.configured
            else None,
            charge_mode=load.option(OPT_CHARGE_MODE) if load.charger else None,
            meter=bool(self.data.get(CONF_METER_ENERGY)),
            meter_deviation=self.learn.meter_deviation(),
            water_history=load.water.history,
            water_power=bool(load.water.power_source),
            outdoor=self.outdoor_temp,
        )
        result = analyse(inp)
        self._tips = (now, result)
        return result

    async def async_refresh_workdays(self) -> None:
        """Spør arbeidsdag-integrasjonen om de siste 31 og neste 40 døgnene.

        workday.check_date tar helligdager med. Uten sensoren, eller med en
        sensor fra en annen integrasjon, brukes mandag–fredag.
        """
        source = self.data.get(CONF_WORKDAY)
        if not source or not self.hass.services.has_service("workday", "check_date"):
            return
        today = dt_util.now().date()
        result: dict[date, bool] = {}
        for n in range(-31, 41):
            day = today + timedelta(days=n)
            try:
                response = await self.hass.services.async_call(
                    "workday",
                    "check_date",
                    {"entity_id": source, "check_date": day.isoformat()},
                    blocking=True,
                    return_response=True,
                )
            except Exception:  # noqa: BLE001 - annen sensor, eller ikke klar ennå
                _LOGGER.debug("Fikk ikke arbeidsdag for %s fra %s", day, source)
                return
            value = (response or {}).get(source, {}).get("workday")
            if isinstance(value, bool):
                result[day] = value
        if result:
            self.workdays = result
            self._forecast = None

    def normal_hourly(self, now: datetime) -> dict[str, dict[str, float]]:
        """Timeloggen uten feriene: det huset bruker til vanlig.

        Er det mindre enn åtte døgn igjen, brukes alt.
        """
        hourly = self.cost.hourly
        spans = self.vacation.spans(now)
        if not spans:
            return hourly
        normal = {
            key: values
            for key, values in hourly.items()
            if (start := dt_util.parse_datetime(key)) is None
            or not any(a < start + timedelta(hours=1) and start < b for a, b in spans)
        }
        return normal if len(normal) >= NORMAL_MIN_HOURS else hourly

    def forecast(self, now: datetime | None = None) -> dict[str, Any]:
        """Prognoser for trinnet, resten av dagen og regningen (5 min mellomlager)."""
        now = now or dt_util.utcnow()
        cached = self._forecast
        if cached is not None and (now - cached[0]).total_seconds() < 300:
            return cached[1]
        load = self.load
        if load is None or not self.house_source:
            return {}
        local = dt_util.as_local(now)
        today = local.date()
        month = today.isoformat()[:7]
        hourly = self.normal_hourly(now)
        away = self.vacation.away_forecast(now)
        tiers = parse_numbers(load.option(OPT_TIERS))
        prices = load.tier_prices()
        workdays = self.workdays
        profile = hour_profile(hourly, today, workdays)
        day = rest_of_day(profile, now, workdays, away)
        history = day_peaks(hourly, today)
        # Målerens døgntopper i måneden er riktigere enn timeloggen
        for d, v in load.daily_peaks.items():
            parsed = dt_util.parse_date(d)
            if (
                parsed is not None
                and parsed < today
                and (hourly is self.cost.hourly or not self.vacation.away_on(parsed))
            ):
                history[parsed] = v
        month_peaks = {
            d: v
            for d, v in load.daily_peaks.items()
            if d.startswith(month) and d != today.isoformat()
        }
        today_peak = max(
            load.daily_peaks.get(today.isoformat(), 0.0), self.hour_projected or 0.0
        )
        result: dict[str, Any] = {
            "day": {
                "hours": {f"{h:02d}": v for h, v in day.hours.items()},
                "peak": day.peak,
                "peak_hour": day.peak_hour,
            }
        }
        tier = tier_forecast(
            month_peaks,
            today_peak,
            now,
            history,
            tiers,
            prices,
            day.peak,
            workdays,
            away,
        )
        result["tier"] = tier.as_dict(tiers) if tier else None
        m = self.cost.months.get(month) or {}
        so_far_kwh = float(m.get("kwh", 0.0))
        so_far_cost = m.get("actual", m.get("norges"))
        fallback = so_far_cost / so_far_kwh if so_far_cost and so_far_kwh > 0 else None
        energy = month_energy(
            profile,
            now,
            so_far_kwh,
            so_far_cost,
            day_totals(hourly, today),
            fallback,
            workdays,
            away,
        )
        result["energy"] = None if energy is None else energy.__dict__
        fees = self.monthly_fees()
        fixed = fees["grid"] + fees["supplier"]
        if (
            energy is not None
            and energy.cost is not None
            and tier is not None
            and tier.expected_cost is not None
        ):
            result["bill"] = {
                "expected": round(energy.cost + tier.expected_cost + fixed),
                "low": round((energy.cost_low or energy.cost) + tier.cost_low + fixed),
                "high": round(
                    (energy.cost_high or energy.cost) + tier.cost_high + fixed
                ),
                "energy": energy.cost,
                "capacity": round(tier.expected_cost),
                "fixed": round(fixed),
            }
        cap = float(self.option(OPT_NORGES_CAP))
        if (
            energy is not None
            and cap > 0
            and self.option(OPT_AGREEMENT) == "norgespris"
        ):
            result["cap"] = {
                "cap": cap,
                "kwh": energy.kwh,
                "kwh_high": energy.kwh_high,
                "over": round(max(0.0, energy.kwh - cap), 1),
            }
        if self.option(OPT_AGREEMENT) == "spot":
            result["tomorrow"] = self._tomorrow(now)
        self._forecast = (now, result)
        return result

    def _tomorrow(self, now: datetime) -> dict[str, Any] | None:
        """Billigste tre timer og dyreste time i morgen (spotavtale)."""
        source = self.data.get(CONF_SPOT)
        state = self.hass.states.get(source) if source else None
        if state is None:
            return None
        tomorrow = dt_util.as_local(now).date() + timedelta(days=1)
        hours: dict[int, list[float]] = {}
        for start, _end, value in spot_prices(dict(state.attributes)):
            local = dt_util.as_local(start)
            if local.date() == tomorrow:
                hours.setdefault(local.hour, []).append(value)
        if len(hours) < 20:
            return None
        avg = {h: sum(v) / len(v) for h, v in hours.items()}
        best = min(
            (h for h in range(22) if all(x in avg for x in (h, h + 1, h + 2))),
            key=lambda h: avg[h] + avg[h + 1] + avg[h + 2],
            default=None,
        )
        dear = max(avg, key=avg.get)
        return {
            "cheap_start": best,
            "dear_hour": dear,
            "spread": round(max(avg.values()) - min(avg.values()), 3),
        }

    def _schedule_floors(self, now: datetime) -> None:
        if self.fire or not self.floor_alt.floors:
            return
        skip = set(self.vacation.applied)
        if self.vacation.configured and self.vacation.away_now(now):
            skip |= set(self.floors)
        self.entry.async_create_background_task(
            self.hass,
            self._floor_step(
                now,
                bool(self.option(OPT_FLOOR_ALTERNATE)) and self.auto("floors"),
                skip,
            ),
            f"{DOMAIN} gulvvarme",
        )

    @callback
    def _handle_floor_power(self, _event: Event) -> None:
        """En gulvvarme startet eller stoppet: reager med en gang."""
        self._schedule_floors(dt_util.utcnow())

    async def _floor_step(self, now: datetime, enabled: bool, skip: set[str]) -> None:
        if self.fire:
            return  # brannalarmen slo dem av: et nytt settpunkt kan slå dem på
        self.floor_alt.cold = float(self.option(OPT_FLOOR_MAX_DROP))

        def snap() -> list[tuple[bool, float | None]]:
            return [(f.waiting, f.normal) for f in self.floor_alt.floors.values()]

        before = snap()
        await self.floor_alt.async_step(now, enabled, skip, self._floor_peak(now))
        if snap() != before:
            # Fast temperatur og venting må ikke gå tapt ved omstart
            self._save()

    def _floor_peak(self, now: datetime) -> Peak | None:
        """Timen og grensen, når gulvene skal vente ved effekttopp."""
        if not self.option(OPT_FLOOR_PEAK) or not self.auto("floors"):
            return None
        # Samme grense som laststyringen bruker (fast eller fra kapasitetstrinnet)
        limit = (self.load.hour_limit_used if self.load is not None else None) or 0.0
        projected = self.hour.projected(now)
        if limit <= 0 or projected is None or self.hour.hour_start is None:
            return None
        end = self.hour.hour_start + timedelta(hours=1)
        # Bilen strupes av laststyringen når huset trenger plassen: gulvet skal
        # ikke vente på den, bare på resten av huset
        car_w = self.load.car_w if self.load is not None else 0.0
        projected -= (
            max(car_w or 0.0, 0.0) / 1000 * max((end - now).total_seconds(), 0) / 3600
        )
        return Peak(limit, projected, end)

    def _floor_learned(self, entity_id: str, minutes: float) -> None:
        name = self.load.name(entity_id) if self.load else entity_id
        self.learn.track(
            "floors",
            f"floor:{entity_id}",
            f"{name}: varmetid",
            minutes,
            "min",
            "snitt av de siste varmeperiodene",
            threshold=0.1,
        )

    def good_time(self, now: datetime | None = None) -> tuple[bool, dict[str, Any]]:
        """God tid for å bruke strøm nå: billig nettleie og plass i timen."""
        now = now or dt_util.utcnow()
        p = self.prices(now)
        settings = self.price_settings(now)
        cheap_grid = p.night and settings.grid_night < settings.grid_day
        load = self.load
        status = load.tariff_status(now) if load is not None else None
        used = self.hour_projected or 0.0
        room = None if status is None else round(status.hour_allows - used, 2)
        level = load.level if load is not None else 0
        reasons = []
        if not cheap_grid:
            reasons.append("dagpris i nettleien")
        if room is not None and room < GOOD_TIME_ROOM:
            reasons.append(f"timen har bare {room:.1f} kWh igjen")
        if level > 0:
            reasons.append("laststyringen kobler ut nå")
        return not reasons, {
            "cheap_grid": cheap_grid,
            "room_kwh": None if room is None else round(room, 1),
            "price": round(p.agreement.total, 4) if p.agreement else None,
            "why_not": ", ".join(reasons) or None,
        }

    def bill_forecast(self, now: datetime | None = None) -> tuple[float | None, dict]:
        """Hele månedens strømregning (strøm, kapasitetsledd, faste beløp)."""
        now = now or dt_util.utcnow()
        bill = (self.forecast(now) or {}).get("bill")
        if bill:
            return bill["expected"], {**bill, "method": "prognose"}
        # Før prognosen er klar: forbruket så langt skalert til hele måneden
        local = dt_util.as_local(now)
        days = monthrange(local.year, local.month)[1]
        elapsed = (local.day - 1) + local.hour / 24 + local.minute / 1440
        m = self.cost.months.get(local.date().isoformat()[:7]) or {}
        so_far = m.get("actual", m.get("norges"))
        if not so_far or elapsed < 1:
            return None, {"method": "venter"}
        energy = so_far / elapsed * days
        status = self.load.tariff_status(now) if self.load is not None else None
        capacity = (status.cost or 0.0) if status is not None else 0.0
        fees = self.monthly_fees()
        fixed = fees["grid"] + fees["supplier"]
        return round(energy + capacity + fixed), {
            "method": "skalert",
            "energy": round(energy),
            "capacity": round(capacity),
            "fixed": round(fixed),
        }

    def learned_values(self) -> dict[str, Any]:
        """Alle lærte verdier nå, til døgnbildet."""
        values: dict[str, Any] = {
            f"heater:{h.entity_id}": round(h.learned_power)
            for h in self.heaters.values()
            if h.learned_power
        }
        load = self.load
        if load is not None:
            water = load.water
            if water.configured:
                values["water_power"] = round(water.rated)
                for block in ("night", "day", "spot"):
                    if water.needs.get(block):
                        values[f"water_{block}"] = round(
                            water.need(block).total_seconds() / 60
                        )
                if water.full_temp is not None:
                    values["water_full_temp"] = water.full_temp
            tuner = load.tuner
            for kind in ("stable", "buffer", "step"):
                value = getattr(tuner, kind)
                if value is not None:
                    values[f"tune_{kind}"] = value
            if load.battery.learned is not None:
                values["battery"] = load.battery.learned
            if water.configured and water.checks:
                values["water_check"] = water.check_interval
                values["water_quiet"] = water.quiet_after
        for h in self.heaters.values():
            if h.cool_rate is not None:
                values[f"cool:{h.entity_id}"] = h.cool_rate
        for f in self.floor_alt.floors.values():
            if f.runs:
                values[f"floor:{f.entity_id}"] = round(f.expected_run)
        for entity_id, item in self.vacation.learned.items():
            if item.get("heat"):
                values[f"vac_heat:{entity_id}"] = item["heat"]
            if item.get("cool"):
                values[f"vac_cool:{entity_id}"] = item["cool"]
        deviation = self.learn.meter_deviation()
        if deviation is not None:
            values["meter_dev"] = deviation
        return values

    def _meter_hour(self, start: datetime, kwh: float) -> None:
        """Måleren har gitt en hel time: bruk den i kapasitetsleddet og kostnaden."""
        if not 0 <= kwh < 100:
            return
        completed = self.hour.completed
        estimate = completed[1] if completed and completed[0] == start else None
        if self.load is not None:
            self.load.meter_hour(start, kwh)
        if estimate is not None and abs(kwh - estimate) <= max(1.0, estimate):
            self.cost.correct(start, kwh - estimate)
        if estimate is not None:
            self._track_deviation(start, estimate, kwh)

    def _track_deviation(
        self, start: datetime, estimate: float, measured: float
    ) -> None:
        """Varsle når effekten og måleren er uenige med mer enn 5 % et døgn."""
        day = dt_util.as_local(start).date().isoformat()
        current, est, met = self._meter_day
        if current is not None and current != day and met > 5:
            share = abs(est - met) / met
            if share > 0.05 and self.load is not None:
                self.load._send(
                    "⚠️ Effekt og måler er uenige",
                    f"{current}: effektsensoren ga {est:.1f} kWh, måleren {met:.1f} kWh "
                    f"({share * 100:.0f} % avvik). Sjekk husets effektsensor.",
                    priority="advarsel",
                    kind="sensor",
                    group="meter_deviation",
                )
        if current != day:
            self._meter_day = [day, 0.0, 0.0]
        self._meter_day[1] += estimate
        self._meter_day[2] += measured
        self.learn.meter_day(day, estimate, measured)

    def _check_meter(self, now: datetime) -> None:
        """Varsle når målerens teller ikke har oppdatert seg på over to timer."""
        if not self.data.get(CONF_METER_ENERGY) or self.energy.meter_at is None:
            return
        stale = now - self.energy.meter_at > timedelta(hours=2, minutes=10)
        if stale == self._meter_stale or self.load is None:
            return
        self._meter_stale = stale
        if stale:
            self.load._send(
                "⚠️ Måleren oppdaterer seg ikke",
                f"Målerens kWh-teller har ikke endret seg siden "
                f"{dt_util.as_local(self.energy.meter_at):%H:%M}. Kapasitetsleddet bruker "
                "estimater til den er tilbake.",
                priority="advarsel",
                kind="sensor",
                group="meter_counter",
            )
        else:
            self.load._send(
                "✅ Måleren er tilbake",
                "Målerens kWh-teller oppdaterer seg igjen.",
                priority="info",
                kind="sensor",
                group="meter_counter",
                resolves=True,
            )

    def _add_energy(self, kwh: float) -> None:
        if 0 <= kwh < 50:
            self.energy.add(kwh)

    def _meter_kwh(self) -> float | None:
        """Målerens totale import i kWh (Wh regnes om)."""
        source = self.data.get(CONF_METER_ENERGY)
        state = self.hass.states.get(source) if source else None
        if state is None:
            return None
        value = _number(state.state)
        if value is None:
            return None
        unit = str(state.attributes.get("unit_of_measurement") or "kWh")
        if unit == "Wh":
            return value / 1000
        if unit == "MWh":
            return value * 1000
        return value

    def _consumer_kwh(self, now: datetime) -> dict[str, float]:
        """kWh per forbruker siden forrige minutt."""
        last, self._cost_last = self._cost_last, now
        if last is None:
            return {}
        hours = min((now - last).total_seconds(), 300) / 3600
        result = {}
        for key, (source, _name) in self.consumers().items():
            power = self._power_of(source)
            if power is not None and power > 0:
                result[key] = power / 1000 * hours
        return result

    def _add_cost(self, now: datetime) -> None:
        """Forbruket siden sist, med prisen nå."""
        start, energy = self._hour_seen
        hour = self.hour
        if hour.hour_start == start:
            used = hour.energy - energy
            self._add_energy(used)
        elif hour.completed is not None and hour.completed[0] == start:
            # Ny time: resten av forrige time, timeskiftet, så den nye timen
            before = hour.completed[1] - energy
            used = before + hour.energy
            self._add_energy(before)
            self.energy.boundary()
            self._add_energy(hour.energy)
        else:
            # Første start, eller nede mer enn en time: måleren retter resten
            used = hour.energy
            self.energy.boundary()
            self._add_energy(hour.energy)
        self._hour_seen = (hour.hour_start, hour.energy)
        measured = self.energy.meter(
            self._meter_kwh(),
            hour.hour_start,
            self.data.get(CONF_METER_MODE) == "live",
        )
        if measured is not None:
            self._meter_hour(*measured)
        self._check_meter(now)
        self.learn.snapshot(now, self.learned_values())
        parts = self._consumer_kwh(now)
        if 0 < used < 50:
            p = self.prices(now)
            self.cost.add(
                now,
                used,
                p.spot.total if p.spot else None,
                p.norgespris.total,
                float(self.option(OPT_NORGES_CAP)),
                parts,
                over_cap=p.over_cap.total if p.over_cap else None,
                actual=p.agreement.total if p.agreement else None,
                agreement=str(self.option(OPT_AGREEMENT)),
            )

    # ------------------------------------------------------------------ avvik

    def _update_opening(self, heater: Heater, now: datetime) -> None:
        """Dør eller vindu åpent: ovnen av etter 2 min, tilbake 1 min etter lukket."""
        if not heater.openings:
            return
        opened = [
            e
            for e in heater.openings
            if (s := self.hass.states.get(e)) is not None and s.state == STATE_ON
        ]
        is_open = bool(opened)
        name = self.load.name(heater.entity_id) if self.load else heater.entity_id
        if heater.open_tick is not None:
            heater.open_seconds_today += max(
                0.0, (now - heater.open_tick).total_seconds()
            )
        heater.open_tick = now if is_open else None
        if heater.door_mode != "off" and heater.paused:
            heater.paused = False  # lagret fra før valget ble «bare registrer»
            heater.closed_since = None
            self.heater_list.request()
        if is_open:
            heater.closed_since = None
            if heater.open_since is None:
                heater.opened_today += 1
            heater.open_since = heater.open_since or now
            seconds = (now - heater.open_since).total_seconds()
            if heater.door_mode != "off":
                # Bare registrer (og ev. varsle): ovnen styres som vanlig
                if (
                    heater.door_mode == "warn"
                    and not heater.open_warned
                    and seconds >= OPEN_WARN
                    and self.load is not None
                ):
                    heater.open_warned = True
                    self.load._send(
                        "🚪 Dør eller vindu åpent",
                        f"{', '.join(self._where(e) for e in opened)} har stått åpent i "
                        f"{seconds / 60:.0f} minutter ({name}).",
                        priority="info",
                        kind="door",
                        group=f"door_{heater.entity_id}",
                    )
                    self._save()
                return
            if not heater.paused and seconds >= OPEN_PAUSE:
                heater.paused = True
                self._set_alarm(heater, False)
                self.note_switch(
                    heater.entity_id,
                    False,
                    f"{name}: dør eller vindu åpent",
                    "heater_off",
                )
                self.heater_list.request()
            if (
                heater.paused
                and not heater.open_warned
                and seconds >= OPEN_WARN
                and self.load is not None
            ):
                heater.open_warned = True
                self.load._send(
                    "🚪 Dør eller vindu åpent",
                    f"{', '.join(self._where(e) for e in opened)} har stått åpent i "
                    f"{seconds / 60:.0f} minutter. {name} står av til det lukkes.",
                    priority="info",
                    kind="door",
                    group=f"door_{heater.entity_id}",
                )
                self._save()
            return
        if heater.open_since is not None:
            heater.last_closed = now
        heater.open_since = None
        if heater.door_mode != "off" and heater.open_warned:
            heater.open_warned = False
            if self.load is not None:
                self.load._send(
                    "✅ Lukket",
                    f"Døren ved {name} er lukket.",
                    priority="info",
                    kind="door",
                    group=f"door_{heater.entity_id}",
                    resolves=True,
                )
            self._save()
        if heater.paused:
            heater.closed_since = heater.closed_since or now
            if (now - heater.closed_since).total_seconds() >= CLOSED_RESUME:
                heater.paused = False
                heater.closed_since = None
                if heater.open_warned and self.load is not None:
                    self.load._send(
                        "✅ Lukket",
                        f"{name} styres som vanlig igjen.",
                        priority="info",
                        kind="door",
                        group=f"door_{heater.entity_id}",
                        resolves=True,
                    )
                heater.open_warned = False
                self.note_switch(
                    heater.entity_id, True, f"{name}: lukket, styres igjen", "heater_on"
                )
                self.heater_list.request()
                self._save()

    # ------------------------------------------------------------------ brann

    @property
    def smoke_sensors(self) -> list[str]:
        """Røykvarslerne som stopper alt: egne og de TTS-soner gir brannalarm for."""
        return list(
            dict.fromkeys(
                [*(self.data.get(CONF_SMOKE) or []), *tts_fire_sensors(self.hass)]
            )
        )

    @property
    def tts_fire_alarm(self) -> bool:
        """TTS-soner har brannalarmen: der kommer alarmen, her bare utkoblingen."""
        return bool(tts_fire_sensors(self.hass))

    @callback
    def _watch_smoke(self) -> None:
        """Følg røykvarslerne, også når de endres i TTS-soner."""
        sensors = self.smoke_sensors
        if sensors == self._smoke_watched:
            return
        if self._smoke_unsub is not None:
            self._smoke_unsub()
            self._smoke_unsub = None
        self._smoke_watched = sensors
        if sensors:
            self._smoke_unsub = async_track_state_change_event(
                self.hass, sensors, self._handle_state
            )

    def smoke_active(self) -> list[str]:
        """Røykvarslere som er utløst nå."""
        return [
            e
            for e in self.smoke_sensors
            if (s := self.hass.states.get(e)) is not None and s.state == STATE_ON
        ]

    def _where(self, entity_id: str) -> str:
        """«Røykvarsler (Stue)»: navnet og området fra entiteten eller enheten."""
        state = self.hass.states.get(entity_id)
        name = state.name if state else entity_id
        entry = er.async_get(self.hass).async_get(entity_id)
        area_id = entry.area_id if entry else None
        if area_id is None and entry and entry.device_id:
            device = dr.async_get(self.hass).async_get(entry.device_id)
            area_id = device.area_id if device else None
        area = ar.async_get(self.hass).async_get_area(area_id) if area_id else None
        if area is None or area.name.lower() in name.lower():
            return name
        return f"{name} ({area.name})"

    def _check_fire(self, now: datetime) -> None:
        active = self.smoke_active()
        if not active or self.fire:
            return
        self.fire = True
        self.pacer.rush = self.fire
        self.fire_since = now
        names = ", ".join(self._where(e) for e in active)
        if self.load is not None:
            self.load._event("fire", sensors=active)
            if self.tts_fire_alarm:
                # Alarmen (høyttalere, kritisk push, kvittering) kommer fra TTS-soner
                self.load._send(
                    "🔌 Strømmen koblet ut ved brannalarm",
                    f"{names}: lader, ovner og bereder er slått av. "
                    "Trykk «Gjenopprett etter brannalarm» på Effektstyring-siden når alt er trygt.",
                    priority="info",
                    group="fire",
                    speak=False,
                )
            else:
                self.load._send(
                    "🔥 Brannalarm",
                    f"{names} er utløst. Lader, ovner og bereder er slått av. "
                    "Trykk «Gjenopprett etter brannalarm» på Effektstyring-siden når alt er trygt.",
                    priority="alarm",
                    group="fire",
                    spoken=f"Brannalarm. {names}.",
                )
            self.load.request()
        self.heater_list.request()
        self._save()

    async def _check_hot(self, now: datetime) -> None:
        """Brannfare i ett rom: bare ovnen der slås av, til det er normalt igjen."""
        limit = float(self.option(OPT_FIRE_TEMP) or 0)
        for entity_id in self.vacation.entities():
            heater = self.heaters.get(entity_id)
            temp = heater.temperature if heater else self.vacation._temp(entity_id)
            info = self._hot.setdefault(entity_id, {})
            if limit > 0 and temp is not None and temp >= limit:
                info.pop("cool_since", None)
                info.setdefault("since", now.isoformat())
                since = dt_util.parse_datetime(info["since"]) or now
                if info.get("active") or (now - since).total_seconds() < 60:
                    continue
                info["active"] = True
                info["temp"] = temp
                if heater is not None:
                    heater.hot = True
                    self.heater_list.request()
                else:
                    try:
                        await self._climate(entity_id, "turn_off", urgent=True)
                    except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
                        _LOGGER.warning(
                            "Kunne ikke slå av %s ved brannfare: %s", entity_id, err
                        )
                if self.load is not None:
                    self.load._event("hot", entity_id=entity_id, temp=temp)
                    self.load._send(
                        "🔥 Brannfare",
                        f"{self._where(entity_id)} måler {temp:.0f} °C. Ovnen der er slått "
                        f"av til temperaturen er under {limit - HOT_BACK:.0f} °C igjen.",
                        priority="alarm",
                        group=f"hot_{entity_id}",
                        spoken=f"Brannfare. {self._where(entity_id)}.",
                    )
                self._save()
                continue
            info.pop("since", None)
            if not info.get("active"):
                continue
            if temp is None or temp > limit - HOT_BACK:
                info.pop("cool_since", None)
                continue
            info.setdefault("cool_since", now.isoformat())
            cool = dt_util.parse_datetime(info["cool_since"]) or now
            if (now - cool).total_seconds() < HOT_RESUME or self.fire:
                continue  # under brannalarm slås ingenting på
            self._hot.pop(entity_id, None)
            if heater is not None:
                heater.hot = False
                self.heater_list.request()
            else:
                try:
                    await self._climate(entity_id, "turn_on")
                except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
                    _LOGGER.warning(
                        "Kunne ikke slå på %s etter brannfare: %s", entity_id, err
                    )
            if self.load is not None:
                self.load._send(
                    "✅ Normal temperatur",
                    f"{self._where(entity_id)} er {temp:.0f} °C. Ovnen styres som vanlig igjen.",
                    priority="info",
                    group=f"hot_{entity_id}",
                    resolves=True,
                )
            self._save()

    def hot_rooms(self) -> list[tuple[str, float]]:
        """Rom der ovnen er slått av for brannfare: [(entitet, °C)]."""
        return [
            (e, float(i.get("temp") or 0))
            for e, i in self._hot.items()
            if i.get("active")
        ]

    async def async_fire_reset(self) -> None:
        """Tilbake til vanlig styring etter brannalarm."""
        if self.smoke_active():
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="smoke_still_active"
            )
        if not self.fire:
            return
        self.fire = False
        self.pacer.rush = self.fire
        self.fire_since = None
        if self.load is not None:
            self.load._event("fire_reset")
            self.load._send(
                "✅ Brannalarm avsluttet",
                "Effektstyringen styrer som vanlig igjen.",
                # «Løst» som info: som alarm ville den startet en ny alarm som må kvitteres
                priority="info",
                group="fire",
                resolves=True,
                speak=not self.tts_fire_alarm,
            )
            await self.load.async_restore_all()
            await self.load.async_fire_restore()
        self.heater_list.request()
        self._save()
        self.refresh()

    def _update_heater(self, heater: Heater, now: datetime) -> None:
        self._update_opening(heater, now)
        state = self.hass.states.get(heater.entity_id)
        heater.available = state is not None and state.state not in _MISSING
        if not heater.available:
            heater.temperature = heater.deviation = None
        else:
            heater.temperature = _number(state.attributes.get("current_temperature"))
            if heater.temp_sensor:
                # Ekstern sensor: rommet, ikke termostatens egen føler
                external = self._sensor_value(heater.temp_sensor)
                if external is not None:
                    heater.temperature = external
            setpoint = _number(state.attributes.get("temperature"))
            if setpoint is None:
                setpoint = _number(state.attributes.get("target_temp_low"))
            # Noen ovner skjuler settpunktet når de er av: behold siste kjente
            if setpoint is not None and not self._track_pending(
                heater, setpoint, state.state != "off"
            ):
                self._track_setpoint(heater, setpoint)
            heater.deviation = (
                round(heater.temperature - heater.setpoint, 2)
                if heater.temperature is not None and heater.setpoint is not None
                else None
            )
        if heater.power_source:
            heater.power = self._power_of(heater.power_source)
        self._track_cooling(heater, now)
        if heater.power_source:
            # Merkeeffekten læres: høyeste effekt ovnen har trukket
            # Enkeltstående topper (feilmåling, W/kW) skal ikke låse en for høy verdi
            # Høyeste målte effekt. Mye høyere må holde seg et minutt (se learn.py).
            heater.learned_power = self._learners.setdefault(
                heater.entity_id, PowerLearner()
            ).update(heater.learned_power, heater.power, now)
            if heater.learned_power and not heater.manual_power:
                self.learn.track(
                    "heaters",
                    f"heater:{heater.entity_id}",
                    self.load.name(heater.entity_id) if self.load else heater.entity_id,
                    heater.learned_power,
                    "W",
                    "høyeste effekt ovnen har trukket",
                )

        cold = float(self.option(OPT_COLD_LIMIT))
        warm = float(self.option(OPT_WARM_LIMIT))
        kind = None
        # Dør åpen eller brannalarm: avviket er ventet, ingen varsel
        if (
            heater.deviation is not None
            and not heater.held_off
            and not self.fire
            and not self.vacation.away_now(now)
        ):
            if cold > 0 and heater.deviation <= -cold:
                # En ovn som varmer, virker: kulde og vind om natten kan holde
                # rommet kaldt en stund uten at noe er galt. Da varsles det bare
                # når det er kaldt og ovnen ikke varmer i hele forsinkelsen.
                if not (self.option(OPT_COLD_IDLE) and self._heating(heater)):
                    kind = "cold"
            elif warm > 0 and heater.deviation >= warm and self._heating(heater):
                # For varmt er bare en feil når ovnen står på (termostat eller
                # rele som ikke slår av). Er den av, kommer varmen fra noe annet.
                kind = "warm"

        if kind != heater.kind:
            heater.kind = kind
            heater.since = now if kind else None
            self._set_alarm(heater, False)
        if kind and heater.since is not None:
            delay = timedelta(minutes=float(self.option(OPT_ALARM_DELAY)))
            self._set_alarm(heater, now - heater.since >= delay)

    def _pending_target(self, heater: Heater) -> float:
        """Det termostaten skal stå på med det nye settpunktet."""
        value = heater.pending if heater.pending is not None else heater.normal
        if heater.managed and heater.control == "setpoint" and heater.lowered:
            return value - heater.lower
        if heater.temp_sensor:
            return value + heater.boost  # sendes bare når ovnen står på
        return value

    def _track_pending(self, heater: Heater, target: float, on: bool) -> bool:
        """Nytt settpunkt som termostaten ikke har tatt imot ennå.

        Gir True mens det venter: da gjelder settpunktet fra siden, ikke det
        termostaten melder. Står ovnen av, sendes det når den slås på.
        """
        if heater.pending is None:
            return False
        if heater.entity_id in self.vacation.applied:
            heater.pending = None  # ferien husker det til dere kommer hjem
            heater.pending_tries = 0
            return False
        value = heater.pending
        ours = [value]
        if heater.managed:
            # Bare da stiller listen termostaten lavere eller høyere. Ellers kan
            # det være det gamle settpunktet, som bortetemperaturen etter ferien
            ours += [value - heater.lower, value + heater.boost]
        if any(abs(target - x) < 0.05 for x in ours):
            heater.pending = None  # tatt imot
            heater.pending_tries = 0
            self._save()
            return False
        if on:
            if heater.pending_tries >= PENDING_TRIES:
                _LOGGER.warning(
                    "%s tok ikke imot settpunktet %.1f °C, bruker %.1f °C",
                    heater.entity_id,
                    value,
                    target,
                )
                heater.pending = None
                heater.pending_tries = 0
                self._save()
                return False
            now = time.monotonic()
            if now - heater.pending_sent >= PENDING_RETRY:
                heater.pending_sent = now
                heater.pending_tries += 1
                self.entry.async_create_background_task(
                    self.hass, self._send_pending(heater), f"{DOMAIN} settpunkt"
                )
        heater.normal = heater.setpoint = value
        return True

    async def _send_pending(self, heater: Heater) -> None:
        try:
            async with self._lock:
                await self._set_temp(heater, self._pending_target(heater))
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Settpunkt på %s feilet: %s", heater.entity_id, err)

    def _track_setpoint(self, heater: Heater, target: float) -> None:
        """Det vanlige settpunktet, også når listen har senket eller løftet det."""
        away = self.vacation.applied.get(heater.entity_id)
        if away is not None:
            # Ferien styrer: bortetemperaturen gjelder, og den husker den vanlige
            normal = away.get("setpoint")
            heater.normal = normal if normal is not None else heater.normal or target
            heater.setpoint = self.vacation.away_setpoint(heater.entity_id, target)
            return
        if not heater.managed or heater.normal is None:
            heater.normal = heater.setpoint = target
            return
        ours = (
            heater.normal,
            heater.normal - heater.lower,
            heater.normal + heater.boost,
        )
        if all(abs(target - x) > 0.05 for x in ours):
            heater.normal = target  # endret på termostaten: nytt vanlig settpunkt
            heater.lowered = False
        heater.setpoint = heater.normal

    def apply_control(self, initial: bool = False) -> None:
        """Styring per ovn fra innstillingene; endringer tas i bruk med en gang."""
        settings = self.option(OPT_HEATER_CONTROL) or {}
        changed = []
        for entity_id, heater in self.heaters.items():
            item = settings.get(entity_id) or {}
            before = (heater.control, heater.temp_sensor)
            heater.control = (
                item.get("mode") if item.get("mode") in HEATER_CONTROLS else "switch"
            )
            heater.lower = float(item.get("lower") or 2.0)
            heater.boost = float(item.get("boost") or 2.0)
            heater.temp_sensor = item.get("sensor") or None
            heater.door_mode = (
                item.get("door") if item.get("door") in DOOR_MODES else "off"
            )
            if heater.door_mode != "off" and heater.paused:
                # Ikke lenger av for døren: styres som vanlig med en gang
                heater.paused = False
                heater.closed_since = None
                self.heater_list.request()
            if before != (heater.control, heater.temp_sensor):
                changed.append(heater)
        if changed and not initial and self.hass.is_running:
            self.entry.async_create_background_task(
                self.hass, self._control_changed(changed), f"{DOMAIN} styring"
            )
        if not initial and self.hass.is_running:
            self._schedule_night(dt_util.utcnow())

    async def _control_changed(self, heaters: list[Heater]) -> None:
        """Ny styring for en ovn: still termostaten etter den."""
        async with self._lock:
            for heater in heaters:
                state = self.hass.states.get(heater.entity_id)
                if state is None or heater.normal is None:
                    continue
                if heater.control == "setpoint":
                    # Termostaten står alltid på; av = senket
                    if state.state == "off":
                        heater.lowered = True
                        await self._climate(heater.entity_id, "turn_on")
                        await self._set_temp(heater, heater.normal - heater.lower)
                    else:
                        heater.lowered = False
                        await self._set_temp(heater, self._on_target(heater))
                else:
                    heater.lowered = False
                    on = state.state != "off"
                    await self._set_temp(
                        heater, self._on_target(heater) if on else heater.normal
                    )
        self.heater_list.request()
        self._save()

    def _on_target(self, heater: Heater, manual: bool = False) -> float:
        """Settpunktet når ovnen skal varme: løftet med ekstern sensor."""
        if heater.temp_sensor and not manual:
            return heater.normal + heater.boost
        return heater.normal

    async def _climate(
        self, entity_id: str, service: str, urgent: bool = False
    ) -> None:
        await self.pacer.wait(urgent)
        async with asyncio.timeout(30):
            await self.hass.services.async_call(
                "climate", service, {ATTR_ENTITY_ID: entity_id}, blocking=True
            )

    async def _set_temp(
        self, heater: Heater, value: float | None, urgent: bool = False
    ) -> None:
        if value is None or heater.entity_id in self.vacation.applied:
            return
        state = self.hass.states.get(heater.entity_id)
        current = _number(state.attributes.get("temperature")) if state else None
        if current is not None and abs(current - value) < 0.05:
            return
        await self.pacer.wait(urgent)
        async with asyncio.timeout(30):
            await self.hass.services.async_call(
                "climate",
                "set_temperature",
                {ATTR_ENTITY_ID: heater.entity_id, "temperature": round(value, 1)},
                blocking=True,
            )

    def expect_setpoint(self, heater: Heater, value: float) -> None:
        """Settpunktet gjelder til termostaten melder det tilbake.

        Eller til den er slått på og har fått det noen ganger uten å ta imot.
        """
        heater.normal = heater.setpoint = value
        heater.pending = value
        heater.pending_tries = 0
        heater.pending_sent = time.monotonic()

    async def async_set_normal(self, entity_id: str, value: float) -> None:
        """Nytt vanlig settpunkt fra siden (senket/løftet flyttes like mye)."""
        heater = self.heaters[entity_id]
        self.expect_setpoint(heater, value)
        state = self.hass.states.get(entity_id)
        if heater.managed:
            if heater.control == "setpoint" and heater.lowered:
                target = value - heater.lower
            elif state is not None and state.state != "off":
                target = self._on_target(heater)
            else:
                target = value
        else:
            target = value
        async with self._lock:
            if entity_id in self.vacation.applied:
                # Ferien har senket den: det nye settpunktet gjelder når dere kommer hjem
                self.vacation.applied[entity_id]["setpoint"] = value
            else:
                await self._set_temp(heater, target)
        self.refresh()
        self.heater_list.request()
        self._save()

    async def async_restore_setpoints(self) -> None:
        """Vanlige settpunkter tilbake (automatikken slått av)."""
        for heater in self.heaters.values():
            if heater.managed and heater.normal is not None:
                try:
                    await self._set_temp(heater, heater.normal)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Settpunkt på %s feilet: %s", heater.entity_id, err)
                heater.lowered = False

    def expected_cooling(self, heater: Heater) -> float | None:
        """Hvor fort rommet ventes å falle nå, ut fra det som er lært."""
        if heater.loss_n >= LOSS_MIN_N and self.outdoor_temp is not None:
            return heater.cool_at(self.outdoor_temp)
        if heater.cool_n >= LOSS_MIN_N:
            return heater.cool_rate
        return None

    def _open_reference(self, heater: Heater, start: float) -> float:
        """Temperaturen fallet måles fra.

        Termostaten i ovnen blir varmet av ovnen og viser for høyt en stund etter
        at den slår seg av. Etter en kort oppvarming er temperaturen før ovnen
        startet nærmere det rommet faktisk har, så den brukes når den er lavere.
        """
        start_heat = heater.heat_from
        if start_heat is None or heater.off_since is None:
            return start
        if (heater.off_since - start_heat[0]).total_seconds() > OPEN_PREHEAT_MAX:
            return start  # lang oppvarming: rommet ble faktisk varmere
        return min(start, start_heat[1])

    def _check_open(self, heater: Heater, now: datetime, temp: float) -> None:
        """Rom uten dørsensor som faller mye raskere enn ventet: varsle én gang."""
        episode = heater.cool_episode
        if episode is None or heater.openings or heater.open_suspect is not None:
            return
        seconds = (now - episode[0]).total_seconds()
        drop = self._open_reference(heater, episode[1]) - temp
        expected = self.expected_cooling(heater)
        if seconds < OPEN_AFTER or drop < OPEN_MIN_DROP or not expected:
            return
        rate = drop / (seconds / 3600)
        if rate < max(OPEN_FACTOR * expected, expected + OPEN_EXTRA):
            return
        heater.open_suspect = now
        if self.load is None:
            return
        if (
            heater.suspect_warned is not None
            and (now - heater.suspect_warned).total_seconds() < OPEN_REPEAT
        ):
            return  # varslet om samme rom nylig: ikke mas
        heater.suspect_warned = now
        name = self.load.name(heater.entity_id)
        outdoor = self.outdoor_temp

        def num(value: float) -> str:
            return f"{value:.1f}".replace(".", ",")

        out = f" ved {num(outdoor)} °C ute" if outdoor is not None else ""
        self.load._send(
            f"🚪 {name}: dør eller vindu åpent?",
            f"{name} har falt {num(drop)}° på {round(seconds / 60)} min "
            f"({num(rate)}°/t). Vanlig er {num(expected)}°/t{out}.",
            priority="info",
            kind="door",
            group=f"open_suspect:{heater.entity_id}",
        )

    def _track_cooling(self, heater: Heater, now: datetime) -> None:
        """Hvor raskt rommet kjøles når ovnen er av (grader per time)."""
        temp = heater.temperature
        disturbed = (
            heater.held_off
            or heater.door_related(now)
            or self.fire
            or self.vacation.away_now(now)
        )
        if temp is None or not heater.available or disturbed:
            heater.off_since = heater.cool_episode = heater.cool_outdoor = None
            return
        if self._heating(heater):
            if heater.off_since is not None or heater.heat_from is None:
                heater.heat_from = (now, temp)  # oppvarmingen starter
            self._finish_cooling(heater, now, temp)
            heater.off_since = None
            heater.open_suspect = None
            return
        heater.off_since = heater.off_since or now
        if heater.cool_episode is None:
            if (now - heater.off_since).total_seconds() >= COOL_SETTLE:
                heater.cool_episode = (now, temp)
                heater.cool_outdoor = self.outdoor_temp
            return
        self._check_open(heater, now, temp)
        if (now - heater.cool_episode[0]).total_seconds() >= COOL_MAX:
            self._finish_cooling(heater, now, temp)
            heater.cool_episode = (now, temp)
            heater.cool_outdoor = self.outdoor_temp

    def _finish_cooling(self, heater: Heater, now: datetime, temp: float) -> None:
        episode, heater.cool_episode = heater.cool_episode, None
        outdoor_start, heater.cool_outdoor = heater.cool_outdoor, None
        if episode is None:
            return
        hours = (now - episode[0]).total_seconds() / 3600
        drop = episode[1] - temp
        if hours < COOL_MIN / 3600 or drop < 0.1:
            return  # for kort, eller rommet ble varmere (peis, sol)
        if heater.open_suspect is not None:
            return  # trolig åpen dør eller vindu: ikke en vanlig nedkjøling
        rate = drop / hours
        heater.cool_last = round(rate, 2)
        heater.cool_rate = round(
            rate if heater.cool_rate is None else 0.7 * heater.cool_rate + 0.3 * rate, 3
        )
        heater.cool_n += 1
        self._learn_loss(heater, rate, episode[1], temp, outdoor_start)
        self.learn.track(
            "heaters",
            f"cool:{heater.entity_id}",
            f"{self.load.name(heater.entity_id) if self.load else heater.entity_id}: nedkjøling",
            heater.cool_rate,
            "°/t",
            f"falt {drop:.1f}° på {hours:.1f} t med ovnen av",
        )

    @property
    def outdoor_source(self) -> str | None:
        """Utetemperaturen som er valgt, ellers ventilasjonens uteluftsensor."""
        return self.data.get(CONF_OUTDOOR_TEMP) or self.data.get(CONF_VENT_OUTDOOR)

    @property
    def outdoor_temp(self) -> float | None:
        """Utetemperatur nå (°C), eller None uten sensor."""
        source = self.outdoor_source
        state = self.hass.states.get(source) if source else None
        if state is None or state.state in _MISSING:
            return None
        value = _number(state.state)
        return value if value is not None and -60 < value < 60 else None

    def _learn_loss(
        self,
        heater: Heater,
        rate: float,
        start: float,
        end: float,
        outdoor_start: float | None,
    ) -> None:
        """Varmetap per grad forskjell inne–ute, fra én nedkjøling."""
        outdoor_end = self.outdoor_temp
        if outdoor_start is None or outdoor_end is None:
            return
        diff = (start + end) / 2 - (outdoor_start + outdoor_end) / 2
        if diff < LOSS_MIN_DIFF:
            return  # for liten forskjell: målingen sier lite om tapet
        k = rate / diff
        before = heater.loss_k
        heater.loss_k = round(k if before is None else 0.7 * before + 0.3 * k, 4)
        heater.loss_n += 1
        self.learn.track(
            "heaters",
            f"loss:{heater.entity_id}",
            f"{self.load.name(heater.entity_id) if self.load else heater.entity_id}: varmetap",
            heater.loss_k,
            "°/t per °C",
            f"falt {rate:.1f}°/t med {diff:.0f} °C forskjell inne–ute",
        )

    def _heating(self, heater: Heater) -> bool:
        """Ovnen står på og trekker strøm (uten effektsensor: står på)."""
        state = self.hass.states.get(heater.entity_id)
        if state is None or state.state in ("off", *_MISSING):
            return False
        if heater.power_source and heater.power is not None:
            return heater.power >= 100
        action = state.attributes.get("hvac_action")
        return action != "idle" if action else True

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

    def average(self, field: str) -> float | None:
        """Snitt av temperatur eller avvik for alle ovner."""
        values = [
            v for h in self.heaters.values() if (v := getattr(h, field)) is not None
        ]
        return round(sum(values) / len(values), 2) if values else None

    # ------------------------------------------------------------------ styring

    @property
    def status(self) -> str:
        """Overordnet status."""
        on = [self.groups[g] for g in self.present_groups]
        if on and all(on):
            return "running"
        return "partial" if any(on) else "disabled"

    async def async_command(
        self,
        entity_ids: list[str],
        service: str,
        hard: bool = False,
        manual: bool = False,
    ) -> list[str]:
        """Send kommando til ovnene. Gir de som feilet.

        Senk-styring: av = settpunktet senkes (hard = helt av, f.eks. brann).
        Ekstern sensor: på = settpunktet løftes så termostaten varmer.
        """

        async def send(entity_id: str) -> str | None:
            state = self.hass.states.get(entity_id)
            if state is None or state.state == STATE_UNAVAILABLE:
                return entity_id
            heater = self.heaters.get(entity_id)
            try:
                if heater is not None and heater.managed and heater.normal is not None:
                    on = service == SERVICE_TURN_ON
                    if on:
                        if state.state == "off":
                            await self._climate(entity_id, "turn_on")
                        await self._set_temp(heater, self._on_target(heater, manual))
                        heater.lowered = False
                    elif heater.control == "setpoint" and not hard:
                        if state.state == "off":
                            await self._climate(entity_id, "turn_on")
                        await self._set_temp(heater, heater.normal - heater.lower)
                        heater.lowered = True
                    else:
                        await self._climate(entity_id, "turn_off", hard)
                        if not (hard and self.fire):
                            try:
                                await self._set_temp(heater, heater.normal, hard)
                            except Exception as err:  # noqa: BLE001
                                if not hard:
                                    raise
                                _LOGGER.debug(
                                    "Settpunkt på %s etter av feilet: %s",
                                    entity_id,
                                    err,
                                )
                        heater.lowered = False
                    return None
                await self.pacer.wait(hard)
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
        failed = [r for r in results if r]
        self.command_failures = failed
        return failed

    async def async_all_on(self) -> None:
        """Slå på alle ovner (f.eks. etter at automatikken er slått av)."""
        if self.fire:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="fire_active"
            )
        blocked = self.load.blocked_entities if self.load is not None else set()
        async with self._lock:
            await self.async_command(
                [
                    e
                    for e, h in self.heaters.items()
                    if e not in blocked and h.mode != "off" and not h.paused
                ],
                SERVICE_TURN_ON,
                manual=True,
            )
        self.refresh()

    async def async_set_mode(self, entity_id: str, mode: str) -> None:
        """Auto, alltid på eller alltid av for én ovn."""
        heater = self.heaters[entity_id]
        if mode not in HEATER_MODES or heater.mode == mode:
            return
        heater.mode = mode
        name = self.load.name(entity_id) if self.load is not None else entity_id
        text = {"auto": "styres av listen", "on": "alltid på", "off": "alltid av"}[mode]
        if self.load is not None:
            self.load.timeline.add(
                "heater_mode", f"{name}: {text}", entity_id=entity_id
            )
        blocked = self.load.blocked_entities if self.load is not None else set()
        if mode == "off" or (mode == "on" and entity_id not in blocked):
            service = SERVICE_TURN_ON if mode == "on" else SERVICE_TURN_OFF
            async with self._lock:
                await self.async_command([entity_id], service)
        self.refresh()
        self.heater_list.request()
        await self._store.async_save(self._as_dict())

    @property
    def enabled(self) -> bool:
        """Automatikken står på for minst én gruppe."""
        return any(self.groups[g] for g in self.present_groups)

    @property
    def present_groups(self) -> list[str]:
        """Gruppene som finnes i dette oppsettet."""
        load = self.load
        have = {
            "heaters": bool(self.heaters),
            "floors": bool(self.floors),
            "water": load is not None and load.water.configured,
            "charger": load is not None and bool(load.charger),
            "shed": load is not None and load.active,
        }
        return [g for g in GROUPS if have[g]]

    def auto(self, group: str) -> bool:
        """Styrer integrasjonen denne gruppen."""
        return self.groups.get(group, True)

    async def async_set_enabled(self, enabled: bool) -> None:
        """Alle grupper av eller på."""
        for group in GROUPS:
            await self.async_set_group(group, enabled)

    async def async_set_group(self, group: str, enabled: bool) -> None:
        """Automatikk for én gruppe av eller på. Av: enhetene styrer seg selv igjen."""
        if group not in GROUPS:
            raise ValueError(group)
        if self.groups[group] == enabled:
            return
        self.groups[group] = enabled
        if self.load is not None:
            self.load.timeline.add(
                "auto",
                f"Automatikk {GROUP_NAMES[group].lower()}: {'på' if enabled else 'av'}",
            )
        if group == "heaters":
            if enabled:
                self.heater_list.request()
            else:
                # Termostatene styrer selv igjen: vanlige settpunkter tilbake
                async with self._lock:
                    await self.async_restore_setpoints()
        elif group == "floors":
            self._schedule_floors(dt_util.utcnow())
        elif self.load is not None:
            await self.load.async_group_changed(group, enabled)
        self.refresh()
        await self._store.async_save(self._as_dict())

    @callback
    def async_options_updated(self) -> None:
        """Ta i bruk nye innstillinger uten omstart."""
        self.apply_rated()
        self.apply_control()
        self.cooking.options_updated()
        self.refresh()
        self.heater_list.request()
