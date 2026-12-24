"""Lager mat: hold av plass til komfyren, og la bil, bereder og ovner vike.

Ingenting slås av så lenge det er god plass. Laveste av strømgrensen og det timen
tåler, minus en reserve til komfyren og det resten av huset bruker, er det bil,
bereder og ovner får dele. Bilen får det som er til overs, berederen og ovnene
tas ut etter tur når det ikke rekker, og kommer tilbake når det er plass.

Gjelder bare gruppene automatikken styrer. Det varer i en valgt tid, eller så
lenge komfyren er på når den måles og får starte det selv. Overlever omstart. Rom som blir for kalde, og soverom der noen sover, varmes som vanlig.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from statistics import median_low
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import (
    COOKING_MAX,
    COOKING_MIN,
    OPT_COOKING_AUTO,
    OPT_COOKING_MINUTES,
    OPT_WATER_ORDER,
)
from .cooking_stats import CookingStats

if TYPE_CHECKING:
    from .controller import Heater, RotationController

# W som holdes ledig til neste plate eller stekeovnen
COOKING_RESERVE_W = 3000.0
# Komfyren går av og på: det høyeste resten av huset har brukt så lenge gjelder,
# så ovnene ikke går i takt med termostaten i stekeovnen
PEAK_WINDOW = timedelta(minutes=10)
# Målerne oppdateres hver for seg. Medianen over så lang tid tar bort hoppet når
# en last nettopp er slått av og husets måler ikke har fått det med seg ennå
SETTLE = timedelta(seconds=30)
STALE = timedelta(minutes=2)
# Automatisk start: komfyren er på når den trekker så mye, så lenge i strekk.
# Klokke, viftedrift og hvilestrøm ligger langt under
STOVE_ON_W = 300.0
STOVE_ON_FOR = timedelta(seconds=30)
# Ferdig når den har vært av så lenge: stekeovnens termostat slår av i minutter
STOVE_OFF_FOR = timedelta(minutes=20)
STOVE_OFF_SHOW = timedelta(minutes=5)  # vis slutten først når den trolig er av
# Aldri lenger enn dette: måleren kan ha hengt seg opp
AUTO_MAX = timedelta(hours=3)


class Cooking:
    """Når det startet, når det er over, og hvor mye plass lastene har."""

    def __init__(self, rotation: RotationController) -> None:
        """Ikke i gang."""
        self.rotation = rotation
        self.started: datetime | None = None
        self.until: datetime | None = None
        # Ovner som ble for kalde: varmes resten av tiden (ikke av og på)
        self.released: set[str] = set()
        self.waiting: set[str] = set()  # ovner som er av for å gi plass
        self._unsub: Callable[[], None] | None = None
        self.stats = CookingStats()
        self.automatic = False  # startet av komfyren: varer til den er av
        self.blocked = False  # avsluttet for hånd: ikke start igjen før den er av
        self._stove_on: datetime | None = None
        self._stove_off: datetime | None = None
        self._raw: deque[tuple[datetime, float]] = deque()
        self._peaks: deque[tuple[datetime, float]] = deque()

    @property
    def length(self) -> timedelta:
        """Valgt lengde."""
        minutes = float(self.rotation.option(OPT_COOKING_MINUTES))
        return timedelta(minutes=min(max(minutes, COOKING_MIN), COOKING_MAX))

    @property
    def active(self) -> bool:
        """I gang nå."""
        if self.until is None:
            return self.automatic
        return dt_util.utcnow() < self.until

    @property
    def auto_enabled(self) -> bool:
        """Komfyren måles, og får starte det selv."""
        return self.rotation.has_stove and bool(self.rotation.option(OPT_COOKING_AUTO))

    # ------------------------------------------------------------------ plass

    def _heater_w(self) -> float:
        """Effekten til ovnene listen styrer nå (W)."""
        ranking = self.rotation.heater_list
        return sum(
            (h.power or 0.0) if h.power is not None else ranking.rated(h)
            for h in self.rotation.heaters.values()
            if h.mode == "auto" and ranking.is_on(h.entity_id)
        )

    def _water_w(self) -> float:
        load = self.rotation.load
        if load is None or not load.water.configured or not load.water.is_on:
            return 0.0
        return max(load.water.power or 0.0, 0.0)

    def sample(self, now: datetime, base: float) -> None:
        """Resten av huset nå: uten bil, bereder og ovnene listen styrer.

        Måles hele tiden, så det er kjent idet noen trykker «Lager mat».
        """
        others = max(base - self._water_w() - self._heater_w(), 0.0)
        self._raw.append((now, others))
        while now - self._raw[0][0] > SETTLE:
            self._raw.popleft()
        self._peaks.append((now, median_low(v for _, v in self._raw)))
        while now - self._peaks[0][0] > PEAK_WINDOW:
            self._peaks.popleft()

    @property
    def room(self) -> float | None:
        """W bil, bereder og ovner kan dele. None: ukjent (måleren svarer ikke)."""
        load = self.rotation.load
        if load is None or not load.active:
            return 0.0  # uten måling av huset: alt viker
        if (
            load.allowed is None
            or not self._peaks
            or dt_util.utcnow() - self._peaks[-1][0] > STALE
        ):
            return None
        peak = max(v for _, v in self._peaks)
        return max(load.allowed - peak - COOKING_RESERVE_W, 0.0)

    @property
    def car_reserve(self) -> float:
        """W bilen skal la stå ledig, utover det huset bruker nå."""
        if not self.active or not self._peaks:
            return 0.0
        peak = max(v for _, v in self._peaks)
        return COOKING_RESERVE_W + max(peak - self._raw[-1][1], 0.0)

    @property
    def water_room(self) -> float | None:
        """W berederen kan bruke. Kobles den ut før ovnene, får de sitt først."""
        room = self.room
        if room is None or not self._water_first:
            return room
        return max(room - self._heater_w(), 0.0)

    @property
    def _water_first(self) -> bool:
        return self.rotation.option(OPT_WATER_ORDER) == "first"

    @property
    def heater_budget(self) -> float | None:
        """Effektgrensen for ovnene nå, None når den ikke gjelder."""
        if not self.active or not self.rotation.auto("heaters"):
            return None
        room = self.room
        if room is None:
            return None
        water = self._water_w()
        # Berederen er på vei ut i neste steg: ikke ta ovnene for den
        if water and self._water_first and room - self._heater_w() < water:
            water = 0.0
        return max(room - water, 0.0)

    def exempt(self, heater: Heater) -> bool:
        """Varmes uansett: for kaldt rom, eller soverom der noen sover."""
        if not self.active:
            return False
        ranking = self.rotation.heater_list
        if ranking.is_cold(heater):
            self.released.add(heater.entity_id)
        return heater.entity_id in self.released or ranking.priority(heater)

    def list_decides(self, entity_id: str) -> bool:
        """Laststyringen skal ikke slå på ovnen selv: listen vet om det er plass."""
        heater = self.rotation.heaters.get(entity_id)
        return (
            self.active
            and heater is not None
            and heater.mode == "auto"
            and self.rotation.auto("heaters")
        )

    @property
    def paused(self) -> list[str]:
        """Det som viker nå: «charger», «water» og ovnene (entitetene)."""
        load = self.rotation.load
        if not self.active:
            return []
        out = []
        if load is not None and load.charger and load.reason == "cooking":
            out.append("charger")
        if load is not None and load.water.configured and load.water.cooking_cut:
            out.append("water")
        is_on = self.rotation.heater_list.is_on
        return out + sorted(e for e in self.waiting if not is_on(e))

    # ------------------------------------------------------------------ start og stopp

    @callback
    def start(self) -> None:
        """Start, eller begynn tiden på nytt hvis den alt går."""
        self.automatic = self.blocked = False
        self.started = dt_util.utcnow()
        self.until = self.started + self.length
        self.stats.begin(self.started, automatic=False)
        self.released.clear()
        self._log("Lager mat: holder av plass til")
        self._changed()

    @callback
    def _start_auto(self) -> None:
        """Komfyren er på: hold av plass til den er av."""
        self.automatic = True
        self.started = dt_util.utcnow()
        self.until = None
        self.stats.begin(self.started, automatic=True)
        if self.rotation.load is not None:
            self.rotation.load.timeline.add("auto", "Lager mat: komfyren er på")
        self._changed()

    @callback
    def end(self) -> None:
        """Avsluttet for hånd: komfyren starter det ikke igjen før den har vært av."""
        self.blocked = self.auto_enabled and self._stove_on is not None
        if self.automatic:
            self.blocked = True
        self.stop()

    @callback
    def stop(self) -> None:
        """Avslutt. Alt kommer tilbake på vanlig måte, én last om gangen."""
        if self.started is None:
            return
        self.stats.finish(dt_util.utcnow())
        self.started = self.until = None
        self.automatic = False
        self.released.clear()
        self.waiting.clear()
        if self.rotation.load is not None:
            self.rotation.load.timeline.add("auto", "Lager mat: ferdig")
        self._changed()

    @callback
    def options_updated(self) -> None:
        """Ny lengde underveis: slutten flyttes."""
        self.check_stove(dt_util.utcnow())
        if self.started is None or self.automatic or not self.active:
            return  # startet av komfyren: varer til den er av, uansett valgt tid
        until = self.started + self.length
        if until == self.until:
            return
        self.until = until
        if not self.active:
            self.stop()
            return
        self._log("Lager mat: flyttet til")
        self._changed()

    def _log(self, text: str) -> None:
        if self.rotation.load is not None and self.until is not None:
            clock = f"{dt_util.as_local(self.until):%H:%M}"
            self.rotation.load.timeline.add("auto", f"{text} {clock}")

    @callback
    def _changed(self) -> None:
        self.schedule()
        r = self.rotation
        r.refresh()
        r.heater_list.request()
        if r.load is not None:
            r.load.request()
            r.load._notify()
        r.save_now()

    @callback
    def schedule(self) -> None:
        """Vekk styringen når tiden er ute."""
        self.cancel()
        if self.until is not None:
            self._unsub = async_track_point_in_utc_time(
                self.rotation.hass, self._expired, self.until
            )

    @callback
    def cancel(self) -> None:
        """Stopp klokken (slutten er lagret)."""
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    @callback
    def _expired(self, _now: datetime) -> None:
        self._unsub = None
        if not self.automatic and self.auto_enabled and self._stove_on is not None:
            self._start_auto()  # tiden er ute, men komfyren er fortsatt på
            return
        self.stop()

    # ------------------------------------------------------------------ komfyren

    @callback
    def check_stove(self, now: datetime) -> None:
        """Start når komfyren slås på, og avslutt når den har vært av en stund."""
        if not self.auto_enabled:
            self._stove_on = self._stove_off = None
            self.blocked = False
            if self.automatic:
                self.stop()
            return
        power = self.rotation.stove_power
        if power is not None and power >= STOVE_ON_W:
            self._stove_off = None
            self._stove_on = self._stove_on or now
        else:  # også når måleren ikke svarer: ikke heng igjen
            self._stove_on = None
            self._stove_off = self._stove_off or now
        off_for = now - self._stove_off if self._stove_off else timedelta(0)
        if off_for >= STOVE_OFF_FOR:
            self.blocked = False
        if self.automatic:
            self._follow_stove(now, off_for)
        elif (
            not self.active
            and not self.blocked
            and not self.rotation.fire
            and self._stove_on is not None
            and now - self._stove_on >= STOVE_ON_FOR
        ):
            self._start_auto()

    def _follow_stove(self, now: datetime, off_for: timedelta) -> None:
        if self.started is not None and now - self.started >= AUTO_MAX:
            self.end()
        elif off_for >= STOVE_OFF_FOR:
            self.stop()
        elif self._stove_on is not None and self.until is not None:
            self.until = None  # på igjen
            self._changed()
        elif self.until is None and off_for >= STOVE_OFF_SHOW and self._stove_off:
            self.until = self._stove_off + STOVE_OFF_FOR
            self._changed()

    @callback
    def track(self, now: datetime) -> None:
        """Statistikk: hva som viker, og hvor mye huset og komfyren bruker."""
        if self.active:
            r = self.rotation
            self.stats.track(now, self.paused, r.house_power, r.stove_power)

    # ------------------------------------------------------------------ lagring

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {**self._session(), "stats": self.stats.as_dict()}

    def _session(self) -> dict[str, Any]:
        if self.started is None:
            return {"blocked": True} if self.blocked else {}
        return {
            "started": self.started.isoformat(),
            "until": self.until.isoformat() if self.until else None,
            "automatic": self.automatic,
            "released": sorted(self.released),
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fortsetter etter omstart, hvis tiden ikke gikk ut imens."""
        data = data or {}
        self.stats.restore(data.get("stats"))
        self._resume(data)
        if self.started is None:  # tiden gikk ut mens Home Assistant var nede
            until = dt_util.parse_datetime(str(data.get("until") or ""))
            self.stats.finish(until or dt_util.utcnow())

    def _resume(self, data: dict[str, Any]) -> None:
        self.blocked = bool(data.get("blocked"))
        automatic = bool(data.get("automatic"))
        started = dt_util.parse_datetime(str(data.get("started") or ""))
        until = dt_util.parse_datetime(str(data.get("until") or ""))
        if started is None or (until is None and not automatic):
            return
        if until is not None and until <= dt_util.utcnow():
            return
        self.started = dt_util.as_utc(started)
        self.until = dt_util.as_utc(until) if until else None
        self.automatic = automatic
        self.released = set(data.get("released") or [])
