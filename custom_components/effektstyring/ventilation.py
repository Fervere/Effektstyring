"""Ventilasjon: lavere viftetrinn når alle er ute, og oversikt over aggregatet.

Viften styres bare fra «hjemme»-trinnet til «borte»-trinnet og tilbake. Står
viften på et annet trinn (for eksempel forsert av en dusjautomasjon eller satt
for hånd), røres den ikke. Settes den om mens vi har senket den, er det den
andres valg som gjelder: vi slipper taket uten å sette tilbake.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.util import dt as dt_util

from .const import (
    CONF_VENT_AWAY_OPTION,
    CONF_VENT_EFFICIENCY,
    CONF_VENT_EXTRACT,
    CONF_VENT_FAN,
    CONF_VENT_FILTER,
    CONF_VENT_HEATER,
    CONF_VENT_HOME_ENTITIES,
    CONF_VENT_HOME_OPTION,
    CONF_VENT_OUTDOOR,
    CONF_VENT_PERSONS,
    CONF_VENT_POWER,
    CONF_VENT_SUPPLY,
    OPT_VENT_AWAY,
    OPT_VENT_DELAY,
)

if TYPE_CHECKING:
    from .controller import RotationController

_LOGGER = logging.getLogger(__name__)

_MISSING = ("unavailable", "unknown", "")
# Tilstander som betyr at noen er hjemme (brytere, gjestemodus, tilstedeværelse)
_HOME_STATES = ("on", "home", "occupied", "detected", "true")
HEATER_ON = 0.5  # % (eller W) over dette regnes ettervarmeren som på


class Ventilation:
    """Ventilasjonsaggregatet."""

    def __init__(self, rotation: RotationController, data: dict[str, Any]) -> None:
        """Fra oppsettet."""
        self.rotation = rotation
        self.hass = rotation.hass
        self.fan: str | None = data.get(CONF_VENT_FAN)
        self.power_source: str | None = data.get(CONF_VENT_POWER)
        self.heater: str | None = data.get(CONF_VENT_HEATER)
        self.supply: str | None = data.get(CONF_VENT_SUPPLY)
        self.outdoor: str | None = data.get(CONF_VENT_OUTDOOR)
        self.extract: str | None = data.get(CONF_VENT_EXTRACT)
        self.efficiency: str | None = data.get(CONF_VENT_EFFICIENCY)
        self.filter: str | None = data.get(CONF_VENT_FILTER)
        self.persons: list[str] = list(data.get(CONF_VENT_PERSONS) or [])
        self.home_entities: list[str] = list(data.get(CONF_VENT_HOME_ENTITIES) or [])
        self.home_option: str | None = data.get(CONF_VENT_HOME_OPTION)
        self.away_option: str | None = data.get(CONF_VENT_AWAY_OPTION)
        self.applied = False  # vi har satt borte-trinnet
        self.applied_since: datetime | None = None
        # Satt om for hånd mens den var senket: ikke senk igjen før noen er hjemme
        self.released = False
        self.away_since: datetime | None = None
        self.heater_seconds_today = 0.0
        self._heater_was_on = False
        self._last: datetime | None = None
        self._day: str | None = None
        self._filter_day: str | None = None

    @property
    def configured(self) -> bool:
        """Har vifte å styre."""
        return bool(self.fan)

    def _num(self, entity_id: str | None) -> float | None:
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state in _MISSING:
            return None
        try:
            return float(state.state)
        except ValueError:
            return 1.0 if state.state == STATE_ON else 0.0

    @property
    def option(self) -> str | None:
        """Viftetrinnet nå."""
        state = self.hass.states.get(self.fan) if self.fan else None
        if state is None or state.state in _MISSING:
            return None
        return state.state

    @property
    def options(self) -> list[str]:
        """Trinnene viften har."""
        state = self.hass.states.get(self.fan) if self.fan else None
        return list(state.attributes.get("options") or []) if state else []

    @property
    def heater_on(self) -> bool:
        """Ettervarmeren går nå."""
        value = self._num(self.heater)
        return value is not None and value > HEATER_ON

    def home_signals(self) -> list[str]:
        """Andre tegn på at noen er hjemme som er på nå (gjester, barnevakt …)."""
        out = []
        for entity_id in self.home_entities:
            state = self.hass.states.get(entity_id)
            if state is not None and state.state.lower() in _HOME_STATES:
                out.append(entity_id)
        return out

    def everyone_away(self) -> bool:
        """Alle valgte personer er borte (ukjent posisjon teller som hjemme),
        og ingen andre tegn på at noen er hjemme."""
        if not self.persons:
            return False
        if self.home_signals():
            return False
        for person in self.persons:
            state = self.hass.states.get(person)
            if state is None or state.state in _MISSING or state.state == "home":
                return False
        return True

    async def _select(self, option: str) -> bool:
        try:
            await self.hass.services.async_call(
                "select",
                "select_option",
                {ATTR_ENTITY_ID: self.fan, "option": option},
                blocking=True,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Kunne ikke sette %s til %s: %s", self.fan, option, err)
            return False
        return True

    async def async_step(self, now: datetime) -> None:
        """Hvert minutt."""
        if not self.configured:
            return
        today = dt_util.as_local(now).date().isoformat()
        if self._day != today:
            if self._day is not None:
                self.heater_seconds_today = 0.0
            self._day = today
        if self._last is not None and self._heater_was_on:
            seconds = (now - self._last).total_seconds()
            if 0 < seconds <= 600:
                self.heater_seconds_today += seconds
        self._last = now
        self._heater_was_on = self.heater_on
        self._check_filter(today)

        rot = self.rotation
        enabled = bool(rot.option(OPT_VENT_AWAY)) and bool(
            self.home_option and self.away_option
        )
        vacation = self.on_vacation(now)
        away = vacation or self.everyone_away()
        if not enabled:
            if self.applied:
                await self._restore()
            self.away_since = None
            self.released = False
            return
        if away:
            self.away_since = self.away_since or now
            delay = timedelta(minutes=float(rot.option(OPT_VENT_DELAY)))
            if vacation or now - self.away_since >= delay:
                await self._set_away(now)
        else:
            self.away_since = None
            self.released = False
            if self.applied:
                await self._restore()

    def on_vacation(self, now: datetime) -> bool:
        """Huset står tomt på grunn av en ferie."""
        vacation = self.rotation.vacation
        return bool(vacation.configured and vacation.away_now(now))

    async def _set_away(self, now: datetime) -> None:
        current = self.option
        if self.applied:
            if current is not None and current != self.away_option:
                # Noen har satt et annet trinn mens vi var borte: deres valg,
                # også om de valgte hjemme-trinnet. Gjelder til noen er hjemme.
                self.applied = False
                self.applied_since = None
                self.released = True
            return
        if self.released:
            return
        if current != self.home_option:
            return  # forsert eller satt for hånd: ikke rør
        if await self._select(self.away_option):
            self.applied = True
            self.applied_since = now
            name = self.rotation.load.name(self.fan) if self.rotation.load else ""
            self.rotation.note_switch(
                self.fan, False, f"{name}: {self.away_option}, alle er ute", "vent_away"
            )

    async def _restore(self) -> None:
        current = self.option
        if current is None:
            return  # vent til viften svarer
        if current == self.away_option:
            if not await self._select(self.home_option):
                return
            load = self.rotation.load
            self.rotation.note_switch(
                self.fan,
                True,
                f"{load.name(self.fan) if load else ''}: {self.home_option}, "
                "noen er hjemme",
                "vent_home",
            )
        self.applied = False
        self.applied_since = None

    def _check_filter(self, today: str) -> None:
        if not self.filter:
            return
        state = self.hass.states.get(self.filter)
        if state is None or state.state != STATE_ON:
            if (
                self._filter_day is not None
                and state is not None
                and state.state == STATE_OFF
            ):
                self._filter_day = None
                if self.rotation.load is not None:
                    self.rotation.load._send(
                        "✅ Filteralarm avsluttet",
                        "Filteralarmen på ventilasjonen er nullstilt.",
                        priority="info",
                        kind="sensor",
                        group="vent_filter",
                        resolves=True,
                        speak=False,
                    )
            return
        if self._filter_day == today:
            return
        self._filter_day = today
        load = self.rotation.load
        if load is not None:
            load._send(
                "🌀 Filteralarm på ventilasjonen",
                "Aggregatet melder at filteret bør byttes.",
                priority="advarsel",
                kind="sensor",
                group="vent_filter",
            )

    def info(self) -> dict[str, Any]:
        """Til siden."""
        rot = self.rotation
        return {
            "configured": self.configured,
            "fan": self.fan,
            "entities": {
                "supply": self.supply,
                "outdoor": self.outdoor,
                "extract": self.extract,
                "efficiency": self.efficiency,
                "heater": self.heater,
                "power": self.power_source,
            },
            "option": self.option,
            "options": self.options,
            "home_option": self.home_option,
            "away_option": self.away_option,
            "enabled": bool(rot.option(OPT_VENT_AWAY)),
            "delay": float(rot.option(OPT_VENT_DELAY)),
            "applied": self.applied,
            "applied_since": self.applied_since.isoformat()
            if self.applied_since
            else None,
            "vacation": self.on_vacation(dt_util.utcnow()),
            "away_since": self.away_since.isoformat() if self.away_since else None,
            "everyone_away": self.everyone_away(),
            "persons": self.persons,
            "home_entities": self.home_entities,
            "home_signals": self.home_signals(),
            "released": self.released,
            "power_source": self.power_source,
            "power": self._num(self.power_source),
            "heater": self.heater,
            "heater_value": self._num(self.heater),
            "heater_on": self.heater_on,
            "heater_hours_today": round(self.heater_seconds_today / 3600, 2),
            "supply": self._num(self.supply),
            "outdoor": self._num(self.outdoor),
            "extract": self._num(self.extract),
            "efficiency": self._num(self.efficiency),
            "filter_alarm": bool(
                self.filter
                and (s := self.hass.states.get(self.filter)) is not None
                and s.state == STATE_ON
            ),
        }

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "applied": self.applied,
            "applied_since": self.applied_since.isoformat()
            if self.applied_since
            else None,
            "released": self.released,
            "day": self._day,
            "heater_seconds": self.heater_seconds_today,
            "filter_day": self._filter_day,
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Fra lagring."""
        data = data or {}
        self.applied = bool(data.get("applied"))
        since = dt_util.parse_datetime(str(data.get("applied_since") or ""))
        self.applied_since = dt_util.as_utc(since) if since else None
        self.released = bool(data.get("released"))
        self._day = data.get("day")
        self.heater_seconds_today = float(data.get("heater_seconds") or 0.0)
        self._filter_day = data.get("filter_day")
