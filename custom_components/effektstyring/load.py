"""Laststyring: sikringsvern, effektmål og billader.

Bilen er regulatoren: den får effekten som er til overs under grensen.
Klarer ikke bilen å ta ned nok (den står i 0 A eller lader ikke), kobles
laster med etiketten «lav» ut, deretter «medium». Utkoblingen gjelder alle
laster med etiketten, uansett hvilken rotasjonsgruppe som er aktiv.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, timedelta
import logging
import math
import time
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfPower,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_state_report_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import (
    BaseUnitConverter,
    ElectricCurrentConverter,
    ElectricPotentialConverter,
    PowerConverter,
)

from .battery import BatteryLearner
from .car_plan import Slot, choose_slots, merge, plan_level
from .charge_stats import ChargeStats
from .comfort import ComfortController
from .const import (
    CONF_CHARGER,
    CONF_CHARGER_CAP,
    CONF_CHARGER_POWER,
    CONF_CHARGER_STATUS,
    CONF_CURRENT,
    CONF_FUSE,
    CONF_LABEL_LOW,
    CONF_LABEL_MEDIUM,
    CONF_PRICE,
    CONF_SOC,
    CONF_VOLTAGE,
    CONF_WORKDAY,
    DEFAULT_FUSE,
    DEFAULTS,
    DOMAIN,
    EVENT_LOAD,
    NOMINAL_VOLTAGE,
    OPT_ADJUST_TARGET,
    OPT_AUTO_MAX_TIER,
    OPT_AUTO_TRY_LOWER,
    OPT_BASE_AVG,
    OPT_BATTERY_AUTO,
    OPT_BATTERY_KWH,
    OPT_BUFFER_AUTO,
    OPT_CAR_MAX,
    OPT_CAR_MIN,
    OPT_CAR_STEP,
    OPT_CHARGE_MODE,
    OPT_CHARGE_STABLE,
    OPT_CHEAP_END,
    OPT_CHEAP_START,
    OPT_DEPARTURE,
    OPT_GRID_VAT,
    OPT_HOUR_BUFFER,
    OPT_HOUR_LIMIT,
    OPT_HOUR_MODE,
    OPT_MARGIN,
    OPT_MAX_CURRENT,
    OPT_MAX_POWER,
    OPT_MAX_TIER,
    OPT_MIN_SOC,
    OPT_PLAN_TOLERANCE,
    OPT_RESTORE_DELAY,
    OPT_SHED_DELAY,
    OPT_STABLE_AUTO,
    OPT_STEP_AUTO,
    OPT_TARGET_SOC,
    OPT_TIER_PRICES,
    OPT_TIERS,
    OPT_VAT,
    OPT_WATER_ORDER,
    TIER_WARN_FROM,
    TRY_LOWER_KWH,
)
from .controller import _number
from .cooking_stats import summary_line as cooking_line
from .cost import CostTracker
from .health import SensorHealth
from .heaterlist import WARM_ABOVE
from .notify import Notifier
from .plan_log import PlanLog
from .rates import local_day, rate
from .stats import STRUGGLE_DEVIATION, STRUGGLE_SHARE, WeekStats, summary_text
from .tariff import (
    TariffStatus,
    evaluate,
    parse_numbers,
    peaks_with_hours_from_statistics,
    tier_of,
)
from .timeline import Timeline
from .tuning import AutoTuner
from .water import WaterHeater
from .water_plan import profile

if TYPE_CHECKING:
    from .controller import RotationController

_LOGGER = logging.getLogger(__name__)

SAVE_EVERY = 300  # s mellom vanlige lagringer (skåner SD-kort)


_MISSING = (STATE_UNAVAILABLE, STATE_UNKNOWN)
SHED_DOMAINS = {"climate", "switch", "input_boolean", "water_heater", "fan", "light"}
MAX_LEVEL = 3  # lav, medium og bereder i valgt rekkefølge
STAGGER = 60  # s mellom store innkoblinger (myk innkobling)
DROP_CAP = 0.6  # frigjort effekt per trinn regnes aldri høyere enn dette
FUSE_HOLD = 20  # s over sikringen uten at bilen tar ned: ovner ut
CAR_GRACE = 120  # s over grensen totalt uten at bilen tar ned: ovner ut
FAULT_RESTORE = 1800  # s uten måling før utkoblede ovner slås på igjen
ENFORCE_EVERY = 60  # s før en ny avslag-kommando til samme last
HOUR_MIN_LEFT = 60  # s: unngår deling på nesten null helt på slutten av timen
END_HOLD = 300  # s før timen er slutt: bilen økes eller startes ikke
PLAN_MARGIN = 1.1  # 10 % ekstra i planen
PLAN_EFFICIENCY = 0.9  # tap i lader og batteri
PLAN_HYSTERESIS = 2  # A før planen endres
PLAN_DOWN_HOLD = 1800  # s mellom hver nedtrapping i planen
PLAN_RESERVE = timedelta(minutes=30)  # planen vil være ferdig så lenge før avreise
CAR_CHARGING_W = 1000  # over dette lader bilen
SUMMARY_WEEKDAY = 6  # søndag
SUMMARY_HOUR = 19
SOC_RESTART = 2  # % under målet før ladingen starter igjen
EMERGENCY_FACTOR = 1.1  # 55 A på en 50 A sikring: alt kuttes straks
FUSE_EMERGENCY_HOLD = 300  # s sammenhengende over sikringen: nødstopp
FUSE_SPOKEN = "Sikring truet. Billading stoppet."
SHED_SPOKEN = "Høyt strømforbruk. Noe varme er slått av."
FUSE_GAP = 10  # s under sikringen før en periode over den regnes som slutt
FUSE_WARN_AFTER = 10  # s over sikringen før advarselen: korte topper varsles ikke
FUSE_WARN_EVERY = 600  # s mellom advarslene om at strømmen er over sikringen
FUSE_LOG_SIZE = 50  # perioder over sikringen som huskes
TICK = 10  # sekunder mellom kontroller uten nye målinger
SENSOR_TIMEOUT = 30  # sekunder uten måling før billading stoppes
STALE_AFTER = 120  # måling uten oppdatering regnes som borte
SHED_SETTLE = 15  # sekunder mellom utkoblingstrinn
SHED_EXTRA = 300  # W kuttet utover det som må til (gradvis utkobling)
RESTORE_STEP = 120  # s mellom innkoblinger etter den første
RAISE_HOLD = 60  # sekunder mellom hver økning av ladestrømmen
LOWER_HOLD = 15  # sekunder mellom små senkinger under sikringen (over: straks)
LOWER_NOW = 4  # A: større senkinger og stopp sendes alltid med en gang
RAISE_MARGIN = (
    1  # A under det som er ledig ved økning, så små svingninger ikke gir nye kall
)
COMMAND_SOFT_LIMIT = 30  # kommandoer per time: over dette økes ikke ladestrømmen
RATE_LIMIT_PAUSE = 300  # sekunder pause etter «429 Too Many Requests»
SETTLE_MIN = 20  # s etter en endring før målingene regnes som oppdatert
SETTLE_MAX = 90  # s: deretter brukes målingene uansett
START_SETTLE_MAX = 180  # s: lengste vindu der en ny start regnes med før den måles
RAMP_DEFAULT = 60.0  # s fra start til bilen trekker det den fikk (før den har lært)
RAMP_FOLLOW = 0.8  # andel av det forventede før bilen regnes som i gang
RATIO_MIN_N = 5  # målinger før den lærte andelen brukes
RATIO_MIN, RATIO_MAX = 0.3, 1.1  # andel av grensen bilen trekker
# Bilens egen grense (satt i bilen): trekker fast minst CAP_GAP A under det den
# har fått, i CAP_HOLD s. Over CAP_SOC % kan det være at bilen trapper ned selv.
CAP_GAP = 2.0
CAP_SHARE = 0.75
CAP_HOLD = 900
CAP_SOC = 90
LIMITED_HOLD = 60  # s med nok plass før status går fra «begrenset» (unngår flimring)
START_MARGIN_W = 500  # W ledig utover minste ladestrøm før bilen starter
START_PAUSE = 300  # s etter et stopp for lite plass før bilen starter igjen
YIELD_ON = 60  # s bilen må være begrenset før ovnene gir fra seg plass
YIELD_OFF = 300  # s etter at bilen har fått nok før ovnene får plassen tilbake
SETTLE_TOLERANCE = 1.0  # A: laderen viser det den ble satt til
RETRY_AFTER = 30  # sekunder før ny kommando etter feil mot laderen
RETRY_FORCED = 5  # ved nødstopp og målefeil
CHARGER_TIMEOUT = 15
EASEE_SERVICE = "set_circuit_dynamic_limit"
UNKNOWN_STATES = (None, "unknown", "unavailable", "")
CHARGING_STATES = ("charging",)

REASONS = [
    "no_charger",
    "off",
    "disconnected",
    "waiting",
    "cap_missing",
    "no_capacity",
    "limited",
    "charging",
    "planned",
    "full",
    "sensor_fault",
    "emergency",
    "fire",
    "cooking",
    "manual",
]


def _is_unknown(state: str | None) -> bool:
    """Ukjent laderstatus. Easee melder «unknown 0» et øyeblikk ved oppstart."""
    return state in UNKNOWN_STATES or str(state).startswith("unknown")


def _straight_price(slots: list[Slot], need_kwh: float) -> float | None:
    """Snittpris om bilen ladet for fullt fra nå til den var ferdig."""
    if need_kwh <= 0 or not slots:
        return None
    energy = cost = 0.0
    for start, end, price, kw in slots:
        add = min((end - start).total_seconds() / 3600 * kw, need_kwh - energy)
        energy += add
        cost += add * price
        if energy >= need_kwh:
            break
    return round(cost / energy, 3) if energy > 0 else None


def _last_day(month: str) -> date:
    """Siste dag i måneden («2026-12»)."""
    first = date.fromisoformat(f"{month}-01")
    return (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def _duration(seconds: float) -> str:
    """`95` -> `1 min 35 s`, `40` -> `40 s`."""
    minutes, rest = divmod(max(int(seconds), 0), 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def _times(values: Any) -> list[datetime]:
    """ISO-tider fra lagring; ugyldige hoppes over."""
    out = []
    for value in values or []:
        parsed = dt_util.parse_datetime(str(value))
        if parsed is not None:
            out.append(dt_util.as_utc(parsed))
    return out


class LoadController:
    """Holder lasten under grensene."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, rotation: RotationController
    ) -> None:
        """Les oppsett."""
        self.hass = hass
        self.entry = entry
        self.rotation = rotation
        data = entry.data
        self.current_source: str | None = data.get(CONF_CURRENT)
        self.voltage_source: str | None = data.get(CONF_VOLTAGE)
        self.fuse = float(data.get(CONF_FUSE) or DEFAULT_FUSE)
        self.labels: list[str | None] = [
            data.get(CONF_LABEL_LOW),
            data.get(CONF_LABEL_MEDIUM),
        ]
        self.charger: str | None = data.get(CONF_CHARGER)
        self.charger_status: str | None = data.get(CONF_CHARGER_STATUS)
        self.charger_power_source: str | None = data.get(CONF_CHARGER_POWER)
        self.soc_source: str | None = data.get(CONF_SOC)
        self.workday_source: str | None = data.get(CONF_WORKDAY)
        self.cap_source: str | None = data.get(CONF_CHARGER_CAP)
        self.price_source: str | None = data.get(CONF_PRICE)

        self.level = 0
        self.snapshot: dict[int, list[str]] = {}  # laster som var på ved utkobling
        # Laster som holdes ute per trinn (gradvis: bare de som måtte ut)
        self.shed: dict[int, list[str]] = {}
        self.shed_w: dict[str, float] = {}  # anslått effekt per utkoblet last
        self._last_restore: datetime | None = None
        self.drop: dict[int, float] = {}  # målt effekt frigjort per trinn (W)
        # Gulvvarme og varmepumpe slått av ved brannalarm: på igjen ved gjenoppretting
        self.fire_off: list[str] = []
        self.charger_amps: int | None = None  # siste kommando, None = ukjent
        self.charger_wanted = 0
        self.charger_failed = False
        self.reason = "no_charger" if not self.charger else "off"
        self.fault = False
        self.amps: float | None = None
        self.house: float | None = None
        # Høyeste i dag: {"day", "house", "house_t", "amps", "amps_t"}
        self.day_max: dict[str, Any] = {}
        self.base: float | None = None
        self.allowed: float | None = None
        self.voltage = NOMINAL_VOLTAGE
        self.daily_peaks: dict[str, float] = {}
        self.peak_hours: dict[str, int] = {}  # døgn: timen toppen var (lokal)
        # Timene i dag og i går: {dag: {"HH": [kWh, målt av måleren]}}
        self.hour_log: dict[str, dict[str, list]] = {}
        self.peak_measured: dict[str, bool] = {}  # døgnets topp er fra måleren

        self._missing_since: datetime | None = None
        self._over_since: datetime | None = None
        self._under_since: datetime | None = None
        self._room_since: datetime | None = None
        self._total_over_since: datetime | None = None
        # Over sikringen nå: start, høyeste strøm og om det ble nødstopp
        self.fuse_over: dict[str, Any] | None = None
        self._fuse_under_since: datetime | None = None
        self._fuse_warned_at: datetime | None = None
        self.fuse_log: deque[dict[str, Any]] = deque(maxlen=FUSE_LOG_SIZE)
        self._enforced: dict[str, datetime] = {}
        # Stopp mens et annet kall henger: sendes ved siden av. Nummer på kallene
        # gjør at et eldre kall som blir ferdig sist ikke tas for god fisk.
        self._charger_tasks: set[asyncio.Task] = set()
        self._last_sent: int | None = None  # grensen i det siste kallet som ble sendt
        self._cmd_seq = 0
        self._done_seq = 0
        self._last_health: datetime | None = None
        self._order_first = entry.options.get(OPT_WATER_ORDER, "last") == "first"
        self._last_switch_on: datetime | None = None
        self._water_on_at: datetime | None = None
        self.water = WaterHeater(self)
        self.stats = WeekStats()
        self.notifier = Notifier(self)
        self.timeline = Timeline()
        self.last_month: dict[str, Any] | None = None
        self.hour_source: str | None = None
        self.hour_limit_used: float | None = None
        self.session_kwh = 0.0  # energi til bilen siden den ble koblet til
        self.battery = BatteryLearner()
        self.plan: dict[str, Any] = {}
        self._plan_amps: int | None = None
        self._plan_changed: datetime | None = None  # sist planens strøm ble endret
        # Batterinivå i hele prosent: (nivå, ladet kWh da det kom), for å
        # regne på delen av prosenten mellom hver melding fra bilen
        self._soc_seen: tuple[float, float] | None = None
        self._plan_slot: Slot | None = None  # kvarteret planen lader i nå
        self._plan_now_price: float | None = None  # snitt om den ladet med en gang
        self.plan_log = PlanLog()
        self._tier: int | None = None
        self._tier_month: str | None = None
        self._warned_hour: str | None = None
        self._last_energy: datetime | None = None
        self.comfort = ComfortController(self)
        self.health = SensorHealth(self)
        self.car_w = 0.0
        self._last_shed: datetime | None = None
        self._saved_at: float | None = None
        self._last_raise: datetime | None = None
        self._last_lower: datetime | None = None
        self._commands: deque[datetime] = deque(maxlen=500)
        self.charger_paused_until: datetime | None = None
        self.raises_held = False
        self.charge_stats = ChargeStats()
        self.adjust_cause: str | None = None
        self.settling = False
        self.base_avg_w: float | None = None
        self.hour_estimate: float | None = None
        self.instant_allowed: float | None = None
        self.hour_rate: float | None = None
        self._last_cmd_at: datetime | None = None
        self.tuner = AutoTuner()
        self._hour_charge_s = 0.0
        self._hour_disturbed = False
        self._hour_limit_seen: float | None = None
        self._cmd_from_w = 0.0  # bilens effekt da kommandoen ble sendt
        self._cmd_delta_w = 0.0  # endringen i W
        # Lært av hver start: tid til bilen trekker, og hvor mye av grensen
        self.car_ramp_s = RAMP_DEFAULT
        self.car_ramp_n = 0
        self.car_ratio = 1.0
        self.car_ratio_n = 0
        self._ramp_open = False
        self._ratio_at: datetime | None = None
        # Bilen tar mindre enn den får (grense satt i bilen): A, None = ingen
        self.car_cap: int | None = None
        self._cap_since: datetime | None = None
        self._cap_warned = False
        self._stop_capacity_at: datetime | None = None
        self._limited_at: datetime | None = None  # sist bilen fikk mindre enn den ville
        self._status_seen: str | None = None  # siste kjente laderstatus
        self.applied_source: str | None = None  # Easees dynamiske kursgrense
        self.heat_yield = False  # ovnene gir plass til bilen nå
        self.charger_possible: int | None = None  # A huset gir plass til nå
        self._yield_since: datetime | None = None
        self._yield_clear_since: datetime | None = None
        self._base_samples: deque[tuple[datetime, float]] = deque()
        self._last_fail: datetime | None = None
        self._drop_check: tuple[int, float, float] | None = None
        self._last_completed: str | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._pending = False
        self._stopping = False
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.load"
        )

    # ------------------------------------------------------------------ oppsett

    @property
    def active(self) -> bool:
        """Laststyring krever en strøm- eller effektmåling."""
        return bool(self.current_source or self.rotation.house_source)

    def option(self, key: str) -> Any:
        """Innstilling med standardverdi."""
        return self.entry.options.get(key, DEFAULTS[key])

    async def async_start(self) -> None:
        """Gjenopprett og start."""
        if stored := await self._store.async_load():
            self.level = min(int(stored.get("level", 0)), MAX_LEVEL)
            self._order_first = stored.get("order_first", self._order_first)
            self.snapshot = {int(k): v for k, v in stored.get("snapshot", {}).items()}
            self.shed = {int(k): list(v) for k, v in (stored.get("shed") or {}).items()}
            self.shed_w = {
                k: float(v)
                for k, v in (stored.get("shed_w") or {}).items()
                if isinstance(v, int | float)
            }
            self.drop = {int(k): v for k, v in stored.get("drop", {}).items()}
            self.fire_off = [str(e) for e in stored.get("fire_off") or []]
            self.daily_peaks = stored.get("daily_peaks", {})
            self.peak_hours = {
                d: int(h)
                for d, h in (stored.get("peak_hours") or {}).items()
                if isinstance(h, int | float)
            }
            self.hour_log = stored.get("hour_log") or {}
            self.peak_measured = stored.get("peak_measured") or {}
            self._last_completed = stored.get("last_completed")
            self.water.restore(stored.get("water", {}))
            self.stats.restore(stored.get("stats", {}))
            self.session_kwh = stored.get("session_kwh", 0.0)
            self.battery.restore(stored.get("battery"))
            self.plan_log.restore(stored.get("plan_log"))
            self._tier = stored.get("tier")
            self._tier_month = stored.get("tier_month")
            self.comfort.restore(stored.get("comfort", {}))
            self.notifier.restore(stored.get("notifications", []))
            self.health.restore(stored.get("health"))
            self.timeline.restore(stored.get("timeline", []))
            self.charge_stats.restore(stored.get("charge_stats"))
            car = stored.get("car_learn") or {}
            try:
                self.car_ramp_s = min(
                    max(float(car.get("ramp_s", RAMP_DEFAULT)), 5.0), START_SETTLE_MAX
                )
                self.car_ramp_n = int(car.get("ramp_n", 0))
                self.car_ratio = min(
                    max(float(car.get("ratio", 1.0)), RATIO_MIN), RATIO_MAX
                )
                self.car_ratio_n = int(car.get("ratio_n", 0))
            except (TypeError, ValueError):
                pass
            self.tuner.restore(stored.get("tuning"))
            self.last_month = stored.get("last_month")
            self.day_max = stored.get("day_max") or {}
            self.fuse_log.extend(
                item for item in stored.get("fuse_log") or [] if isinstance(item, dict)
            )
            # Kall til Easee siste time og pause etter «429» overlever omstart
            hour_ago = dt_util.utcnow() - timedelta(hours=1)
            self._commands.extend(
                t for t in _times(stored.get("commands")) if t >= hour_ago
            )
            paused = _times([stored.get("charger_paused_until")])
            if paused and paused[0] > dt_util.utcnow():
                self.charger_paused_until = paused[0]
        self.comfort.start()
        if not self.active:
            return
        self.applied_source = self._find_applied()
        watched = [
            source
            for source in (
                self.current_source,
                self.voltage_source,
                self.rotation.house_source,
                self.charger_status,
                self.charger_power_source,
                self.soc_source,
                self.workday_source,
                self.cap_source,
            )
            if source
        ]
        self._unsubs.append(
            async_track_state_change_event(self.hass, watched, self._handle_state)
        )
        # Måleren rapporterer ofte samme verdi; hver avlesning skal vurderes
        meters = [s for s in (self.current_source, self.rotation.house_source) if s]
        self._unsubs.append(
            async_track_state_report_event(self.hass, meters, self._handle_state)
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._handle_tick, timedelta(seconds=TICK)
            )
        )
        self._unsubs.append(
            async_track_time_change(
                self.hass, self._handle_summary, hour=SUMMARY_HOUR, minute=0, second=0
            )
        )
        self.request()
        self.entry.async_create_background_task(
            self.hass, self._async_import_history(), f"{DOMAIN} historikk"
        )

    async def _async_import_history(self) -> None:
        """Fyll månedens døgntopper fra Home Assistant-statistikken.

        Uten dette kjenner integrasjonen bare timene siden den ble satt opp,
        og trinnet blir for lavt resten av måneden.
        """
        source = self.rotation.house_source
        if not source or "recorder" not in self.hass.config.components:
            return
        try:
            from homeassistant.components.recorder import get_instance  # noqa: PLC0415
            from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
                statistics_during_period,
            )

            local = dt_util.now()
            start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            recorder = get_instance(self.hass)
            await recorder.async_db_ready
            stats = await recorder.async_add_executor_job(
                statistics_during_period,
                self.hass,
                dt_util.as_utc(start),
                None,
                {source},
                "hour",
                {"power": "W"},
                {"mean"},
            )
        except Exception as err:  # noqa: BLE001 - historikk er bare et tillegg
            _LOGGER.debug("Fant ingen historikk for %s: %s", source, err)
            return
        self.merge_history(stats.get(source, []), dt_util.now())

    def merge_history(self, rows: list[dict], now: datetime) -> int:
        """Slå sammen statistikk med egne målinger. Gir antall døgn lagt til."""
        month = dt_util.as_local(now).strftime("%Y-%m")
        found = peaks_with_hours_from_statistics(rows, month)
        before = {d for d in self.daily_peaks if d.startswith(month)}
        for day, (value, hour) in found.items():
            prev = self.daily_peaks.get(day, 0.0)
            if value > prev:
                self.daily_peaks[day] = round(value, 3)
                self.peak_hours[day] = hour
            elif value == prev and day not in self.peak_hours:
                self.peak_hours[day] = hour
        added = len(set(found) - before)
        if found:
            _LOGGER.debug("Hentet %s døgn fra historikken (%s nye)", len(found), added)
            self._save()
            self._notify()
            self.request()
        return added

    async def async_stop(self) -> None:
        """Stopp og lagre. Lasten blir stående som den er."""
        self._stopping = True
        self.comfort.stop()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for task in (self._task, *self._charger_tasks):
            if task is not None and not task.done():
                await task
        await self._store.async_save(self._as_dict())

    def _find_applied(self) -> str | None:
        """Easees egen sensor for grensen laderen faktisk har fått."""
        if not self.charger:
            return None
        reg = er.async_get(self.hass)
        for ent in er.async_entries_for_device(reg, self.charger):
            if ent.domain == "sensor" and (
                str(ent.unique_id).endswith("dynamic_circuit_limit")
                or ent.entity_id.endswith("_dynamic_circuit_limit")
            ):
                return ent.entity_id
        return None

    def _as_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "snapshot": {str(k): v for k, v in self.snapshot.items()},
            "shed": {str(k): v for k, v in self.shed.items()},
            "shed_w": self.shed_w,
            "drop": {str(k): v for k, v in self.drop.items()},
            "fire_off": self.fire_off,
            "daily_peaks": self.daily_peaks,
            "peak_hours": self.peak_hours,
            "hour_log": self.hour_log,
            "peak_measured": self.peak_measured,
            "last_completed": self._last_completed,
            "water": self.water.as_dict(),
            "stats": self.stats.as_dict(),
            "session_kwh": self.session_kwh,
            "battery": self.battery.as_dict(),
            "plan_log": self.plan_log.as_dict(),
            "tier": self._tier,
            "order_first": self._order_first,
            "tier_month": self._tier_month,
            "comfort": self.comfort.as_dict(),
            "notifications": self.notifier.as_store(),
            "health": self.health.as_store(),
            "timeline": self.timeline.as_list(),
            "charge_stats": self.charge_stats.as_store(),
            "tuning": self.tuner.as_store(),
            "last_month": self.last_month,
            "day_max": self.day_max,
            "fuse_log": list(self.fuse_log),
            "commands": [
                t.isoformat()
                for t in self._commands
                if t >= dt_util.utcnow() - timedelta(hours=1)
            ],
            "charger_paused_until": self.charger_paused_until.isoformat()
            if self.charger_paused_until
            else None,
            "car_learn": {
                "ramp_s": round(self.car_ramp_s, 1),
                "ramp_n": self.car_ramp_n,
                "ratio": round(self.car_ratio, 3),
                "ratio_n": self.car_ratio_n,
            },
        }

    def _save(self, urgent: bool = False) -> None:
        """Lagre: høyst hvert 5. minutt, med en gang når det er viktig."""
        now = time.monotonic()
        if urgent or self._saved_at is None or now - self._saved_at >= SAVE_EVERY:
            self._saved_at = now
            self._store.async_delay_save(self._as_dict, 10)

    async def async_save_now(self) -> None:
        """Lagre med en gang (omstart)."""
        self._saved_at = time.monotonic()
        await self._store.async_save(self._as_dict())

    def _track_fuse(self, now: datetime, amps: float) -> float | None:
        """Hvor lenge strømmen har vært over sikringen (s), None når den er under.

        Et kort dykk under (inntil FUSE_GAP) avslutter ikke perioden. En
        avsluttet periode telles i ukestatistikken og i loggen.
        """
        if amps > self.fuse:
            self._fuse_under_since = None
            if self.fuse_over is None:
                self.fuse_over = {
                    "start": now.isoformat(),
                    "peak_a": round(amps, 1),
                    "peak_t": now.isoformat(),
                    "emergency": False,
                }
                return 0.0
            if amps > self.fuse_over["peak_a"]:
                self.fuse_over["peak_a"] = round(amps, 1)
                self.fuse_over["peak_t"] = now.isoformat()
        elif self.fuse_over is not None:
            self._fuse_under_since = self._fuse_under_since or now
            if (now - self._fuse_under_since).total_seconds() < FUSE_GAP:
                return None
            self._end_fuse(self._fuse_under_since)
            return None
        else:
            return None
        start = dt_util.parse_datetime(self.fuse_over["start"])
        return max((now - start).total_seconds(), 0.0) if start else 0.0

    def _end_fuse(self, end: datetime) -> None:
        """Perioden over sikringen er slutt: inn i statistikken og loggen."""
        over = self.fuse_over
        self.fuse_over = None
        self._fuse_under_since = None
        if over is None:
            return
        start = dt_util.parse_datetime(over["start"]) or end
        seconds = max(round((end - start).total_seconds()), 1)
        item = {**over, "seconds": seconds}
        self.fuse_log.append(item)
        self.stats.add("fuse_over")
        self.stats.add("fuse_over_s", seconds)
        self.stats.current["fuse_over_max_a"] = max(
            self.stats.current.get("fuse_over_max_a", 0.0), over["peak_a"]
        )
        self.stats.current["fuse_over_longest_s"] = max(
            self.stats.current.get("fuse_over_longest_s", 0), seconds
        )
        self._event(
            "fuse_over",
            peak_a=over["peak_a"],
            seconds=seconds,
            emergency=over["emergency"],
        )
        if over["emergency"]:
            # Kvitterer nødstopp-alarmen, så den ikke gjentas når faren er over
            self._send(
                "✅ Under sikringen igjen",
                f"Høyest {over['peak_a']:.1f} A i {_duration(seconds)}. "
                "Lastene kobles inn igjen etter hvert.",
                priority="info",
                kind="fuse",
                resolves=True,
                speak=False,
            )
        elif over.get("warned"):
            # Uten advarsel (kort topp) er det ikke noe å løse
            self._send(
                "✅ Under sikringen igjen",
                f"Høyest {over['peak_a']:.1f} A i {_duration(seconds)}.",
                priority="info",
                kind="fuse",
                group="fuse_over",
                resolves=True,
                speak=False,
            )

    def _warn_fuse(self, now: datetime, amps: float) -> None:
        """Advarsel uten høyttaler: over sikringen, men ikke nødstopp (ennå)."""
        if (
            self._fuse_warned_at is not None
            and (now - self._fuse_warned_at).total_seconds() < FUSE_WARN_EVERY
        ):
            return
        self._fuse_warned_at = now
        if self.fuse_over is not None:
            self.fuse_over["warned"] = True
        minutes = FUSE_EMERGENCY_HOLD // 60
        self._send(
            "⚠️ Over sikringen",
            f"{amps:.1f} A på {self.fuse:.0f} A sikring. Laster kobles ut etter "
            f"prioritet. Nødstopp over {self.fuse * EMERGENCY_FACTOR:.0f} A eller "
            f"etter {minutes} min over sikringen.",
            priority="advarsel",
            kind="fuse",
            group="fuse_over",
            speak=False,
        )

    def _track_day_max(self, now: datetime, amps: float, house: float) -> None:
        """Husk høyeste strøm og effekt siden midnatt."""
        day = dt_util.as_local(now).date().isoformat()
        if self.day_max.get("day") != day:
            self.day_max = {"day": day}
        stamp = now.isoformat()
        for key, value in (("amps", amps), ("house", house)):
            if value is None:
                continue
            if value > (self.day_max.get(key) or float("-inf")):
                self.day_max[key] = round(value, 2)
                self.day_max[f"{key}_t"] = stamp

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Registrer entitet."""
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
        if event.data.get("entity_id") == self.charger_status:
            self._charger_status_changed(event)
        self.request()

    @property
    def car_status(self) -> str | None:
        """Laderstatus, None når den er ukjent."""
        state = self._state(self.charger_status)
        return None if _is_unknown(state) else state

    @property
    def car_connected(self) -> bool | None:
        """Bilen koblet til? None = ukjent (status mangler)."""
        status = self.car_status
        if status is None:
            return None
        return status != "disconnected"

    def _charger_status_changed(self, event: Event) -> None:
        """Tidslinjen viser når bilen faktisk lader, ikke når grensen endres."""
        old, new = event.data.get("old_state"), event.data.get("new_state")
        after = new.state if new else None
        if after is None or _is_unknown(after):
            return
        # Mot siste kjente status: når Easee eller Home Assistant starter på nytt,
        # er statusen ukjent et øyeblikk, og da har ikke bilen blitt koblet fra
        before = self._status_seen
        if before is None and old is not None and not _is_unknown(old.state):
            before = old.state
        self._status_seen = after
        if before is None or before == after:
            return
        if after in CHARGING_STATES:
            amps = f": {self.charger_amps} A" if self.charger_amps else ""
            self.timeline.add(
                "charge_start", f"Lading startet{amps}", reason=self.reason
            )
        elif before in CHARGING_STATES:
            self.timeline.add("charge_stop", "Lading stoppet", reason=self.reason)
        elif after == "disconnected":
            self.timeline.add("charge_stop", "Bilen koblet fra")
        elif before == "disconnected":
            self.timeline.add("charge_start", "Bilen koblet til")

    @callback
    def _handle_tick(self, _now: datetime) -> None:
        self.request()

    @callback
    def _handle_summary(self, now: datetime) -> None:
        if dt_util.as_local(now).weekday() == SUMMARY_WEEKDAY:
            self.send_summary()

    def send_summary(self) -> None:
        """Send ukesoppsummering for uka så langt."""
        names = {
            e: self.hass.states.get(e).name
            for e in self.rotation.heaters
            if self.hass.states.get(e)
        }
        status = self.tariff_status()
        # Dagens av/på telles med selv om døgnet ikke er over
        data = {
            **self.stats.current,
            "heater_on": dict(self.stats.current.get("heater_on", {})),
            "heater_max_day": dict(self.stats.current.get("heater_max_day", {})),
        }
        for heater in self.rotation.heaters.values():
            e = heater.entity_id
            data["heater_on"][e] = data["heater_on"].get(e, 0) + heater.on_today
            data["heater_max_day"][e] = max(
                data["heater_max_day"].get(e, 0), heater.on_today
            )
            data["extra_on"] = data.get("extra_on", 0) + heater.extra_today
        text = summary_text(data, status.label if status else None, names)
        cooking = self.rotation.cooking.stats.week(dt_util.utcnow())
        if line := cooking_line(cooking):
            text += f"\n{line}"
        self._event("summary", **self.stats.current)
        self._send("📊 Ukesoppsummering", text, priority="info", kind="week")

    @callback
    def request(self) -> None:
        """Be om ny vurdering. Samles hvis en allerede pågår."""
        if self._stopping or not self.active:
            return
        if self._task is not None and not self._task.done():
            self._pending = True
            return
        self._task = self.entry.async_create_task(
            self.hass, self._run(), f"{DOMAIN} laststyring"
        )

    async def _run(self) -> None:
        while True:
            self._pending = False
            try:
                async with self._lock:
                    await self._step()
            except Exception:
                _LOGGER.exception("Laststyringen feilet")
            if not self._pending or self._stopping:
                return

    # ------------------------------------------------------------------ måling

    def _read(
        self,
        entity_id: str,
        now: datetime,
        converter: type[BaseUnitConverter] | None = None,
        unit: str | None = None,
        stale_ok: bool = False,
    ) -> float | None:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in _MISSING:
            return None
        if not stale_ok and (now - state.last_reported).total_seconds() > STALE_AFTER:
            return None
        value = _number(state.state)
        if value is None or converter is None:
            return value
        source_unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, unit)
        if source_unit not in converter.VALID_UNITS:
            return None
        return converter.convert(value, source_unit, unit)

    def _measure(self, now: datetime) -> tuple[float, float, float] | None:
        """Strøm (A), effekt (W) og spenning (V)."""
        voltage = NOMINAL_VOLTAGE
        if self.voltage_source:
            value = self._read(
                self.voltage_source,
                now,
                ElectricPotentialConverter,
                UnitOfElectricPotential.VOLT,
            )
            if value is not None and 180 <= value <= 260:
                voltage = value
        amps = (
            self._read(
                self.current_source,
                now,
                ElectricCurrentConverter,
                UnitOfElectricCurrent.AMPERE,
            )
            if self.current_source
            else None
        )
        house = (
            self._read(
                self.rotation.house_source, now, PowerConverter, UnitOfPower.WATT
            )
            if self.rotation.house_source
            else None
        )
        if amps is None and house is None:
            return None
        if house is None:
            house = amps * voltage
        # Den høyeste av de to målingene gjelder mot sikringen
        amps = house / voltage if amps is None else max(amps, house / voltage)
        return amps, house, voltage

    def _charger_power(self, now: datetime) -> float:
        if not self.charger_power_source:
            return 0.0
        value = self._read(
            self.charger_power_source,
            now,
            PowerConverter,
            UnitOfPower.WATT,
            stale_ok=True,
        )
        # Ukjent: regn som 0, da blir bilen strupet i stedet for ovnene
        if value is None:
            return 0.0
        state = self.hass.states.get(self.charger_power_source)
        if (now - state.last_reported).total_seconds() > STALE_AFTER:
            # Easee melder bare når effekten endres. Står bilen jevnt, er den
            # gamle verdien fortsatt riktig: å regne den som 0 gjorde at hele
            # ladingen så ut som husets forbruk, og bilen ble strupet eller
            # stoppet hvert andre minutt. Aldri mer enn laderen har lov til.
            cap = (
                (self.charger_amps or 0) * (self.voltage or NOMINAL_VOLTAGE) * RATIO_MAX
            )
            value = min(value, cap)
        return max(value, 0.0)

    def _allowed(self, now: datetime, voltage: float) -> float:
        """Laveste av strømgrense, effektgrense og det timen tåler."""
        limits = [float(self.option(OPT_MAX_CURRENT)) * voltage]
        if (max_power := float(self.option(OPT_MAX_POWER))) > 0:
            limits.append(max_power)
        self.instant_allowed = min(limits)
        mode = self.option(OPT_HOUR_MODE)
        hour_limit = float(self.option(OPT_HOUR_LIMIT)) if mode != "off" else 0.0
        self.hour_source = "fixed" if hour_limit > 0 else None
        if mode == "tier" and (status := self.tariff_status()) and status.ready:
            hour_limit = status.hour_allows
            self.hour_source = "tier"
        self.hour_limit_used = hour_limit if self.hour_source else None
        if self.hour_limit_used:
            self._hour_limit_seen = self.hour_limit_used
        hour = self.rotation.hour
        if hour_limit > 0 and hour.hour_start is not None:
            this_hour = now.replace(minute=0, second=0, microsecond=0)
            used = hour.energy if hour.hour_start == this_hour else 0.0
            left = (this_hour + timedelta(hours=1) - now).total_seconds()
            buffer = self.hour_buffer_kwh
            remaining = max(hour_limit - buffer - used, 0.0)
            # Det timen tåler i snitt resten av timen (kWh, ikke øyeblikket)
            self.hour_rate = remaining * 3_600_000 / max(left, HOUR_MIN_LEFT)
            limits.append(self.hour_rate)
        else:
            self.hour_rate = None
        return min(limits)

    # ------------------------------------------------------------------ styring

    async def _step(self) -> None:
        now = dt_util.utcnow()
        self._record_peaks()
        self._check_health(now)
        if self.rotation.fire:
            await self._fire_stop(now)
            self._notify()
            self._save()
            return
        measured = self._measure(now)
        if measured is None:
            self._missing_since = self._missing_since or now
            if (now - self._missing_since).total_seconds() >= SENSOR_TIMEOUT:
                if not self.fault:
                    self.fault = True
                    self._hour_disturbed = True
                    self._event("sensor_fault")
                    self._send(
                        "⚠️ Effektstyring uten måling",
                        "Strømmåleren svarer ikke. Billadingen er stoppet.",
                        priority="alarm",
                        kind="meter",
                    )
                if self.rotation.auto("charger"):
                    self.reason = "sensor_fault" if self.charger else self.reason
                    await self._set_charger(0, force=True)
                # Uten måling: berederen av, så varmen kan komme tilbake trygt
                # Ikke akutt: vent til termostaten har brutt (skåner releet).
                # Borte lenge: på igjen, så vannet ikke blir kaldt.
                long_gone = (now - self._missing_since).total_seconds() >= FAULT_RESTORE
                if self.water.configured and self.rotation.auto("water"):
                    if long_gone:
                        self.water.reason = "needed"
                        if not self.water.is_on and not self.water.held(now):
                            await self.water._set(True, now)
                    elif self.water.is_on and await self.water._soft_off(now):
                        self.water.reason = "shed"
                if self.comfort.configured:
                    await self.comfort.async_step(now, 0.0)
                # Uten måling i lang tid: bilen står, så varmen får komme tilbake
                if (
                    self.level > 0
                    and (now - self._missing_since).total_seconds() >= FAULT_RESTORE
                ):
                    while self.level > 0:
                        await self._restore(self.level)
                    self._send(
                        "⚠️ Ovner koblet inn uten måling",
                        "Måleren har vært borte i 30 minutter. Billading er fortsatt stoppet.",
                        priority="advarsel",
                        kind="meter",
                    )
            self._notify()
            self._save()
            return
        self._missing_since = None
        if self.fault:
            self.fault = False
            self._event("sensor_ok")
            self._send(
                "✅ Måling tilbake",
                "Effektstyringen styrer igjen.",
                priority="info",
                kind="meter",
                resolves=True,
            )

        amps, house, voltage = measured
        car_w = self._charger_power(now)
        base = self._stable_base(now, house, car_w, voltage)
        allowed = self._allowed(now, voltage)
        self.amps, self.house, self.voltage = amps, house, voltage
        self.base, self.allowed = base, allowed
        self._track_day_max(now, amps, house)
        self.car_w = car_w
        self.rotation.cooking.sample(now, base)
        self.rotation.cooking.check_stove(now)
        self._count(now, car_w)

        # Nød: godt over sikringen (strøm eller effekt delt på spenning), eller
        # over sikringen så lenge at utkoblingen etter prioritet ikke greier det.
        # Korte topper rett over sikringen (et ovnselement som slår inn) løser
        # ikke ut sikringen: de tas av den vanlige utkoblingen.
        over_for = self._track_fuse(now, amps)
        held = over_for is not None and over_for >= FUSE_EMERGENCY_HOLD
        if amps > self.fuse * EMERGENCY_FACTOR or held:
            # Første gang i perioden: alarm også når alt allerede er koblet ut
            alarm = self.fuse_over is not None and not self.fuse_over["emergency"]
            if self.fuse_over is not None:
                self.fuse_over["emergency"] = True
            await self._emergency(now, amps, base, held=held, alarm=alarm)
            self._notify()
            self._save()
            return
        # Over sikringen: bilen ned straks og ingen ventetid før neste trinn
        over_fuse = amps > self.fuse
        if over_for is not None and over_for >= FUSE_WARN_AFTER:
            self._warn_fuse(now, amps)

        self._update_order()
        level_before = self.level
        self._check_drop(now, base)
        # Sikring/maks strøm: øyeblikket. Timen: husets snitt, så korte topper
        # ikke kobler ut ovner så lenge timen holder seg innenfor i kWh.
        instant = self.instant_allowed or allowed
        hour_base = self.base_avg_w if self.base_avg_w is not None else base
        over_hour = self.hour_rate is not None and hour_base > self.hour_rate
        over_load = base > instant or over_hour
        # Bilen følger ikke kommandoen (skyfeil, treg måling): da teller totalen
        total_over = house > instant or (
            self.hour_rate is not None and hour_base + car_w > self.hour_rate + voltage
        )
        if total_over:
            self._total_over_since = self._total_over_since or now
        else:
            self._total_over_since = None
        total_wait = (
            0.0
            if self._total_over_since is None
            else (now - self._total_over_since).total_seconds()
        )
        car_ignored = (over_fuse and total_wait >= FUSE_HOLD) or total_wait >= CAR_GRACE
        if not self.rotation.auto("shed"):
            # Laststyringen er slått av: ingen trinn kobles ut (nødstopp gjelder)
            over_load = car_ignored = False
        if over_load or car_ignored:
            self._under_since = None
            self._over_since = self._over_since or now
            waited = (now - self._over_since).total_seconds()
            settled = (
                self._last_shed is None
                or (now - self._last_shed).total_seconds() >= SHED_SETTLE
            )
            if (
                (self.level < self.max_level or self._partly_on())
                and (
                    car_ignored
                    or over_fuse
                    or waited >= float(self.option(OPT_SHED_DELAY))
                )
                and settled
            ):
                if base > instant:
                    why = f"Over maks strøm/effekt {instant:.0f} W"
                elif over_hour:
                    why = (
                        f"Timen: snitt uten bil {hour_base:.0f} W, timen tåler "
                        f"{self.hour_rate:.0f} W resten av timen"
                    )
                else:
                    why = "Bilen fulgte ikke kommandoen"
                top = self.rotation.top_text(("charger",))
                need = max(
                    base - instant,
                    hour_base - self.hour_rate if self.hour_rate is not None else 0.0,
                    house - instant if car_ignored else 0.0,
                    0.0,
                )
                if car_ignored and self.hour_rate is not None:
                    need = max(need, hour_base + car_w - self.hour_rate)
                out = await self._shed_next(now, base, need + SHED_EXTRA)
                self._send(
                    f"🔥 Trinn {self.level}: laster koblet ut",
                    f"Forbruk {house:.0f} W, uten bil {base:.0f} W. {why}. "
                    + (f"Størst akkurat nå: {top}. " if top else "")
                    + f"Utkoblet nå: {self.names(out) if out else 'ingen'}. "
                    + f"Ute totalt: {self.names(sorted(self.blocked_entities))}.",
                    priority="info",
                    kind="shed",
                    # Kort og uten tall, og bare ved første trinn: telefonen har resten
                    speak=self.level <= 1,
                    spoken=SHED_SPOKEN,
                )
        else:
            self._over_since = None

        margin = float(self.option(OPT_MARGIN))

        def room_for(extra: float) -> bool:
            return base + extra <= instant and (
                self.hour_rate is None or hour_base + extra <= self.hour_rate
            )

        if self.level > 0 and room_for(margin):
            delay = float(self.option(OPT_RESTORE_DELAY)) * 60
            # Etter den første innkoblingen: kortere ventetid for de neste
            if (
                self._last_restore is not None
                and (now - self._last_restore).total_seconds() < delay + RESTORE_STEP
            ):
                delay = min(delay, RESTORE_STEP)
            self._room_since = self._room_since or now
            entity_id = self._restore_next()
            if room_for(self._restore_need(entity_id) + margin):
                self._under_since = self._under_since or now
            else:
                self._under_since = None
            fits = (
                self._under_since is not None
                and (now - self._under_since).total_seconds() >= delay
            )
            # Feilmålt frigjort effekt skal ikke holde laster ute for alltid
            overdue = (now - self._room_since).total_seconds() >= 3 * delay
            if fits or overdue:
                if overdue and not fits:
                    self.drop.pop(self.level, None)
                level = self.level
                if entity_id is None:
                    await self._restore(level)
                else:
                    await self._restore_one(entity_id)
                self._last_restore = now
                self._under_since = self._room_since = None
                if self.level < level:
                    self._send(
                        "✅ Normal last",
                        f"Trinn {level} koblet inn igjen.",
                        priority="info",
                        kind="shed",
                        resolves=self.level == 0,
                    )
        else:
            self._under_since = self._room_since = None

        restored_now = self.level < level_before
        await self._enforce(now)
        if self.water.configured and not self.rotation.auto("water"):
            # Termostaten i berederen styrer selv: bare tell driftstiden
            self.water.sample(now)
            self.water.reason = "manual"
        elif self.water.configured and not restored_now:
            wanted, _ = self._rules()
            await self.water.async_step(now, base, allowed, wanted * voltage)
        self._check_tariff(now)

        self._sync_applied(now)
        # Holder av plass til lastene som venter på å bli koblet inn igjen
        reserve = sum(self.drop.get(lvl, margin) for lvl in range(1, self.level + 1))
        target = self._car_target(base, allowed, voltage, reserve, now)
        # Over sikringen går bilen ned straks; økninger venter som vanlig
        decrease = target < (self.charger_amps or 0)
        if self.rotation.auto("charger"):
            await self._set_charger(target, force=over_fuse and decrease)
        elif self.charger:
            self.reason = "manual"  # laderen lader som den selv vil
        if self.comfort.configured:
            await self.comfort.async_step(now, car_w)
        self.rotation.cooking.track(now)
        if self.rotation.cooking.active:
            self.rotation.heater_list.request()  # følg komfyren, ikke hvert minutt
        self._notify()
        self._save()

    async def _fire_stop(self, now: datetime) -> None:
        """Brannalarm: bilen stopper, alle trinn, gulvvarme, varmepumpe og bereder ut."""
        self._hour_disturbed = True
        self._over_since = self._under_since = self._room_since = None
        if self.charger:
            self.reason = "fire"
        await self._shed_partial()
        while self.level < self.max_level:
            await self._shed_next(now, self.base or 0.0)
        await self._enforce(now)
        extra_off = sorted(
            {
                e
                for e in (*self.rotation.floors, self.comfort.entity)
                if e and self._is_on(e)
            }
        )
        if extra_off:
            # Huskes før kallet, også over en omstart, så de kan slås på igjen
            self.fire_off = sorted({*self.fire_off, *extra_off})
            self._save(urgent=True)
            await self._switch(SERVICE_TURN_OFF, extra_off)
        if self.water.configured and self.water.is_on:
            await self.water.async_set(False, now)
            self.water.reason = "shed"
        await self._set_charger(0, force=True)

    async def async_fire_restore(self) -> None:
        """Etter brannalarmen: gulvvarmen og varmepumpen den slo av, på igjen."""
        hot = {e for e, _temp in self.rotation.hot_rooms()}
        entities = [
            e
            for e in self.fire_off
            if e not in hot and e not in self.blocked_entities and not self._is_on(e)
        ]
        self.fire_off = []
        self._save(urgent=True)
        if entities:
            await self._switch(SERVICE_TURN_ON, entities)
            self.note_switch_on()
        async with self._lock:
            await self.comfort.async_fire_restore()

    async def _emergency(
        self,
        now: datetime,
        amps: float,
        base: float,
        held: bool = False,
        alarm: bool = False,
    ) -> None:
        """Over sikringen: bilen stopper og alle trinn kobles ut med en gang.

        held: over sikringen i FUSE_EMERGENCY_HOLD. alarm: første gang i
        perioden, så alarmen går selv om alt alt er koblet ut.
        """
        self._hour_disturbed = True
        self._over_since = self._under_since = self._room_since = None
        if self.charger:
            self.reason = "emergency"
        first = self.level < self.max_level or self._partly_on()
        # Ovnene først: et hengende skykall til laderen skal ikke forsinke dem
        await self._shed_partial()
        while self.level < self.max_level:
            await self._shed_next(now, base)
        await self._enforce(now)
        await self._set_charger(0, force=True)
        if first or alarm:
            self.stats.add("emergencies")
            self._event("emergency", amps=amps, held=held)
            top = self.rotation.top_text()
            why = (
                f"{amps:.1f} A, over sikringen i {FUSE_EMERGENCY_HOLD // 60} min."
                if held
                else f"{amps:.1f} A."
            )
            self._send(
                "🚨 Sikring truet",
                f"{why} Billading stoppet og alle prioriterte laster koblet ut."
                + (f" Størst akkurat nå: {top}." if top else ""),
                priority="alarm",
                kind="fuse",
                # Fast og kort: rask å lage på mange høyttalere, og kan mellomlagres
                spoken=FUSE_SPOKEN,
            )

    def _restore_need(self, entity_id: str | None) -> float:
        """Plassen lasten trenger: anslaget, eller målt frigjort for trinnet."""
        level = self.level
        measured = self.drop.get(level)
        if entity_id is None:
            return 0.0
        own = self.shed_w.get(entity_id)
        if own is None:
            own = self._estimate(entity_id)
        if measured is None:
            return own
        others = sum(
            self.shed_w.get(e, 0.0)
            for e in self.level_shed(level)
            if e != entity_id and e in self.snapshot.get(level, [])
        )
        return max(own, measured - others)

    def _check_drop(self, now: datetime, base: float) -> None:
        """Mål hvor mye et trinn faktisk frigjorde."""
        if self._drop_check is None or self._last_shed is None:
            return
        if (now - self._last_shed).total_seconds() < SHED_SETTLE:
            return
        level, before, earlier = self._drop_check
        self._drop_check = None
        if level <= self.level and self.allowed is not None:
            released = max(before - base, 0.0) + earlier
            out = [e for e in self.level_shed(level) if e in self.shed_w]
            if out and all(self._has_power_sensor(e) for e in out):
                # Målte laster kan ikke ha frigjort mer enn de trakk: resten er
                # noe annet i huset som slo seg av samtidig
                released = min(released, sum(self.shed_w[e] for e in out))
            self.drop[level] = round(min(released, self.allowed * DROP_CAP))
            self.rotation.learn.track(
                "shed",
                f"drop_{level}",
                f"Utkobling trinn {level}: frigjort",
                self.drop[level],
                "W",
                "målt etter at trinnet ble koblet ut",
                threshold=0.1,
            )

    # ------------------------------------------------------------------ laster

    # ------------------------------------------------------------------ myk innkobling

    def note_switch_on(self, now: datetime | None = None, water: bool = False) -> None:
        """Noe stort ble slått på nå."""
        now = now or dt_util.utcnow()
        self._last_switch_on = now
        if water:
            self._water_on_at = now

    def recent_switch_on(self, now: datetime | None = None) -> bool:
        """Er noe slått på de siste STAGGER sekundene?"""
        now = now or dt_util.utcnow()
        last = self._last_switch_on
        return last is not None and 0 <= (now - last).total_seconds() < STAGGER

    def stagger_wait(self, now: datetime | None = None) -> float:
        """Sekunder rotasjonen bør vente fordi berederen nettopp ble slått på."""
        now = now or dt_util.utcnow()
        if self._water_on_at is None:
            return 0.0
        passed = (now - self._water_on_at).total_seconds()
        return max(0.0, STAGGER - passed) if passed >= 0 else 0.0

    @property
    def max_level(self) -> int:
        """Antall trinn: lav, medium og bereder (hvis valgt)."""
        return MAX_LEVEL if self.water.configured else 2

    @property
    def order(self) -> list[str]:
        """Rekkefølgen trinnene kobles ut i."""
        if not self.water.configured:
            return ["low", "medium"]
        if self._order_first:
            return ["water", "low", "medium"]
        return ["low", "medium", "water"]

    @property
    def water_level(self) -> int | None:
        """Trinnet berederen ligger på."""
        order = self.order
        return order.index("water") + 1 if "water" in order else None

    def _update_order(self) -> None:
        # Ny rekkefølge tas i bruk først når ingenting er koblet ut
        if self.level == 0:
            self._order_first = self.option(OPT_WATER_ORDER) == "first"

    def label_entities(self, level: int) -> list[str]:
        """Styrbare entiteter for trinnet."""
        if not 0 < level <= len(self.order):
            return []
        item = self.order[level - 1]
        if item == "water":
            return [self.water.entity_id] if self.water.configured else []
        label = self.labels[0 if item == "low" else 1]
        if not label:
            return []
        entities = er.async_get(self.hass)
        found = [e.entity_id for e in er.async_entries_for_label(entities, label)]
        for device in dr.async_entries_for_label(dr.async_get(self.hass), label):
            found += [
                e.entity_id
                for e in er.async_entries_for_device(entities, device.id)
                # Som når Home Assistant styrer en enhet: ikke innstillinger
                if e.entity_category is None and e.hidden_by is None
            ]
        return sorted({e for e in found if e.split(".", 1)[0] in SHED_DOMAINS})

    @property
    def blocked_entities(self) -> set[str]:
        """Laster som holdes ute nå."""
        blocked: set[str] = set()
        for level in range(1, self.level + 1):
            blocked.update(self.level_shed(level))
        return blocked

    def level_shed(self, level: int) -> list[str]:
        """Lastene som holdes ute på trinnet (hele etiketten hvis ukjent)."""
        if level in self.shed:
            return self.shed[level]
        return self.label_entities(level)

    def _has_power_sensor(self, entity_id: str) -> bool:
        """Har lasten egen effektsensor?"""
        if self.water.configured and entity_id == self.water.entity_id:
            return self.water.power_source is not None
        heater = self.rotation.heaters.get(entity_id)
        return heater is not None and heater.power_source is not None

    def _estimate(self, entity_id: str) -> float:
        """Anslått effekt for en last (W)."""
        if self.water.configured and entity_id == self.water.entity_id:
            return float(self.water.rated)
        heater = self.rotation.heaters.get(entity_id)
        if heater is not None:
            if heater.power:
                return max(float(heater.power), 0.0) or self.rotation.heater_list.rated(
                    heater
                )
            return self.rotation.heater_list.rated(heater)
        return 1000.0

    def _warmth(self, entity_id: str) -> tuple[bool, float]:
        """Sorteringsnøkkel: soverom der noen sover sist, så varmest først."""
        heater = self.rotation.heaters.get(entity_id)
        if heater is None:
            return (False, -99.0)  # ikke en ovn: før ovnene
        priority = self.rotation.heater_list.priority(heater)
        deviation = heater.deviation if heater.deviation is not None else 99.0
        return (priority, -deviation)

    def _sleeping(self, entity_id: str) -> bool:
        """Ovn i et soverom der noen sover nå."""
        return self._warmth(entity_id)[0]

    def shed_queue(self) -> list[str]:
        """Rekkefølgen lastene som står på nå kobles ut i.

        Trinn for trinn, varmest først. Soverom der noen sover kommer sist,
        etter alle andre laster, uansett trinn.
        """
        queue: list[str] = []
        blocked = self.blocked_entities
        for level in range(1, len(self.order) + 1):
            on = [
                e
                for e in self.label_entities(level)
                if e not in blocked and e not in queue and self._is_on(e)
            ]
            queue += sorted(on, key=self._warmth)
        return [
            *(e for e in queue if not self._sleeping(e)),
            *(e for e in queue if self._sleeping(e)),
        ]

    def _restore_next(self) -> str | None:
        """Neste last inn igjen: soverom der noen sover først, så kaldest."""
        was_on = self.snapshot.get(self.level, [])
        out = [e for e in self.level_shed(self.level) if e in was_on]
        if not out:
            return None  # ingenting å slå på: hele trinnet slippes fri
        return min(out, key=lambda e: (not self._warmth(e)[0], -self._warmth(e)[1]))

    def _is_on(self, entity_id: str) -> bool:
        state = self.hass.states.get(entity_id)
        return state is not None and state.state not in (STATE_OFF, *_MISSING)

    async def _switch(self, service: str, entity_ids: list[str]) -> None:
        async def send(entity_id: str) -> None:
            # Utkobling skjer med en gang, inn igjen går én og én
            await self.rotation.pacer.wait(urgent=service == SERVICE_TURN_OFF)
            try:
                async with asyncio.timeout(30):
                    await self.hass.services.async_call(
                        entity_id.split(".", 1)[0],
                        service,
                        {ATTR_ENTITY_ID: entity_id},
                        blocking=True,
                    )
            except Exception as err:  # noqa: BLE001 - tredjeparts integrasjoner
                _LOGGER.warning("%s på %s feilet: %s", service, entity_id, err)

        await asyncio.gather(*(send(e) for e in entity_ids))

    async def _enforce(self, now: datetime) -> None:
        """Laster med utkoblet etikett som likevel er på, slås av igjen.

        Gjelder ovner rotasjonen slo på samtidig, egne tidsplaner og manuell bruk.
        """
        if self.level == 0:
            self._enforced.clear()
            return
        found: list[str] = []
        for level in range(1, self.level + 1):
            for entity_id in self.level_shed(level):
                if not self._is_on(entity_id):
                    continue
                sent = self._enforced.get(entity_id)
                if sent is not None and (now - sent).total_seconds() < ENFORCE_EVERY:
                    continue
                self._enforced[entity_id] = now
                found.append(entity_id)
                snapshot = self.snapshot.setdefault(level, [])
                if entity_id not in snapshot and entity_id not in self.rotation.heaters:
                    snapshot.append(entity_id)
        if found:
            await self._switch(SERVICE_TURN_OFF, found)
            self._event("enforce", entities=found)

    async def _shed_next(
        self, now: datetime, base: float, need: float | None = None
    ) -> list[str]:
        """Koble ut. Med need: én og én last til det dekker need (W).

        Uten need (nød, brann): hele neste trinn.
        """
        if need is not None:
            blocked = self.blocked_entities

            def on_at(level: int, sleeping: bool) -> list[str]:
                return sorted(
                    (
                        e
                        for e in self.label_entities(level)
                        if e not in blocked
                        and self._is_on(e)
                        and self._sleeping(e) == sleeping
                    ),
                    key=self._warmth,
                )

            # Soverom der noen sover, sist: først de andre i trinnene som er
            # ute, så de andre i neste trinn, og først da soverommene.
            pick: list[tuple[int, str]] = []
            for sleeping in (False, True):
                covered = 0.0
                for level in range(1, self.level + 1):
                    for entity_id in on_at(level, sleeping):
                        if covered >= need:
                            break
                        pick.append((level, entity_id))
                        covered += self._estimate(entity_id)
                if pick:
                    break
                if (
                    not sleeping
                    and self.level < self.max_level
                    and any(
                        on_at(lvl, False)
                        for lvl in range(self.level + 1, self.max_level + 1)
                    )
                ):
                    break  # neste trinn har andre laster: ta dem før soverommene
            if pick:
                for level, entity_id in pick:
                    self.shed.setdefault(level, []).append(entity_id)
                    self.snapshot.setdefault(level, []).append(entity_id)
                    self.shed_w[entity_id] = round(self._estimate(entity_id))
                on = [e for _, e in pick]
                self._last_shed = now
                self._drop_check = (self.level, base, self.drop.get(self.level, 0.0))
                await self._switch(SERVICE_TURN_OFF, on)
                self.stats.add("sheds")
                self._event("shed", level=self.level, entities=on)
                return on
        if need is None:
            await self._shed_partial()
        if self.level >= self.max_level:
            return []  # alt er allerede ute
        level = self.level + 1
        entities = self.label_entities(level)
        on_all = [e for e in entities if self._is_on(e)]
        if need is not None and on_all:
            on_all.sort(key=self._warmth)
            awake = [e for e in on_all if not self._sleeping(e)]
            later = any(
                not self._sleeping(e) and self._is_on(e)
                for lvl in range(level + 1, self.max_level + 1)
                for e in self.label_entities(lvl)
            )
            # Soverommene tas først når ingenting annet er igjen
            if not awake and later:
                # Bare soverom på dette trinnet: hopp videre uten å koble ut
                self.shed[level] = []
                self.snapshot[level] = []
                self.level = level
                return await self._shed_next(now, base, need)
            on_all = awake or on_all
            on, covered = [], 0.0
            for entity_id in on_all:
                if covered >= need:
                    break
                on.append(entity_id)
                covered += self._estimate(entity_id)
            self.shed[level] = list(on)
        else:
            on = on_all
            self.shed[level] = list(entities)
        self.snapshot[level] = list(on)
        for entity_id in on:
            self.shed_w[entity_id] = round(self._estimate(entity_id))
        self.level = level
        self._last_shed = now
        self._drop_check = (level, base, 0.0)
        if on:
            await self._switch(SERVICE_TURN_OFF, on)
        self.stats.add("sheds")
        self._event("shed", level=level, entities=on)
        return on

    async def _shed_partial(self) -> None:
        """Nød: trinnene som bare er delvis ute, helt ut."""
        for lower in range(1, self.level + 1):
            rest = [
                e for e in self.label_entities(lower) if e not in self.level_shed(lower)
            ]
            self.shed[lower] = [*self.level_shed(lower), *rest]
            on = [e for e in rest if self._is_on(e)]
            if on:
                self.snapshot.setdefault(lower, []).extend(on)
                for entity_id in on:
                    self.shed_w[entity_id] = round(self._estimate(entity_id))
                await self._switch(SERVICE_TURN_OFF, on)

    def _partly_on(self) -> bool:
        """Står noen laster fortsatt på i trinn som bare er delvis ute?"""
        blocked = self.blocked_entities
        return any(
            e not in blocked and self._is_on(e)
            for level in range(1, self.level + 1)
            for e in self.label_entities(level)
        )

    async def _restore_one(self, entity_id: str) -> None:
        """Én last inn igjen fra det øverste trinnet."""
        level = self.level
        out = self.shed.get(level)
        if out is None:
            out = self.shed[level] = list(self.label_entities(level))
        if entity_id in out:
            out.remove(entity_id)
        own = self.shed_w.pop(entity_id, None)
        was_on = entity_id in self.snapshot.get(level, [])
        if was_on:
            self.snapshot[level].remove(entity_id)
            # Det målte for trinnet gjelder nå bare de som fortsatt er ute
            if own and level in self.drop:
                left = round(self.drop[level] - own)
                if left > 0:
                    self.drop[level] = left
                else:
                    self.drop.pop(level)  # ukjent: anslagene brukes
        if not out or not set(out) & set(self.snapshot.get(level, [])):
            # Ingen flere som var på: resten (som var av) slippes fri som før
            if was_on:
                self.snapshot.setdefault(level, []).append(entity_id)
            await self._restore(level)
            return
        if was_on and self._may_turn_on(entity_id):
            await self._switch(SERVICE_TURN_ON, [entity_id])
            self.note_switch_on()
            self._event("restore", level=level, entities=[entity_id])

    def _may_turn_on(self, entity_id: str) -> bool:
        rotation = self.rotation
        if self.water.configured and entity_id == self.water.entity_id:
            return not rotation.auto("water")
        heater = rotation.heaters.get(entity_id)
        if rotation.cooking.list_decides(entity_id):
            return False  # listen slår den på når det er plass
        if heater is None or heater.mode == "on":
            return True
        return not (
            heater.mode == "off"
            or (
                rotation.auto("heaters")
                and heater.deviation is not None
                and heater.deviation >= WARM_ABOVE
            )
        )

    async def _restore(self, level: int) -> None:
        entities = set(self.snapshot.pop(level, []))
        self.shed.pop(level, None)
        for entity_id in list(self.shed_w):
            if entity_id in entities:
                self.shed_w.pop(entity_id, None)
        rotation = self.rotation
        for entity_id in self.label_entities(level):
            heater = rotation.heaters.get(entity_id)
            if rotation.cooking.list_decides(entity_id):
                entities.discard(entity_id)
                continue
            if heater is None or heater.mode == "on":
                continue
            if heater.mode == "off" or (
                rotation.auto("heaters")
                and heater.deviation is not None
                and heater.deviation >= WARM_ABOVE
            ):
                # Alltid av, eller varm nok: listen slår den på når den trenger varme
                entities.discard(entity_id)
        self.level = level - 1
        # Berederen bestemmer selv når den skal på (tidsplan, releet), så
        # lenge automatikken styrer den
        if rotation.auto("water"):
            entities.discard(self.water.entity_id)
        still_blocked = self.blocked_entities
        on = sorted(e for e in entities if e not in still_blocked)
        if on:
            await self._switch(SERVICE_TURN_ON, on)
            self.note_switch_on()
        self._event("restore", level=level, entities=on)

    async def async_group_changed(self, group: str, enabled: bool) -> None:
        """Automatikken for en gruppe er slått av eller på."""
        now = dt_util.utcnow()
        if not enabled:
            if group == "shed":
                # Alt som er koblet ut, inn igjen
                while self.level > 0:
                    await self._restore(self.level)
                self._over_since = self._under_since = self._room_since = None
            elif group == "water" and self.water.configured:
                # Berederen på, så termostaten i den holder vannet varmt
                self.water.reason = "manual"
                if not self.water.is_on:
                    await self.water._set(True, now)
            elif group == "charger" and self.charger:
                # Laderen tilbake til full strøm: den lader som uten integrasjonen
                self.reason = "manual"
                await self._set_charger(int(self.option(OPT_CAR_MAX)), force=True)
        self._save()
        self.request()

    async def async_restore_all(self) -> None:
        """Koble inn alle trinn nå (manuell nullstilling)."""
        if self.rotation.fire:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="fire_active"
            )
        async with self._lock:
            while self.level > 0:
                await self._restore(self.level)
            self._over_since = self._under_since = self._room_since = None
            self._last_shed = dt_util.utcnow()
        self._notify()
        self._save(urgent=True)
        self.request()

    # ------------------------------------------------------------------ bil

    def _state(self, entity_id: str | None) -> str | None:
        if not entity_id or (state := self.hass.states.get(entity_id)) is None:
            return None
        return state.state

    def is_workday(self, day: date) -> bool:
        """Arbeidsdag i dag etter sensoren, andre døgn etter kalenderen dens.

        Sensoren sier bare noe om i dag. Brukt på andre døgn ble hele neste
        døgn billig når det var fridag i dag, og alle tidligere timer i analysen.
        """
        if day == dt_util.now().date():
            # Ukjent arbeidsdag regnes som arbeidsdag (ingen dyr dagtidslading)
            return self._state(self.workday_source) != STATE_OFF
        known = self.rotation.workdays.get(day)
        return day.weekday() < 5 if known is None else known

    def is_cheap_hour(self, now: datetime | None = None) -> bool:
        """Billig periode: fridag eller innenfor tidsvinduet."""
        local = dt_util.as_local(now or dt_util.utcnow())
        if self.workday_source and not self.is_workday(local.date()):
            return True
        start = int(self.option(OPT_CHEAP_START))
        end = int(self.option(OPT_CHEAP_END))
        hour = local.hour
        if start == end:
            return True
        if start > end:
            return hour >= start or hour < end
        return start <= hour < end

    def _rules(self) -> tuple[float, str]:
        """Hvor mye bilen vil ha før effektgrensen."""
        if not self.charger:
            return 0, "no_charger"
        mode = self.option(OPT_CHARGE_MODE)
        if mode != "plan":
            self.plan = {}
            self._plan_amps = None
            self._plan_slot = None
        if mode == "off":
            return 0, "off"
        # Planen regnes ut før de tidlige svarene (frakoblet, fullt), så siden
        # alltid viser den når batterinivået er kjent
        planned = self._plan_rule() if mode == "plan" else None
        if self._state(self.charger_status) == "disconnected":
            return 0, "disconnected"
        soc_now = _number(self._state(self.soc_source))
        target_soc = float(self.option(OPT_TARGET_SOC))
        if soc_now is not None and target_soc < 100:
            charging = bool(self.charger_amps)
            if soc_now >= target_soc or (
                not charging and soc_now > target_soc - SOC_RESTART
            ):
                return 0, "full"
        if mode == "plan":
            if planned is not None:
                return planned
            # Uten batterinivå: som smart
            mode = "smart"
        if mode == "smart" and not self.is_cheap_hour():
            soc = _number(self._state(self.soc_source))
            # Ukjent batterinivå: vent på billige timer
            if soc is None or soc >= float(self.option(OPT_MIN_SOC)):
                return 0, "waiting"
        wanted = float(self.option(OPT_CAR_MAX))
        if self.cap_source:
            cap = _number(self._state(self.cap_source))
            if cap is None:
                return 0, "cap_missing"
            wanted = min(wanted, cap)
        return wanted, "charging"

    def _departure(self, now: datetime) -> datetime:
        """Neste avreise i lokal tid."""
        local = dt_util.as_local(now)
        try:
            hour, minute = (
                int(x) for x in str(self.option(OPT_DEPARTURE)).split(":")[:2]
            )
            departure = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        except ValueError:
            departure = local.replace(hour=7, minute=0, second=0, microsecond=0)
        if departure <= local:
            departure += timedelta(days=1)
        return departure

    def _plan_rule(self) -> tuple[float, str] | None:
        """Klar til avreise: lad i de billigste kvarterene før avreise.

        Prisen er hele prisen med avtalen din (spot, Norgespris eller fastpris)
        pluss nettleie dag/natt. Like billige kvarter tas med, så ladingen
        spres jevnt i stedet for å gå for fullt i noen få timer.
        """
        soc = _number(self._state(self.soc_source))
        if soc is None:
            self.plan = {}
            self._plan_slot = None
            return None
        now = dt_util.utcnow()
        target = float(self.option(OPT_TARGET_SOC))
        per_pct = self.battery_kwh / PLAN_EFFICIENCY / 100
        soc = self._soc_estimate(soc, per_pct)
        need_kwh = max(target - soc, 0) * per_pct
        departure = self._departure(now)
        end = dt_util.as_utc(departure)
        voltage = self.voltage or NOMINAL_VOLTAGE
        car_min = int(self.option(OPT_CAR_MIN))
        car_max = int(self.option(OPT_CAR_MAX))
        # Begrenset i bilen: planen regner med det bilen faktisk tar, så
        # «Rekker avreise» stemmer. Laderen får fortsatt mer, så det merkes
        # med en gang grensen i bilen skrus opp.
        capped = self.car_cap is not None and self.car_cap < car_max
        plan_max = max(self.car_cap, car_min) if capped else car_max
        slots = self._plan_slots(now, end, voltage, car_min, plan_max)
        tolerance = float(self.option(OPT_PLAN_TOLERANCE)) / 100
        chosen = choose_slots(slots, need_kwh * PLAN_MARGIN, tolerance)
        self._plan_now_price = _straight_price(slots, need_kwh)
        if not chosen and need_kwh > 0:
            chosen = slots
        hours = sum((e - s).total_seconds() for s, e, *_ in chosen) / 3600
        periods = merge(chosen)
        slot_now = next((c for c in chosen if c[0] <= now < c[1]), None)
        # Et kvarter vi har begynt å lade i, fullføres (ingen av/på når
        # behovet krymper og kvarteret havner på grensen)
        if (
            slot_now is None
            and self._plan_slot is not None
            and self._plan_slot[0] <= now < self._plan_slot[1]
            and self.charger_amps
        ):
            slot_now = self._plan_slot
        self._plan_slot = slot_now
        future = [c[0] for c in chosen if c[0] > now]
        prices = [c[2] for c in chosen]
        self.plan = {
            "departure": departure.isoformat(),
            "need_kwh": round(need_kwh, 2),
            "hours": round(hours, 1),
            # Grense satt i bilen (A), når bilen tar mindre enn den får
            "car_cap": self.car_cap if capped else None,
            "only_cheap_hours": bool(chosen)
            and all(self.is_cheap_hour(c[0]) for c in chosen),
            # Første kvarter når planen venter, ellers None (= nå).
            # Faste tidspunkt, så attributtene ikke endres hvert tiende sekund.
            "start": dt_util.as_local(future[0]).isoformat()
            if slot_now is None and future
            else None,
            # Hele kvarter, så perioden som pågår ikke flytter seg hvert tiende sekund
            "periods": [
                [
                    dt_util.as_local(
                        a.replace(
                            minute=a.minute - a.minute % 15, second=0, microsecond=0
                        )
                    ).isoformat(),
                    dt_util.as_local(b).isoformat(),
                ]
                for a, b in periods[:6]
            ],
            "price": round(sum(prices) / len(prices), 3) if prices else None,
        }
        if need_kwh <= 0:
            self._plan_amps = None
            self._plan_slot = None
            return 0, "full"
        # Laveste jevne strøm som rekker frem (med margin), der de tunge timene
        # (lite plass under timesgrensen) får det de kan, og resten tas igjen i
        # de andre. Lite behov: bilens laveste strøm hele veien.
        level_kw = plan_level(
            chosen, need_kwh * PLAN_MARGIN, now, until=end - PLAN_RESERVE
        )
        per_amp = voltage * self.car_ratio / 1000
        amps = max(math.ceil(level_kw / per_amp - 0.05), car_min)
        amps = min(amps, car_max)
        if capped and self.car_cap is not None and amps >= self.car_cap:
            amps = car_max  # bilen tar uansett bare sitt; mer merkes straks
        # Jevnt: opp med en gang planen trenger 2 A mer (den henger etter),
        # ned bare i trinn med minst en halvtime imellom. Marginen gjør at
        # bilen ligger litt foran, så strømmen trappes ned mot slutten.
        old = self._plan_amps
        if old is not None:
            since = (
                (now - self._plan_changed).total_seconds()
                if self._plan_changed is not None
                else PLAN_DOWN_HOLD
            )
            small_rise = old < amps < old + PLAN_HYSTERESIS
            held_fall = amps < old and (
                old - amps < PLAN_HYSTERESIS or since < PLAN_DOWN_HOLD
            )
            if small_rise or held_fall:
                amps = old
        if amps != old:
            self._plan_changed = now
        self._plan_amps = amps
        # Strømmen planen vil bruke vises også mens den venter,
        # ellers ser «Rekker avreise» ut som nei hele dagen
        self.plan["amps"] = amps
        if slot_now is None:
            return 0, "waiting"
        return amps, "planned"

    def _soc_estimate(self, soc: float, per_pct: float) -> float:
        """Batterinivået med det som er ladet siden bilen sist meldte.

        Bilen melder hele prosent, ofte sjelden. Uten dette ser behovet ut til
        å stå stille mellom meldingene mens tiden går, og planen øker
        strømmen i små hopp mot slutten. Aldri mer enn en prosent ekstra.
        """
        seen = self._soc_seen
        if seen is None or soc != seen[0] or self.session_kwh < seen[1]:
            self._soc_seen = (soc, self.session_kwh)
            return soc
        if per_pct <= 0:
            return soc
        return soc + min((self.session_kwh - seen[1]) / per_pct, 0.9)

    def _plan_slots(
        self, now: datetime, end: datetime, voltage: float, car_min: int, car_max: int
    ) -> list[Slot]:
        """Kvarterene til avreise med pris og hvor mye bilen kan få (kW).

        Med timesgrense: det grensen gir rom for etter husets vanlige forbruk
        den timen (lært), så planen ikke regner med plass som ikke finnes.
        """
        # Det bilen faktisk trekker (andelen av grensen er lært)
        max_kw = car_max * voltage * self.car_ratio / 1000
        min_kw = car_min * voltage * self.car_ratio / 1000
        limit = self.hour_limit_used or self._hour_limit_seen
        if limit:
            limit = max(limit - self.hour_buffer_kwh, 0.0)
        # Husets vanlige forbruk uten berederen og uten bilen selv (ellers
        # ser timene bilen ladet i fjor natt ut som fulle)
        prof = (
            profile(self.rotation.normal_hourly(now), now, exclude=("water", "charger"))
            if limit
            else {}
        )
        out: list[Slot] = []
        for start, stop, price in self.rotation.slot_prices(now, end):
            kw = max_kw
            if limit:
                house = prof.get(dt_util.as_local(start).hour)
                if house is not None:
                    kw = min(max_kw, max(limit - house, min_kw))
            out.append((start, stop, price, kw))
        return out

    @property
    def start_window(self) -> float:
        """Hvor lenge en ny start regnes med før den måles (lært)."""
        return min(max(self.car_ramp_s * 1.5 + 10, SETTLE_MIN), START_SETTLE_MAX)

    def _learn_car(
        self, now: datetime, since: float, car_w: float, expected: float, window: float
    ) -> None:
        """Lær hvor raskt bilen kommer i gang, og hvor mye av grensen den trekker."""
        if self._ramp_open and expected > 0:
            if car_w >= RAMP_FOLLOW * expected:
                self._ramp_open = False
                weight = 0.5 if self.car_ramp_n < 3 else 0.2
                self.car_ramp_s = min(
                    max(self.car_ramp_s + weight * (since - self.car_ramp_s), 5.0),
                    START_SETTLE_MAX,
                )
                self.car_ramp_n += 1
                self.rotation.learn.track(
                    "charging",
                    "car_ramp",
                    "Lading: tid til bilen er i gang",
                    round(self.car_ramp_s),
                    "s",
                    f"brukte {since:.0f} s denne gangen",
                    threshold=0.1,
                )
            elif since >= window:
                self._ramp_open = False  # trakk ikke (full, kald): ingen læring
        amps = self.charger_amps or 0
        if (
            amps >= float(self.option(OPT_CAR_MIN))
            and since >= max(window, 120)
            and car_w > CAR_CHARGING_W
            and (self._ratio_at is None or (now - self._ratio_at).total_seconds() >= 60)
        ):
            self._ratio_at = now
            if self._check_cap(now, car_w, amps):
                return  # begrenset i bilen: andelen læres ikke av det
            sample = min(
                max(car_w / (amps * (self.voltage or NOMINAL_VOLTAGE)), RATIO_MIN),
                RATIO_MAX,
            )
            weight = 0.3 if self.car_ratio_n < RATIO_MIN_N else 0.05
            self.car_ratio += weight * (sample - self.car_ratio)
            self.car_ratio_n += 1
            self.rotation.learn.track(
                "charging",
                "car_ratio",
                "Lading: andel av grensen bilen trekker",
                round(self.car_ratio * 100),
                "%",
                f"{car_w:.0f} W på {amps} A",
                threshold=0.03,
            )

    def _check_cap(self, now: datetime, car_w: float, amps: int) -> bool:
        """Tar bilen fast mindre enn den har fått? Da er grensen satt i bilen.

        Sammenlignes med andelen bilen pleier å trekke (lært), så en bil som
        lader på én fase ikke regnes som begrenset. Varsler én gang per lading.
        """
        voltage = self.voltage or NOMINAL_VOLTAGE
        drawn = car_w / (voltage * self.car_ratio)
        soc = self.soc
        limited = (
            self.car_ratio_n >= RATIO_MIN_N
            and amps - drawn >= CAP_GAP
            and drawn < CAP_SHARE * amps
            and (soc is None or soc < CAP_SOC)
        )
        if not limited:
            self._cap_since = None
            if self.car_cap is not None and drawn > self.car_cap + 1:
                self.car_cap = None  # grensen i bilen er skrudd opp
            return False
        self._cap_since = self._cap_since or now
        if (now - self._cap_since).total_seconds() < CAP_HOLD:
            return True
        cap = max(round(drawn), 1)
        if self.car_cap is None or abs(cap - self.car_cap) >= 1:
            self.car_cap = cap
            self.rotation.learn.track(
                "charging",
                "car_cap",
                "Lading: grense satt i bilen",
                cap,
                "A",
                f"trekker {car_w:.0f} W på {amps} A",
                threshold=0.1,
            )
        if not self._cap_warned:
            self._cap_warned = True
            self._send(
                "⚠️ Bilen tar mindre strøm enn den får",
                f"Bilen lader med ca. {cap} A, men har fått {amps} A. "
                "Sjekk ladegrensen i bilen (appen eller skjermen i bilen).",
                priority="advarsel",
                kind="charger",
                group="car_cap",
                speak=False,
            )
        return True

    def _stable_base(
        self, now: datetime, house: float, car_w: float, voltage: float
    ) -> float:
        """Huset uten bil, uten å la seg lure av målinger som ligger etter.

        Rett etter en ny ladestrøm oppdateres HAN og laderen ikke samtidig. Da
        regnes bilen med det den er satt til, og huset med snittet før endringen,
        til målingene har fulgt etter (eller SETTLE_MAX har gått).
        """
        live = max(house - car_w, 0.0)
        window = timedelta(minutes=float(self.option(OPT_BASE_AVG)))
        # Klokken kan ha gått bakover (NTP): eldre enn vinduet eller fra fremtiden ut
        self._base_samples = deque(
            (t, v) for t, v in self._base_samples if timedelta(0) <= now - t <= window
        )
        avg = (
            sum(v for _, v in self._base_samples) / len(self._base_samples)
            if self._base_samples
            else None
        )
        since = (now - self._last_cmd_at).total_seconds() if self._last_cmd_at else 1e9
        expected = (self.charger_amps or 0) * voltage * self.car_ratio
        follows = abs(car_w - expected) <= SETTLE_TOLERANCE * voltage
        # Ny start: bilen regnes med det den fikk fra første sekund, til den
        # måles (vinduet læres). Uten det ser starten ut som husets forbruk.
        start = self._cmd_from_w < voltage and self._cmd_delta_w > 0
        window = self.start_window if start else SETTLE_MAX
        self._learn_car(now, since, car_w, expected, window)
        if start:
            # Til bilen er målt i gang (eller vinduet er ute), ikke lenger
            self.settling = self._ramp_open and since < window
        else:
            self.settling = (
                self._cmd_from_w >= voltage
                and since < window
                and not (since >= SETTLE_MIN and follows)
            )
        if self.settling and start:
            # Huset ligger mellom «bilen trekker alt» og «bilen trekker det
            # som er målt»: snittet før starten, innenfor de to
            guess = max(house - expected, 0.0)
            base = live if avg is None else max(guess, min(avg, live))
        elif self.settling:
            guess = max(house - expected, 0.0)
            low = min(live, guess)
            if self._cmd_delta_w < 0:
                # Etter en senking kan totalen ennå vise den gamle ladingen
                low = max(low + self._cmd_delta_w, 0.0)
            # Aldri lavere enn snittet: da kan ikke bilen settes for høyt
            base = low if avg is None else max(avg, low)
        else:
            base = live
            self._base_samples.append((now, live))
            avg = sum(v for _, v in self._base_samples) / len(self._base_samples)
        self.base_avg_w = round(avg) if avg is not None else None
        if self.settling:
            self.charge_stats.hold(now, "settle")
        return base

    def _draw_ratio(self, current: int, voltage: float) -> float:
        """Andelen av ladestrømmen bilen trekker, til timesregnestykket.

        Lært, men først etter nok målinger. Trekker bilen mer enn det nå,
        gjelder målingen, så timen aldri anslås for lavt.
        """
        ratio = self.car_ratio if self.car_ratio_n >= RATIO_MIN_N else 1.0
        if current and self.car_w and not self.settling:
            ratio = max(ratio, min(self.car_w / (current * voltage), RATIO_MAX))
        return ratio

    def _hour_amps(
        self, now: datetime, base: float, voltage: float, reserve: float
    ) -> int | None:
        """Ladestrøm timesgrensen tåler, regnet i kWh med stabiliseringsbuffer.

        Bilen endres bare når estimatet for timen går over grensen, eller er mer
        enn bufferen under den. Da settes den midt i båndet.
        """
        limit = self.hour_limit_used
        hour = self.rotation.hour
        self.hour_estimate = None
        if not limit or hour.hour_start is None:
            return None
        this_hour = now.replace(minute=0, second=0, microsecond=0)
        used = hour.energy if hour.hour_start == this_hour else 0.0
        left_h = max((this_hour + timedelta(hours=1) - now).total_seconds(), 1) / 3600
        usable = limit - self.hour_buffer_kwh
        band = self.stable_kwh
        if left_h < 1 / 6:
            band /= 2  # siste 10 min: strammere
        house = (self.base_avg_w if self.base_avg_w is not None else base) + reserve
        current = self.charger_amps or 0
        per_amp = voltage * self._draw_ratio(current, voltage)  # W bilen trekker per A

        def estimate(amps: float) -> float:
            return used + (house + amps * per_amp) * left_h / 1000

        def best(cap: float) -> int:
            return max(math.floor(((cap - used) * 1000 / left_h - house) / per_amp), 0)

        self.hour_estimate = round(estimate(current), 2)
        if left_h * 3600 < END_HOLD:
            # Siste minuttene hopper regnestykket mye (lite tid igjen å dele
            # på): ingen økning eller start, bare ned hvis timen ellers går over
            if estimate(current) > usable:
                return min(current, best(usable - band / 2))
            return current
        if estimate(current) > usable:
            return best(usable - band / 2)
        if estimate(current) < usable - band:
            return max(current, best(usable - band / 2))
        if current:
            self.charge_stats.hold(now, "band")
        return current

    def _car_target(
        self,
        base: float,
        allowed: float,
        voltage: float,
        reserve: float,
        now: datetime | None = None,
    ) -> int:
        wanted, reason = self._rules()
        self.charger_wanted = int(wanted)
        now = now or dt_util.utcnow()
        cooking = self.rotation.cooking.active
        # Lager mat: la plassen til komfyren stå
        reserve += self.rotation.cooking.car_reserve
        no_room = "cooking" if cooking else "no_capacity"
        instant = self.instant_allowed or allowed
        bounds = {
            "wanted": wanted,
            "max_current": math.floor((instant - base - reserve) / voltage),
        }
        hour_amps = self._hour_amps(now, base, voltage, reserve)
        if hour_amps is not None:
            bounds["hour"] = hour_amps
        else:
            # Uten timesgrense: effektgrensen gjelder som før
            bounds["max_current"] = math.floor((allowed - base - reserve) / voltage)
        # Det huset gir plass til nå, uansett hva planen vil ha
        self.charger_possible = int(
            min(
                max(min(v for k, v in bounds.items() if k != "wanted"), 0),
                float(self.option(OPT_CAR_MAX)),
            )
        )
        if wanted <= 0:
            self.reason = reason
            self.adjust_cause = reason
            self._update_yield(now, False)
            return 0
        self.adjust_cause = min(bounds, key=lambda k: bounds[k])
        if self.adjust_cause == "wanted":
            self.adjust_cause = "room" if reason != "planned" else "plan"
        headroom = min(v for k, v in bounds.items() if k != "wanted")
        target = min(wanted, headroom)
        car_min = float(self.option(OPT_CAR_MIN))
        mode = self.option(OPT_CHARGE_MODE)
        # Ovnene gir plass når «lad nå» er på, eller planen ikke rekker frem
        behind = reason == "planned" and target < wanted / PLAN_MARGIN
        squeezed = target < wanted - 1 and (mode == "on" or behind)
        self._update_yield(now, squeezed and not cooking)
        if not self.charger_amps and target >= car_min:
            # Start: litt luft, ikke rett etter et stopp, og ikke mens laster
            # er utkoblet (med mindre «lad nå» eller avreise snart)
            soon = reason == "planned" and float(self.plan.get("hours") or 9) < 1
            margin = math.ceil(START_MARGIN_W / voltage)
            paused = (
                self._stop_capacity_at is not None
                and (now - self._stop_capacity_at).total_seconds() < START_PAUSE
            )
            shed = self.level > 0 and mode != "on" and not soon
            if headroom < car_min + margin or paused or shed:
                self.reason = no_room
                self.adjust_cause = "shed" if shed else "start"
                return 0
        if target < car_min:
            self.reason = no_room
            return 0
        if target < wanted:
            self.reason = "limited"
            self._limited_at = now
        elif (
            self.reason != "limited"
            or self._limited_at is None
            or (now - self._limited_at).total_seconds() >= LIMITED_HOLD
        ):
            self.reason = "planned" if reason == "planned" else "charging"
        return int(target)

    def _sync_applied(self, now: datetime) -> None:
        """Grensen Easee faktisk har: endret i appen, eller et kall som forsvant."""
        if not self.applied_source or self.charger_amps is None:
            return
        applied = _number(self._state(self.applied_source))
        if applied is None or int(applied) == self.charger_amps:
            return
        if self._charger_busy:
            return
        since = (now - self._last_cmd_at).total_seconds() if self._last_cmd_at else 1e9
        if since < 60:
            return  # skyen har ikke rukket å melde tilbake
        _LOGGER.info(
            "Easee har %s A, ikke %s A som sist sendt: bruker Easees verdi",
            applied,
            self.charger_amps,
        )
        self.charger_amps = int(applied)

    def _update_yield(self, now: datetime, squeezed: bool) -> None:
        """Ovnene gir fra seg plass etter et minutt, og får den tilbake etter fem."""
        connected = self.car_connected is not False
        squeezed = squeezed and connected
        if squeezed:
            self._yield_clear_since = None
            self._yield_since = self._yield_since or now
            if (
                not self.heat_yield
                and (now - self._yield_since).total_seconds() >= YIELD_ON
            ):
                self.heat_yield = True
                self.timeline.add("charge_start", "Ovnene gir plass til bilen")
                self.rotation.heater_list.request()
        else:
            self._yield_since = None
            if not self.heat_yield:
                return
            self._yield_clear_since = self._yield_clear_since or now
            if (
                not connected
                or (now - self._yield_clear_since).total_seconds() >= YIELD_OFF
            ):
                self.heat_yield = False
                self._yield_clear_since = None
                self.timeline.add("charge_stop", "Ovnene får plassen tilbake")
                self.rotation.heater_list.request()

    async def _set_charger(self, amps: float, force: bool = False) -> None:
        """Send ny grense til Easee. Ned går straks, opp går gradvis."""
        if not self.charger:
            return
        amps = int(amps)
        if amps < float(self.option(OPT_CAR_MIN)):
            amps = 0
        room = amps  # det som er ledig, før maks for bilen
        amps = min(amps, int(self.option(OPT_CAR_MAX)))
        current = self.charger_amps
        busy = self._charger_busy
        # Stopp mens et kall om noe annet pågår (f.eks. en økning som henger)
        # skal ikke vente på det kallet
        urgent = force and busy and self._last_sent != amps
        if current == amps and not urgent:
            return
        # Ingen bil, ingen kommando. Ukjent status (Easee-skyen nede, oppstart):
        # bare ned, aldri opp. Nødstopp sendes alltid.
        connected = self.car_connected
        # Frakoblet: 0 A sendes én gang, så står laderen stille til bilen kommer
        if not force and (
            (connected is False and amps > 0)
            or (connected is None and amps > (current or 0))
        ):
            return
        now = dt_util.utcnow()
        if (
            not force
            and self.charger_paused_until is not None
            and now < self.charger_paused_until
        ):
            self.charge_stats.hold(now, "pause")
            return  # Easee har bedt oss vente (429)
        step = float(self.car_step)
        if current is not None and not force:
            if amps > current:
                # Litt under det som er ledig, så små svingninger ikke gir nye kall
                if room - RAISE_MARGIN >= float(self.option(OPT_CAR_MIN)):
                    amps = min(room - RAISE_MARGIN, int(self.option(OPT_CAR_MAX)))
                if amps - current < step:
                    self.charge_stats.hold(now, "step")
                    return
                if (
                    self._last_raise is not None
                    and (now - self._last_raise).total_seconds() < RAISE_HOLD
                ):
                    self.charge_stats.hold(now, "raise_hold")
                    return
                # Mange kall siste time: spar dem til å gå ned
                self.raises_held = self.commands_last_hour(now) >= COMMAND_SOFT_LIMIT
                if self.raises_held:
                    self.charge_stats.hold(now, "soft_limit")
                    return
            else:
                if amps > 0 and current - amps < step:
                    self.charge_stats.hold(now, "step")
                    return
                # Små senkinger samles: høyst én per LOWER_HOLD. Store og stopp går straks.
                if (
                    amps > 0
                    and current - amps < LOWER_NOW
                    and self._last_lower is not None
                    and (now - self._last_lower).total_seconds() < LOWER_HOLD
                ):
                    self.charge_stats.hold(now, "lower_hold")
                    return
        retry = RETRY_FORCED if force else RETRY_AFTER
        if (
            self._last_fail is not None
            and (now - self._last_fail).total_seconds() < retry
        ):
            return
        # Ett kall om gangen, og styringen venter aldri på skyen. Unntak: et
        # tvunget kall (nødstopp, målefeil) sendes straks ved siden av.
        if busy and not urgent:
            return
        cause = (
            "emergency"
            if force and amps == 0 and self.reason == "emergency"
            else ("fuse" if force else self.adjust_cause)
        )
        self._cmd_seq += 1
        self._last_sent = amps
        task = self.entry.async_create_task(
            self.hass,
            self._send_charger(amps, current, cause, self._cmd_seq),
            f"{DOMAIN} lader",
        )
        self._charger_tasks.add(task)
        task.add_done_callback(self._charger_tasks.discard)

    @property
    def _charger_busy(self) -> bool:
        """Et kall til laderen pågår."""
        return any(not t.done() for t in self._charger_tasks)

    def commands_last_hour(self, now: datetime | None = None) -> int:
        """Kommandoer sendt til laderen siste time."""
        since = (now or dt_util.utcnow()) - timedelta(hours=1)
        return sum(1 for t in self._commands if t >= since)

    async def _send_charger(
        self,
        amps: int,
        current: int | None,
        cause: str | None = None,
        seq: int | None = None,
    ) -> None:
        if seq is None:
            self._cmd_seq += 1
            seq = self._cmd_seq
        now = dt_util.utcnow()
        self._commands.append(now)
        self._save()
        try:
            async with asyncio.timeout(CHARGER_TIMEOUT):
                await self.hass.services.async_call(
                    "easee",
                    EASEE_SERVICE,
                    {"device_id": self.charger, "current_p1": amps, "time_to_live": 0},
                    blocking=True,
                )
        except Exception as err:  # noqa: BLE001 - skytjeneste
            stale = seq != self._cmd_seq
            self._done_seq = max(self._done_seq, seq)
            if stale:
                # Et nyere kall er sendt (nødstopp): det avgjør, ikke dette
                _LOGGER.debug("Eldre kall til laderen (%s A) feilet: %s", amps, err)
                return
            # Fra når kallet ga opp, så et hengende kall ikke gjentas med en gang
            self._last_fail = dt_util.utcnow()
            _LOGGER.warning("Kunne ikke sette ladestrøm til %s A: %s", amps, err)
            text = str(err).lower()
            if "429" in text or "too many" in text:
                self.charger_paused_until = self._last_fail + timedelta(
                    seconds=RATE_LIMIT_PAUSE
                )
                self._save(urgent=True)
                self.timeline.add(
                    "charge_stop", "Easee ba om pause (for mange kall): venter 5 min"
                )
            if not self.charger_failed:
                self.charger_failed = True
                self._send(
                    "⚠️ Laderen svarer ikke",
                    f"Fikk ikke satt ladestrømmen til {amps} A. Prøver igjen.",
                    priority="advarsel",
                    kind="charger",
                )
            self.request()
            return
        newer_done = self._done_seq > seq
        self._done_seq = max(self._done_seq, seq)
        if seq != self._cmd_seq:
            # Et nyere kall (nødstopp) ble sendt mens dette pågikk. Ble det nyere
            # ferdig først, kan skyen ha brukt dette sist: regn med det verste,
            # så neste runde sender stoppen på nytt.
            if newer_done and amps > (self.charger_amps or 0):
                _LOGGER.info(
                    "Eldre kall (%s A) ble ferdig etter stoppen: sender stopp igjen",
                    amps,
                )
                self.charger_amps = amps
                self.request()
            return
        self._last_fail = None
        if self.charger_failed:
            self.charger_failed = False
            self._send(
                "✅ Laderen svarer igjen",
                "Kontakten med billaderen er tilbake.",
                priority="info",
                kind="charger",
                group="charger",
                resolves=True,
                speak=False,
            )
        self.charger_paused_until = None
        if amps > (current or 0):
            self._last_raise = now
        else:
            self._last_lower = now
        self._last_cmd_at = dt_util.utcnow()
        voltage = self.voltage or NOMINAL_VOLTAGE
        self._cmd_from_w = self.car_w
        self._cmd_delta_w = (amps - (current or 0)) * voltage
        self._ramp_open = self.car_w < voltage and amps > (current or 0)
        if (
            amps == 0
            and (current or 0) > 0
            and self.reason
            in (
                "no_capacity",
                "cooking",
            )
        ):
            self._stop_capacity_at = now
        self.charge_stats.add(
            now,
            current,
            amps,
            cause=cause,
            mode=self.option(OPT_CHARGE_MODE),
            reason=self.reason,
            house_w=round(self.house or 0),
            base_w=round(self.base or 0),
            hour_estimate=self.hour_estimate,
            top=self.rotation.top_text(("charger",)) if amps < (current or 0) else "",
        )
        self.charger_amps = amps
        self._notify()
        # Forholdene kan ha endret seg mens kallet pågikk
        self.request()

    # ------------------------------------------------------------------ ladeinfo

    @property
    def battery_kwh(self) -> float:
        """Batteristørrelsen: lært fra ladingene, ellers innstillingen."""
        if self.option(OPT_BATTERY_AUTO) and self.battery.learned:
            return self.battery.learned
        return float(self.option(OPT_BATTERY_KWH))

    def _learn_battery(self, now: datetime, car_w: float) -> None:
        if not self.charger or not self.soc_source:
            return
        before = self.battery.learned
        session = self.battery.sample(
            now,
            car_w > CAR_CHARGING_W,
            self.soc,
            self.session_kwh,
            self._state(self.charger_status) == "disconnected",
            PLAN_EFFICIENCY,
        )
        if session is None:
            return
        self._save(urgent=True)
        text = (
            f"{session['from']} → {session['to']} % med {session['kwh']} kWh: "
            f"{session['battery']} kWh batteri"
        )
        self.timeline.add(
            "tuning",
            f"Batteri: {text}"
            + ("" if session["used"] else f" (ikke brukt, {session['why']})"),
        )
        after = self.battery.learned
        if session["used"] and after is not None:
            self.rotation.learn.note(
                "charging", "Batteristørrelse", before, after, "kWh", text
            )

    @property
    def soc(self) -> float | None:
        """Bilens batterinivå."""
        return _number(self._state(self.soc_source))

    @property
    def charge_kwh_left(self) -> float | None:
        """kWh fra nettet til «Lad til» (med tap)."""
        soc = self.soc
        if soc is None:
            return None
        target = float(self.option(OPT_TARGET_SOC))
        battery = self.battery_kwh
        return round(max(target - soc, 0) / 100 * battery / PLAN_EFFICIENCY, 2)

    @property
    def charge_kw(self) -> float:
        """Ladeeffekt nå (kW): målt, ellers satt strøm."""
        if self.car_w > CAR_CHARGING_W:
            return self.car_w / 1000
        if self.charger_amps and self.reason in ("charging", "limited", "planned"):
            return self.charger_amps * (self.voltage or NOMINAL_VOLTAGE) / 1000
        return 0.0

    @property
    def charge_finish(self) -> datetime | None:
        """Beregnet ferdig ladet, rundet til 5 min."""
        left = self.charge_kwh_left
        kw = self.charge_kw
        if left is None or left <= 0 or kw <= 0:
            return None
        finish = dt_util.utcnow() + timedelta(hours=left / kw)
        minutes = (finish.minute // 5 + 1) * 5
        return finish.replace(minute=0, second=0, microsecond=0) + timedelta(
            minutes=minutes
        )

    @property
    def price(self) -> float | None:
        """Strømpris nå (kr/kWh): valgt prissensor, ellers prisen med avtalen din."""
        if self.price_source:
            return self.rotation._price(self.price_source)
        try:
            prices = self.rotation.prices()
        except Exception:  # noqa: BLE001 - prisen er bare til visning
            return None
        chosen = prices.agreement or prices.norgespris
        return round(chosen.total, 4) if chosen is not None else None

    @property
    def charge_cost(self) -> float | None:
        """Kostnad for resten av ladingen med prisen nå."""
        left, price = self.charge_kwh_left, self.price
        if left is None or price is None:
            return None
        return round(left * price, 1)

    @property
    def ready_by_departure(self) -> bool | None:
        """Rekker bilen avreise med dagens tempo (planmodus)."""
        if self.option(OPT_CHARGE_MODE) != "plan":
            return None
        left = self.charge_kwh_left
        if left is None:
            return None
        if left <= 0:
            return True
        if not self.plan.get("hours"):
            return False
        amps = self.plan.get("amps") or 0
        # Som i planen: det bilen faktisk trekker av grensen (lært)
        kw = amps * (self.voltage or NOMINAL_VOLTAGE) * self.car_ratio / 1000
        possible = kw * self.plan["hours"]
        return possible >= left

    # ------------------------------------------------------------------ kapasitetsledd

    def _record_peaks(self) -> None:
        """Lagre dagens høyeste time for kapasitetsleddet."""
        completed = self.rotation.hour.completed
        if completed is None:
            return
        start, energy, _ = completed
        key = start.isoformat()
        if key == self._last_completed:
            return
        self._last_completed = key
        day = dt_util.as_local(start).date()
        month = day.strftime("%Y-%m")
        self._close_month(month)
        self.daily_peaks = {
            d: v for d, v in self.daily_peaks.items() if d.startswith(month)
        }
        self.peak_hours = {
            d: h for d, h in self.peak_hours.items() if d in self.daily_peaks
        }
        iso = day.isoformat()
        self._log_hour(start, energy, measured=False)
        local = dt_util.as_local(start)
        logged = self.hour_log.get(iso, {}).get(f"{local.hour:02d}")
        if not (logged and logged[1]) and energy > self.daily_peaks.get(iso, 0.0):
            self.daily_peaks[iso] = round(energy, 3)
            self.peak_hours[iso] = local.hour
            self.peak_measured[iso] = False
        self.stats.peak(energy)
        self._tune_hour(start, energy)

    def _log_hour(self, start: datetime, energy: float, measured: bool) -> str:
        """Husk timen; behold i dag og i går."""
        local = dt_util.as_local(start)
        day = local.date().isoformat()
        hours = self.hour_log.setdefault(day, {})
        old = hours.get(f"{local.hour:02d}")
        if not measured and old and old[1]:
            return day  # måleren har allerede gitt timen
        hours[f"{local.hour:02d}"] = [round(energy, 3), measured]
        for key in sorted(self.hour_log)[:-2]:
            del self.hour_log[key]
        return day

    def meter_hour(self, start: datetime, energy: float) -> None:
        """Målerens tall for en hel time erstatter estimatet i døgntoppen."""
        day = self._log_hour(start, energy, measured=True)
        hours = self.hour_log.get(day, {})
        values = {h: v[0] for h, v in hours.items()}
        hour: int | None = self.peak_hours.get(day)
        if "00" in hours:
            # Hele døgnet er fulgt: toppen er høyeste time, målt eller estimert
            peak_hour = max(values, key=values.get)
            peak = values[peak_hour]
            measured = bool(hours[peak_hour][1])
            hour = int(peak_hour)
        else:
            peak = max(self.daily_peaks.get(day, 0.0), energy)
            measured = peak == round(energy, 3)
            if measured:
                hour = dt_util.as_local(start).hour
        if day[:7] == dt_util.now().strftime("%Y-%m") or day in self.daily_peaks:
            self.daily_peaks[day] = round(peak, 3)
            self.peak_measured[day] = measured
            if hour is not None:
                self.peak_hours[day] = hour
            self.peak_measured = {
                d: v for d, v in self.peak_measured.items() if d in self.daily_peaks
            }
        self._save()
        self._notify()
        self.request()

    def _tune_hour(self, start: datetime, energy: float) -> None:
        """Lær av timen som er over, og nullstill tellingen for den nye."""
        end = start + timedelta(hours=1)
        adjustments = [
            a
            for a in self.charge_stats.log
            if (t := dt_util.parse_datetime(a["time"])) and start <= t < end
        ]
        changes = self.tuner.close_hour(
            start,
            energy=energy,
            limit=self._hour_limit_seen,
            adjustments=adjustments,
            charge_seconds=self._hour_charge_s,
            disturbed=self._hour_disturbed,
            target=float(self.option(OPT_ADJUST_TARGET)),
            stable=self.stable_kwh,
            buffer=self.hour_buffer_kwh,
            step=self.car_step,
            auto={
                "stable": bool(self.option(OPT_STABLE_AUTO)),
                "buffer": bool(self.option(OPT_BUFFER_AUTO)),
                "step": bool(self.option(OPT_STEP_AUTO)),
            },
        )
        for text in changes:
            self.timeline.add("tuning", text)
        names = {
            "stable": "Stabiliseringsbuffer",
            "buffer": "Buffer timesgrense",
            "step": "Minste endring",
        }
        for item in list(self.tuner.log)[-len(changes) :] if changes else []:
            self.rotation.learn.note(
                "charging",
                names.get(item["kind"], item["kind"]),
                item["from"],
                item["to"],
                item["unit"],
                item["why"],
            )
        self._hour_charge_s = 0.0
        self._hour_disturbed = False
        self._hour_limit_seen = None

    @property
    def stable_kwh(self) -> float:
        """Stabiliseringsbuffer: lært eller satt."""
        if self.option(OPT_STABLE_AUTO) and self.tuner.stable is not None:
            return self.tuner.stable
        return float(self.option(OPT_CHARGE_STABLE))

    @property
    def hour_buffer_kwh(self) -> float:
        """Buffer under timesgrensen: lært eller satt."""
        if self.option(OPT_BUFFER_AUTO) and self.tuner.buffer is not None:
            return self.tuner.buffer
        return float(self.option(OPT_HOUR_BUFFER))

    @property
    def car_step(self) -> int:
        """Minste endring i ladestrøm: lært eller satt."""
        if self.option(OPT_STEP_AUTO) and self.tuner.step is not None:
            return self.tuner.step
        return int(float(self.option(OPT_CAR_STEP)))

    def rates_changed(self) -> None:
        """Nye satser er tatt i bruk: vis det i loggen, uten å vekke noen."""
        day = local_day()
        self._send(
            "💡 Nye priser gjelder",
            f"Satsene fra {day.day}.{day.month}. er tatt i bruk. "
            "Du finner dem under Strøm og priser.",
            priority="info",
            kind="month",
            speak=False,
            quiet=True,
        )

    def _close_month(self, month: str) -> None:
        """Ny måned: ta vare på sluttresultatet for den forrige."""
        older = sorted({d[:7] for d in self.daily_peaks if d[:7] < month})
        if not older:
            return
        last = older[-1]
        peaks = {d: v for d, v in self.daily_peaks.items() if d.startswith(last)}
        status = evaluate(
            peaks,
            0.0,
            f"{last}-99",
            parse_numbers(self.option(OPT_TIERS)),
            self.tier_prices(_last_day(last)),  # prisene som gjaldt da
        )
        top = sorted(peaks.items(), key=lambda p: p[1], reverse=True)[:3]
        self.last_month = {
            "month": last,
            "average": status.average,
            "tier": status.label,
            "cost": status.cost,
            "days": len(peaks),
            "top_days": [
                {"date": d, "kwh": v, "hour": self.peak_hours.get(d)} for d, v in top
            ],
        }
        self._save()
        self._month_report(last, status, top)

    def _month_report(self, month: str, status: TariffStatus, top: list) -> None:
        """Rapport for måneden som er over."""
        rotation = self.rotation
        bucket = CostTracker._round(rotation.cost.months.get(month))
        uses = rotation.cost._uses(rotation.cost.use_months.get(month))
        names = {k: name for k, (_s, name) in rotation.consumers().items()}
        names["rest"] = "resten av huset"
        fees = rotation.monthly_fees()
        fee = fees["grid"]
        lines = [
            f"Kapasitetsledd: {status.label}, {status.cost:.0f} kr "
            f"(snitt {status.average:.2f} kWh)."
            if status.cost is not None
            else f"Kapasitetsledd: {status.label} (snitt {status.average:.2f} kWh).",
            "Toppdøgn: "
            + ", ".join(f"{d[8:10]}.{d[5:7]} {v:.2f} kWh" for d, v in top)
            + ".",
        ]
        if bucket is not None:
            fee += fees["supplier"]
            bill = bucket["actual"] + (status.cost or 0) + fee
            lines.append(
                f"Strøm {bucket['kwh']:.0f} kWh: {bucket['actual']:.0f} kr. "
                f"Regning ca. {bill:.0f} kr"
                + (" med fastledd." if fee else " (uten fastledd).")
            )
            if bucket["saved"] is not None:
                saved = bucket["saved"]
                lines.append(
                    f"Norgespris {'sparte' if saved >= 0 else 'kostet'} "
                    f"{abs(saved):.0f} kr mot spotpris."
                )
        biggest = sorted(
            ((k, v) for k, v in uses.items() if k != "rest"),
            key=lambda kv: -kv[1]["kr"],
        )[:3]
        if biggest:
            lines.append(
                "Mest: "
                + ", ".join(f"{names.get(k, k)} {v['kr']:.0f} kr" for k, v in biggest)
                + "."
            )
        tips = [t for t in rotation.tips() if t["level"] in ("warn", "tip")][:3]
        if tips:
            lines.append(
                "Tips: " + " ".join(f"{t['title']}: {t['text']}" for t in tips)
            )
        self._send(
            f"🗓️ Månedsrapport {month[5:7]}.{month[:4]}",
            " ".join(lines),
            priority="info",
            kind="month",
        )

    @property
    def tier_limit(self) -> float | None:
        """Trinngrensen timesgrensen holder seg innenfor (kWh), None = ingen."""
        status = self.tariff_status()
        if status is None:
            return None
        tiers = parse_numbers(self.option(OPT_TIERS))
        return tiers[status.target_tier] if status.target_tier < len(tiers) else None

    @property
    def top_peaks(self) -> list[tuple[str, float]]:
        """Månedens tre høyeste døgnmaks."""
        month = dt_util.now().strftime("%Y-%m")
        peaks = [(d, v) for d, v in self.daily_peaks.items() if d.startswith(month)]
        return sorted(peaks, key=lambda p: p[1], reverse=True)[:3]

    @property
    def capacity(self) -> float | None:
        """Snitt av de tre høyeste (grunnlaget for kapasitetsleddet)."""
        top = self.top_peaks
        return round(sum(v for _, v in top) / len(top), 3) if top else None

    def tier_prices(self, day: date | None = None) -> list[float]:
        """Pris per kapasitetstrinn i kr/mnd med mva, i dag eller på en dato."""
        prices = parse_numbers(
            rate(self.entry.options, OPT_TIER_PRICES, day or local_day())
        )
        if self.option(OPT_GRID_VAT):
            return prices
        vat = 1 + float(self.option(OPT_VAT)) / 100
        return [round(p * vat, 2) for p in prices]

    def tariff_status(self, now: datetime | None = None) -> TariffStatus | None:
        """Trinn og hvor mye timen tåler. Krever husets effektsensor."""
        if not self.rotation.house_source:
            return None
        now = now or dt_util.utcnow()
        today = dt_util.as_local(now).date().isoformat()
        month = today[:7]
        peaks = {d: v for d, v in self.daily_peaks.items() if d.startswith(month)}
        return evaluate(
            peaks,
            peaks.get(today, 0.0),
            today,
            parse_numbers(self.option(OPT_TIERS)),
            self.tier_prices(),
            self.max_tier,
            self.start_tier(now),
            self.auto_max_tier,
        )

    def last_month_average(self, now: datetime) -> float | None:
        """Snittet (topp 3 døgn) forrige måned endte på, hvis det er kjent."""
        local = dt_util.as_local(now).date().replace(day=1)
        previous = (local - timedelta(days=1)).isoformat()[:7]
        peaks = [v for d, v in self.daily_peaks.items() if d.startswith(previous)]
        if peaks:
            return sum(sorted(peaks, reverse=True)[:3]) / 3
        last = self.last_month or {}
        if last.get("month") == previous and last.get("average") is not None:
            return float(last["average"])
        return None

    def last_month_tier(self, now: datetime) -> int | None:
        """Trinnet forrige måned endte i, hvis det er kjent."""
        average = self.last_month_average(now)
        if average is None:
            return None
        return tier_of(average, parse_numbers(self.option(OPT_TIERS)))

    def start_tier(self, now: datetime) -> int | None:
        """Trinnet Automatisk sikter mot de første døgnene i måneden.

        Forrige måneds trinn. Med «Prøv trinnet under»: trinnet under hvis
        forrige måned lå nær grensen. Klarer ikke huset det, går måneden over,
        og da holdes trinnet den faktisk er i.
        """
        tier = self.last_month_tier(now)
        average = self.last_month_average(now)
        if tier is None or average is None or tier == 0:
            return tier
        if not self.option(OPT_AUTO_TRY_LOWER):
            return tier
        tiers = parse_numbers(self.option(OPT_TIERS))
        if tier - 1 < len(tiers) and average <= tiers[tier - 1] + TRY_LOWER_KWH:
            return tier - 1
        return tier

    @property
    def max_tier(self) -> int | None:
        """Høyeste trinn brukeren vil være i, None = bli i dagens trinn."""
        value = self.option(OPT_MAX_TIER)
        try:
            return None if value in (None, "", "auto") else int(value)
        except (TypeError, ValueError):
            return None

    @property
    def auto_max_tier(self) -> int | None:
        """Høyeste trinn Automatisk sikter mot, None = ingen grense."""
        value = self.option(OPT_AUTO_MAX_TIER)
        try:
            return None if value in (None, "", "none") else int(value)
        except (TypeError, ValueError):
            return None

    def _tier_changed(self, status: TariffStatus) -> None:
        self.stats.add("tier_changes")
        self._event("tier", tier=status.label, reason=status.reason)
        self._send(
            "📈 Nytt kapasitetstrinn",
            status.reason,
            priority="advarsel",
            kind="tier",
        )

    def _check_tariff(self, now: datetime) -> None:
        """Varsle ved nytt trinn og når timen ligger an til å gi nytt trinn."""
        status = self.tariff_status(now)
        if status is None:
            return
        month = dt_util.as_local(now).strftime("%Y-%m")
        if month != self._tier_month:
            self._tier_month = month
            self._tier = None
        if status.days < 3:
            # Snittet er kunstig lavt de første døgnene (manglende døgn teller
            # som 0) og stiger hver dag. Varsle bare når det går over forrige
            # måneds trinn; det er da noe faktisk har endret seg.
            baseline = self.last_month_tier(now)
            reference = self._tier if self._tier is not None else baseline
            if reference is not None and status.tier > reference:
                self._tier_changed(status)
            self._tier = None if reference is None else max(status.tier, reference)
        else:
            if self._tier is not None and status.tier != self._tier:
                self._tier_changed(status)
            self._tier = status.tier
        projected = self.rotation.hour_projected
        hour_key = dt_util.as_local(now).strftime("%Y-%m-%dT%H")
        if (
            status.ready
            and projected is not None
            and projected > status.hour_allows
            and self._warned_hour != hour_key
            and dt_util.as_local(now).minute >= TIER_WARN_FROM
        ):
            self._warned_hour = hour_key
            over = projected - status.hour_allows
            self._send(
                "⚠️ Timen gir nytt trinn",
                f"Timen ligger an til {projected:.1f} kWh, {over:.1f} kWh over det "
                f"den tåler. {status.reason}",
                priority="advarsel",
                kind="tier",
                group="tier_hour",
            )

    def _check_health(self, now: datetime) -> None:
        """Varsle når valgte sensorer forsvinner og kommer tilbake."""
        if self._last_health and (now - self._last_health).total_seconds() < 10:
            return
        self._last_health = now
        new, back = self.health.check(now)
        for missing in new:
            self._event(
                "sensor_missing",
                entity_id=missing.entity_id,
                role=missing.role,
                consequence=missing.consequence,
            )
        # Røykvarslere TTS-soner selv melder, er alt utelatt i health.py. De andre
        # (ikke valgt i TTS-soner) må varsles herfra: ingen andre sier fra.
        for missing in new:
            self._send(
                "⚠️ Sensor mangler",
                f"{missing.role} ({missing.entity_id}): {missing.consequence}",
                priority="advarsel",
                kind="sensor",
                group=f"sensor_{missing.entity_id}",
            )
        for entity_id in back:
            self._event("sensor_back", entity_id=entity_id)
            self._send(
                "✅ Sensor tilbake",
                entity_id,
                priority="info",
                kind="sensor",
                group=f"sensor_{entity_id}",
                resolves=True,
            )
        if new or back:
            self._notify()
            self._save(urgent=True)

    def _count(self, now: datetime, car_w: float) -> None:
        """Energi til bilen, driftstid og ovner som sliter."""
        if self.stats.roll(now) and self.stats.previous:
            self._event("week_closed", **self.stats.previous)
        self._learn_battery(now, car_w)
        if self._state(self.charger_status) == "disconnected":
            self.session_kwh = 0.0
            # Ny lading: grensen i bilen kan være endret
            self.car_cap = None
            self._cap_since = None
            self._cap_warned = False
        last = self._last_energy
        self._last_energy = now
        if last is None:
            return
        seconds = (now - last).total_seconds()
        if not 0 < seconds <= 300:
            return
        kwh = 0.0
        if car_w > CAR_CHARGING_W:
            self._hour_charge_s += seconds
            kwh = car_w * seconds / 3_600_000
            self.session_kwh += kwh
            self.stats.add("car_kwh", kwh)
        if self.charger and self.soc_source:
            self._track_plan(now, kwh)
        if self.water.configured and self.water.running:
            self.stats.add("water_hours", seconds / 3600)
        for heater in self.rotation.heaters.values():
            if (
                heater.deviation is not None
                and heater.deviation <= STRUGGLE_DEVIATION
                and heater.power is not None
                and heater.max_power
                and heater.power >= heater.max_power * STRUGGLE_SHARE
            ):
                self.stats.struggle(heater.entity_id, seconds)

    def _track_plan(self, now: datetime, kwh: float) -> None:
        """Før loggen over hvordan ladeplanen traff (Læring-fanen)."""
        departure = self.plan.get("departure")
        finished = self.plan_log.update(
            now,
            active=self.option(OPT_CHARGE_MODE) == "plan",
            connected=self.car_connected,
            soc=self.soc,
            target=float(self.option(OPT_TARGET_SOC)),
            departure=dt_util.parse_datetime(departure) if departure else None,
            need_kwh=self.plan.get("need_kwh"),
            planned_price=self.plan.get("price"),
            now_price=self._plan_now_price,
            kwh=kwh,
            price=self.price if kwh > 0 else None,
        )
        if finished is None:
            return
        soc = finished["soc_end"]
        at = f" ({soc:.0f} %)" if soc is not None else ""
        text = (
            f"Ladeplan: klar til avreise{at}"
            if finished["ready"]
            else f"Ladeplan: ikke klar til avreise{at}, mål {finished['target']:.0f} %"
        )
        self.timeline.add("charge_stop", text)
        self._save(urgent=True)

    # ------------------------------------------------------------------ varsler

    def _event(self, kind: str, **data: Any) -> None:
        self.hass.bus.async_fire(
            EVENT_LOAD,
            {"config_entry_id": self.entry.entry_id, "type": kind, **data},
        )
        if text := self._timeline_text(kind, data):
            self.timeline.add(kind, text)

    def name(self, entity_id: str) -> str:
        """Visningsnavn."""
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id

    def names(self, entity_ids: Any) -> str:
        """Kommaseparerte navn, eller «ingen»."""
        return ", ".join(self.name(e) for e in entity_ids or []) or "ingen"

    def _timeline_text(self, kind: str, data: dict[str, Any]) -> str | None:
        if kind == "shed":
            return f"Trinn {data.get('level')}: koblet ut {self.names(data.get('entities'))}"
        if kind == "restore":
            return f"Trinn {data.get('level')} inn igjen: {self.names(data.get('entities'))}"
        if kind == "emergency":
            return f"Nødstopp: {data.get('amps', 0):.1f} A, alt koblet ut"
        if kind == "sensor_fault":
            return "Måling borte: bilen stoppet"
        if kind == "sensor_ok":
            return "Måling tilbake"
        if kind == "tier":
            return f"Nytt kapasitetstrinn: {data.get('tier')}"
        if kind == "setback":
            if data.get("active"):
                return f"Nattsenk: {self.names(data.get('entities'))} senket"
            return f"Nattsenk slutt: {self.names(data.get('entities'))}"
        if kind == "comfort":
            return f"Komfortplan: {self.name(data.get('entity', ''))} til {data.get('temperature')}°"
        return None

    def _send(
        self,
        title: str,
        message: str,
        priority: str | None = None,
        kind: str | None = None,
        group: str | None = None,
        resolves: bool = False,
        speak: bool = True,
        quiet: bool = False,
        spoken: str | None = None,
        buttons: list[dict[str, str]] | None = None,
        receivers: Any = None,
    ) -> None:
        """Logg på siden og varsle valgte mottakere."""
        self.notifier.send(
            title,
            message,
            priority,
            kind,
            group,
            resolves,
            speak=speak,
            quiet=quiet,
            spoken=spoken,
            buttons=buttons,
            receivers=receivers,
        )

    @callback
    def async_options_updated(self) -> None:
        """Nye grenser gjelder straks."""
        self.comfort.start()
        self.request()
