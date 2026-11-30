"""Ovnene i én liste: de med størst avvik under settpunktet slås på først.

Antall ovner som er på begrenses av en effektgrense (W). Hver ovn regnes med
merkeeffekten (lært fra effektsensoren), så grensen holder også når alle
termostatene slår inn samtidig.

Bytte:
- «setpoint»: en ovn står på til den har nådd settpunktet, så får den neste
  plassen.
- «deviation»: i tillegg byttes en ovn ut hvis en annen har minst
  «list_swap_diff» grader mer avvik.

Hver ovn kan også settes til «alltid på» eller «alltid av». De holdes slik, og
en ovn som alltid er på teller med i effektgrensen.

Minste tid på og av skåner releer og termostater. Laststyringen og
sikringsvernet ligger over dette og kan koble ut alt.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import TYPE_CHECKING

from homeassistant.const import SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    OPT_LIST_BUDGET,
    OPT_LIST_SWAP,
    OPT_LIST_SWAP_DIFF,
    OPT_NEED,
)

if TYPE_CHECKING:
    from .controller import Heater, RotationController

_LOGGER = logging.getLogger(__name__)

MIN_ON = 300  # s minst på før den kan slås av for en annen
MIN_OFF = 300  # s minst av før den slås på igjen
ADD_EVERY = 60  # s mellom hver ovn som slås på
WARM_ABOVE = 0.2  # ° over settpunkt: ferdig


class HeaterList:
    """Styrer ovnene som én liste etter avvik."""

    def __init__(self, rotation: RotationController) -> None:
        """Knytt til rotasjonen."""
        self.rotation = rotation
        self.last_action: str | None = None
        self._changed: dict[str, datetime] = {}
        self._last_add: datetime | None = None
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ verdier

    @property
    def budget(self) -> float:
        """Effektgrensen for ovnene (W)."""
        return float(self.rotation.option(OPT_LIST_BUDGET))

    def rated(self, heater: Heater) -> float:
        """Merkeeffekt, ellers snittet av de kjente, ellers 1000 W."""
        if heater.max_power:
            return heater.max_power
        known = [h.max_power for h in self.rotation.heaters.values() if h.max_power]
        return sum(known) / len(known) if known else 1000.0

    def is_on(self, entity_id: str) -> bool:
        """Står på (alt annet enn av)."""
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
        """Merkeeffekten til ovnene som er på."""
        return sum(self.rated(self.rotation.heaters[e]) for e in self.on)

    def ranked(self) -> list[Heater]:
        """Alle ovner, størst avvik under settpunkt først."""
        return sorted(
            self.rotation.heaters.values(),
            key=lambda h: h.deviation if h.deviation is not None else 99,
        )

    def _since(self, entity_id: str, now: datetime) -> float:
        changed = self._changed.get(entity_id)
        return (now - changed).total_seconds() if changed else 1e9

    def needs_heat(self, heater: Heater) -> bool:
        """Under settpunkt med minst terskelen."""
        need = float(self.rotation.option(OPT_NEED))
        return (
            heater.mode == "auto"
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
        if not r.enabled:
            return
        if self._task is not None and not self._task.done():
            return
        self._task = r.entry.async_create_task(r.hass, self._run(), f"{DOMAIN} liste")

    async def async_stop(self) -> None:
        """Vent på pågående vurdering."""
        if self._task is not None and not self._task.done():
            await self._task

    async def _run(self) -> None:
        try:
            await self.step()
        except Exception:
            _LOGGER.exception("Listestyringen av ovnene feilet")

    async def step(self) -> None:
        """Ett steg: ta ut ferdige, hold grensen, bytt, legg til én."""
        r = self.rotation
        if not r.enabled or r._lock.locked() or r._stopping.is_set():
            return
        now = dt_util.utcnow()
        blocked = r.load.blocked_entities if r.load is not None else set()
        budget = self.budget
        heaters = r.heaters
        on = [heaters[e] for e in self.on if e not in blocked]

        # 0. Faste ovner: alltid av slås av, alltid på slås på
        wrong_off = [h.entity_id for h in on if h.mode == "off"]
        if wrong_off:
            await self._set(wrong_off, False, now, "alltid av")
            return
        wrong_on = [
            h.entity_id
            for h in heaters.values()
            if h.mode == "on"
            and h.available
            and h.entity_id not in blocked
            and not self.is_on(h.entity_id)
        ]
        if wrong_on:
            await self._set(wrong_on, True, now, "alltid på")
            return
        fixed = [h for h in on if h.mode == "on"]
        on = [h for h in on if h.mode == "auto"]

        # 1. Ferdige ovner av (har nådd settpunktet)
        done = [
            h
            for h in on
            if h.deviation is not None
            and h.deviation >= WARM_ABOVE
            and self._since(h.entity_id, now) >= MIN_ON
        ]
        # 2. Over grensen: de varmeste av først, uansett minste tid
        rest = [h for h in on if h not in done]
        used = sum(self.rated(h) for h in rest) + sum(self.rated(h) for h in fixed)
        for heater in sorted(
            rest, key=lambda h: h.deviation if h.deviation is not None else 99
        )[::-1]:
            if used <= budget:
                break
            done.append(heater)
            used -= self.rated(heater)
        if done:
            reached = [h.entity_id for h in done if (h.deviation or 0) >= WARM_ABOVE]
            if reached:
                await self._set(reached, False, now, "nådd settpunktet")
            over = [h.entity_id for h in done if h.entity_id not in reached]
            if over:
                await self._set(over, False, now, "over effektgrensen")
            self.last_action = "off"
            return

        candidates = [
            h
            for h in self.ranked()
            if h.entity_id not in blocked
            and not self.is_on(h.entity_id)
            and self.needs_heat(h)
            and self._since(h.entity_id, now) >= MIN_OFF
        ]
        if not candidates:
            return
        coldest = candidates[0]
        rated = self.rated(coldest)

        # 3. Plass: slå på den kaldeste (én om gangen, myk innkobling)
        if used + rated <= budget:
            if (
                self._last_add is not None
                and (now - self._last_add).total_seconds() < ADD_EVERY
            ):
                return
            if r.load is not None and r.load.recent_switch_on(now):
                return
            self._last_add = now
            await self._set([coldest.entity_id], True, now)
            self.last_action = "on"
            return

        # 4. Ikke plass: bytt ut en varmere hvis avviket er stort nok
        if self.rotation.option(OPT_LIST_SWAP) != "deviation":
            return
        diff = float(self.rotation.option(OPT_LIST_SWAP_DIFF))
        warmest = max(
            (h for h in rest if self._since(h.entity_id, now) >= MIN_ON),
            key=lambda h: h.deviation if h.deviation is not None else 99,
            default=None,
        )
        if (
            warmest is not None
            and coldest.deviation is not None
            and (warmest.deviation if warmest.deviation is not None else 99)
            - coldest.deviation
            >= diff
            and used - self.rated(warmest) + rated <= budget
        ):
            # Den kaldeste slås på i neste steg
            await self._set(
                [warmest.entity_id],
                False,
                now,
                f"byttet med {r.load.name(coldest.entity_id) if r.load else coldest.entity_id}",
            )
            self.last_action = "swap"

    async def _set(
        self, entity_ids: list[str], on: bool, now: datetime, reason: str = ""
    ) -> None:
        r = self.rotation
        service = SERVICE_TURN_ON if on else SERVICE_TURN_OFF
        async with r._lock:
            failed = await r.async_command(entity_ids, service)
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
