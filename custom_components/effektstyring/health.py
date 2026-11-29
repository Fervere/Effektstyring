"""Sensoralarm: hvilke valgte sensorer og enheter som mangler, og hva det betyr."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    from .load import LoadController

GRACE_METER = 30  # s for strøm- og effektmåleren
GRACE_OTHER = 300  # s for alt annet (oppstart, korte brudd)


@dataclass
class Source:
    """En overvåket kilde."""

    entity_id: str
    role: str
    consequence: str
    meter: bool = False


@dataclass
class Missing:
    """En kilde som mangler."""

    entity_id: str
    role: str
    consequence: str
    since: datetime


class SensorHealth:
    """Holder oversikt over manglende kilder."""

    def __init__(self, load: LoadController) -> None:
        """Knytt til laststyringen."""
        self.load = load
        self._since: dict[str, datetime] = {}
        self.active: dict[str, Missing] = {}
        self._started = dt_util.utcnow()

    def sources(self) -> list[Source]:
        """Alt som er valgt i oppsettet, med konsekvens hvis det faller ut."""
        load = self.load
        rot = load.rotation
        both = load.current_source and rot.house_source
        items: list[Source] = []

        def add(entity_id: str | None, role: str, consequence: str, meter=False):
            if entity_id:
                items.append(Source(entity_id, role, consequence, meter))

        add(
            load.current_source,
            "Strøm (A)",
            "Bruker effekt ÷ spenning mot sikringen."
            if both
            else "Ingen måling: billadingen stoppes.",
            meter=True,
        )
        add(
            rot.house_source,
            "Husets effekt",
            "Bruker strøm × spenning. Timesforbruk, timesgrense og kapasitetsledd stopper."
            if both
            else "Ingen måling: billadingen stoppes.",
            meter=True,
        )
        add(load.voltage_source, "Spenning", "Regner med 230 V.")
        add(
            load.charger_power_source,
            "Laderens effekt",
            "Bilens effekt regnes som 0: bilen kan bli strupet mer enn nødvendig.",
        )
        add(
            load.charger_status,
            "Laderstatus",
            "Ser ikke om bilen er koblet til. Ladingen kan gå ned, men startes eller økes ikke.",
        )
        add(
            load.soc_source,
            "Batterinivå",
            "«Lad til» og «Klar til avreise» virker ikke. Smart venter på billige timer.",
        )
        add(load.workday_source, "Arbeidsdag", "Alle dager regnes som arbeidsdager.")
        add(load.price_source, "Strømpris", "Ladekostnaden vises ikke.")
        add(load.cap_source, "Ekstra ladetak", "Billadingen er stoppet.")
        water = load.water
        add(water.entity_id, "Bereder", "Berederen kan ikke styres.")
        add(
            water.power_source,
            "Berederens effekt",
            "Ser ikke termostaten: venter opptil 1 time før av, og bruker lært effekt.",
        )
        add(
            water.temp_source,
            "Vanntemperatur",
            "Berederen styres etter driftstimer i stedet for temperatur.",
        )
        add(
            load.comfort.entity,
            "Varmepumpe",
            "Komfortplan og nattsenk venter til den er tilbake.",
        )
        for heater in rot.heaters.values():
            add(
                heater.entity_id,
                "Ovn",
                "Ovnen kan ikke styres og hoppes over i rotasjonen.",
            )
            add(
                heater.power_source,
                "Ovnens effekt",
                "Behovsstyringen regner med lært effekt for ovnen.",
            )
        for group, sources in rot.power_sources.items():
            if any(s == h.power_source for h in rot.heaters.values() for s in sources):
                continue
            for entity_id in sources:
                add(
                    entity_id,
                    f"Effekt gruppe {group.upper()}",
                    "Gruppens effekt og energi mangler.",
                )
        return items

    def _missing(self, entity_id: str) -> bool:
        state = self.load.hass.states.get(entity_id)
        return state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    def check(self, now: datetime | None = None) -> tuple[list[Missing], list[str]]:
        """Oppdater. Returnerer (nye alarmer, kilder som er tilbake)."""
        now = now or dt_util.utcnow()
        new: list[Missing] = []
        seen: set[str] = set()
        for source in self.sources():
            if source.entity_id in seen:
                continue
            seen.add(source.entity_id)
            if not self._missing(source.entity_id):
                self._since.pop(source.entity_id, None)
                continue
            since = self._since.setdefault(source.entity_id, now)
            grace = GRACE_METER if source.meter else GRACE_OTHER
            # Etter oppstart får alt litt tid til å laste
            start = max(since, self._started)
            if (
                now - start
            ).total_seconds() >= grace and source.entity_id not in self.active:
                missing = Missing(
                    source.entity_id, source.role, source.consequence, since
                )
                self.active[source.entity_id] = missing
                new.append(missing)
        back = [e for e in self.active if e not in self._since or e not in seen]
        for entity_id in back:
            self.active.pop(entity_id, None)
        return new, back

    def as_list(self) -> list[dict[str, Any]]:
        """For entiteter og siden."""
        return [
            {
                "entity_id": m.entity_id,
                "role": m.role,
                "consequence": m.consequence,
                "since": m.since.isoformat(),
            }
            for m in self.active.values()
        ]
