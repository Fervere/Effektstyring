"""Lager mat: hold av plass til komfyren, og la bil, bereder og ovner vike.

Ingenting slås av så lenge det er god plass. Laveste av strømgrensen og det timen
tåler, minus en reserve til komfyren og det resten av huset bruker, er det bil,
bereder og ovner får dele. Bilen får det som er til overs, berederen og ovnene
tas ut etter tur når det ikke rekker, og kommer tilbake når det er plass.

Gjelder bare gruppene automatikken styrer. Det varer i en valgt tid og overlever
omstart. Rom som blir for kalde, og soverom der noen sover, varmes som vanlig.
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

from .const import COOKING_MAX, COOKING_MIN, OPT_COOKING_MINUTES, OPT_WATER_ORDER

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
        return self.until is not None and dt_util.utcnow() < self.until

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
        self.started = dt_util.utcnow()
        self.until = self.started + self.length
        self.released.clear()
        self._log("Lager mat: holder av plass til")
        self._changed()

    @callback
    def stop(self) -> None:
        """Avslutt. Alt kommer tilbake på vanlig måte, én last om gangen."""
        if self.until is None:
            return
        self.started = self.until = None
        self.released.clear()
        self.waiting.clear()
        if self.rotation.load is not None:
            self.rotation.load.timeline.add("auto", "Lager mat: ferdig")
        self._changed()

    @callback
    def options_updated(self) -> None:
        """Ny lengde underveis: slutten flyttes."""
        if self.started is None or not self.active:
            return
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
        self.stop()

    # ------------------------------------------------------------------ lagring

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        if self.started is None or self.until is None:
            return {}
        return {
            "started": self.started.isoformat(),
            "until": self.until.isoformat(),
            "released": sorted(self.released),
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fortsetter etter omstart, hvis tiden ikke gikk ut imens."""
        data = data or {}
        started = dt_util.parse_datetime(str(data.get("started") or ""))
        until = dt_util.parse_datetime(str(data.get("until") or ""))
        if started is None or until is None or until <= dt_util.utcnow():
            return
        self.started, self.until = dt_util.as_utc(started), dt_util.as_utc(until)
        self.released = set(data.get("released") or [])
