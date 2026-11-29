"""Behovsstyring av ovnene.

Ovner med egen termostat trekker lite når de har nådd temperaturen. Da er det
plass til flere uten at effekttoppen blir høyere enn én full gruppe:

1. Alle i aktiv gruppe er varme og noen i hvilende gruppe trenger varme:
   bytt gruppe med en gang.
2. Ellers: legg til den ovnen i hvilende gruppe med størst avvik under
   settpunkt, én om gangen, så lenge den målte effekten pluss ovnens
   merkeeffekt holder seg innenfor budsjettet.
3. Over budsjettet, eller en ekstra ovn er blitt varm: ta den ut igjen.

Laststyringen og sikringsvernet ligger over dette og kan koble ut alt.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from .const import DOMAIN, OPT_DEMAND, OPT_NEED

if TYPE_CHECKING:
    from .controller import Heater, RotationController

_LOGGER = logging.getLogger(__name__)

ADD_EVERY = 120  # s mellom hver ekstra ovn, så effekten rekker å vises
SWITCH_MIN = 300  # s minst mellom gruppebytter styrt av behov
IDLE_SHARE = 0.15  # under 15 % av merkeeffekten: termostaten har slått av
WARM_EXTRA = 0.5  # ekstra ovn over settpunkt + 0,5° tas ut
OVER_BUDGET = 1.05


class DemandController:
    """Fyller opp ledig ovnseffekt etter behov."""

    def __init__(self, rotation: RotationController) -> None:
        """Knytt til rotasjonen."""
        self.rotation = rotation
        self.last_action: str | None = None
        self._last_add: datetime | None = None
        self._last_switch: datetime | None = None
        self._task: asyncio.Task | None = None

    @property
    def enabled(self) -> bool:
        """Slått på i innstillingene."""
        return bool(self.rotation.option(OPT_DEMAND))

    @property
    def possible(self) -> bool:
        """Krever effektsensor på minst én ovn i hver gruppe."""
        r = self.rotation
        return all(
            any(r.heaters[e].power_source for e in members)
            for members in r.groups.values()
        )

    def _rated(self, heater: Heater) -> float | None:
        """Merkeeffekt, eller snittet av de kjente."""
        if heater.max_power:
            return heater.max_power
        known = [h.max_power for h in self.rotation.heaters.values() if h.max_power]
        return sum(known) / len(known) if known else None

    @property
    def budget(self) -> float | None:
        """Det den største gruppen trekker med alle ovner på."""
        totals = []
        for members in self.rotation.groups.values():
            rated = [self._rated(self.rotation.heaters[e]) for e in members]
            if any(r is None for r in rated):
                return None
            totals.append(sum(rated))
        return round(max(totals)) if totals else None

    @property
    def power(self) -> float:
        """Målt effekt for alle ovner nå. Uten egen sensor: merkeeffekt når på."""
        total = 0.0
        for heater in self.rotation.heaters.values():
            if heater.power is not None:
                total += heater.power
            elif self._is_on(heater.entity_id):
                total += self._rated(heater) or 0.0
        return total

    def _is_on(self, entity_id: str) -> bool:
        state = self.rotation.hass.states.get(entity_id)
        return state is not None and state.state not in (
            "off",
            "unavailable",
            "unknown",
        )

    def _need(self) -> float:
        return float(self.rotation.option(OPT_NEED))

    def needs_heat(self, heater: Heater) -> bool:
        """Under settpunkt med minst terskelen."""
        return (
            heater.available
            and heater.deviation is not None
            and heater.deviation <= -self._need()
        )

    def satisfied(self, heater: Heater) -> bool:
        """Har nådd temperaturen, eller termostaten har slått av."""
        if heater.deviation is None:
            return False
        if heater.deviation >= 0:
            return True
        rated = self._rated(heater)
        return (
            heater.power is not None
            and rated is not None
            and heater.power < rated * IDLE_SHARE
            and heater.deviation > -self._need()
        )

    def request(self) -> None:
        """Vurder på nytt (kalles hvert minutt)."""
        r = self.rotation
        if not self.enabled or not self.possible or r.list_mode:
            return
        if self._task is not None and not self._task.done():
            return
        self._task = r.entry.async_create_task(r.hass, self._run(), f"{DOMAIN} behov")

    async def async_stop(self) -> None:
        """Vent på pågående vurdering."""
        if self._task is not None and not self._task.done():
            await self._task

    async def _run(self) -> None:
        try:
            await self._step()
        except Exception:
            _LOGGER.exception("Behovsstyringen feilet")

    async def _step(self) -> None:
        r = self.rotation
        if not r.enabled or r.rotating or r.active_blockers or r._stopping.is_set():
            return
        budget = self.budget
        if budget is None:
            return
        now = dt_util.utcnow()
        blocked = r.load.blocked_entities if r.load is not None else set()
        resting = "b" if r.active_group == "a" else "a"
        active = [
            h for h in r.heaters.values() if h.group == r.active_group and h.available
        ]
        rest = [h for h in r.heaters.values() if h.group == resting]

        # 1. Aktiv gruppe er varm, hvilende trenger varme: bytt
        recent = [t for t in (self._last_switch, r.last_rotation) if t is not None]
        if (
            active
            and all(self.satisfied(h) for h in active)
            and any(self.needs_heat(h) and h.entity_id not in blocked for h in rest)
            and all((now - t).total_seconds() >= SWITCH_MIN for t in recent)
        ):
            self._last_switch = now
            self.last_action = "switch"
            await r.async_switch_to(resting, source="demand")
            return

        # 2. Ta ut ekstra ovner ved for høy effekt eller når de er varme
        extras = [r.heaters[e] for e in r.extras if e in r.heaters]
        remove: Heater | None = None
        if extras and self.power > budget * OVER_BUDGET:
            remove = max(
                extras, key=lambda h: h.deviation if h.deviation is not None else 99
            )
        else:
            warm = [
                h
                for h in extras
                if h.deviation is not None and h.deviation >= WARM_EXTRA
            ]
            if warm:
                remove = max(warm, key=lambda h: h.deviation)
        if remove is not None:
            if await r.async_set_extra(remove.entity_id, False):
                self.last_action = "remove"
            return

        # 3. Legg til den kaldeste i hvilende gruppe hvis det er plass
        if (
            self._last_add is not None
            and (now - self._last_add).total_seconds() < ADD_EVERY
        ):
            return
        if r.load is not None and r.load.recent_switch_on(now):
            return
        candidates = sorted(
            (
                h
                for h in rest
                if h.entity_id not in r.extras
                and h.entity_id not in blocked
                and self.needs_heat(h)
            ),
            key=lambda h: h.deviation,
        )
        for heater in candidates:
            rated = self._rated(heater) or 0
            if self.power + rated <= budget:
                self._last_add = now
                if await r.async_set_extra(heater.entity_id, True):
                    self.last_action = "add"
                return
            # Den kaldeste får ikke plass: ikke hopp over den til fordel for en mindre
            return
