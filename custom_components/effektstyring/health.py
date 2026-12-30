"""Sensoralarm: hvilke valgte sensorer og enheter som mangler, og hva det betyr."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util

from .const import OPT_STALE_CHECK
from .notify import tts_fire_sensors, tts_watch_on

if TYPE_CHECKING:
    from .load import LoadController

GRACE_METER = 30  # s for strøm- og effektmåleren
GRACE_OTHER = 300  # s for alt annet (oppstart, korte brudd)
STALE_AFTER = 6 * 3600  # s uten en eneste melding fra sensoren


@dataclass
class Source:
    """En overvåket kilde."""

    entity_id: str
    role: str
    consequence: str
    meter: bool = False
    stale: bool = False  # skal melde jevnlig (temperatur, effekt)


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

        def add(
            entity_id: str | None,
            role: str,
            consequence: str,
            meter: bool = False,
            stale: bool = False,
        ) -> None:
            if entity_id:
                items.append(Source(entity_id, role, consequence, meter, stale))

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
            stale=True,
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
            stale=True,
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
                "Ovnen kan ikke styres og hoppes over i listen.",
            )
            add(
                heater.power_source,
                "Ovnens effekt",
                "Listen regner med merkeeffekten for ovnen.",
                stale=True,
            )
            add(
                heater.temp_sensor,
                "Temperatursensor",
                "Ovnen styres etter termostatens egen temperatur.",
                stale=True,
            )
            for opening in heater.openings:
                add(
                    opening,
                    "Dør eller vindu",
                    "Åpen dør ved denne ovnen merkes ikke.",
                )
        # Røykvarslere som overvåkes av både brannalarmen og enhetsvakten i TTS-soner
        # meldes derfra: unngå gjentatt sensoralarm her, mens strømkuttet fortsatt gjelder.
        tts_smoke = (
            set(tts_fire_sensors(self.load.hass))
            if tts_watch_on(self.load.hass)
            else set()
        )
        for smoke in rot.smoke_sensors:
            if smoke in tts_smoke:
                continue
            add(
                smoke,
                "Røykvarsler",
                "Røykvarsleren mangler kontakt: automatisk strømkutt ved røyk virker ikke.",
            )
        vent = rot.ventilation
        if vent.configured:
            add(
                vent.fan,
                "Ventilasjonens viftetrinn",
                "Bortemodus for ventilasjonen virker ikke.",
            )
            add(
                vent.power_source,
                "Ventilasjonens effekt",
                "Forbruket til ventilasjonen telles ikke.",
                stale=True,
            )
            add(vent.heater, "Ettervarmeren", "Ser ikke når ettervarmeren går.")
        for entity_id, source in rot.floors.items():
            add(entity_id, "Gulvvarme", "Ferien og vekslingen kan ikke styre den.")
            add(
                source,
                "Gulvvarmens effekt",
                "Ser ikke når gulvvarmen varmer: vekslingen stopper.",
                stale=True,
            )
        return items

    def _missing(self, entity_id: str) -> bool:
        state = self.load.hass.states.get(entity_id)
        return state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    def _stale(self, entity_id: str, now: datetime) -> datetime | None:
        """Når sensoren sist meldte noe, hvis det er over STALE_AFTER siden."""
        state = self.load.hass.states.get(entity_id)
        if state is None:
            return None
        last = getattr(state, "last_reported", None) or state.last_updated
        if (now - last).total_seconds() >= STALE_AFTER:
            return last
        return None

    def check(self, now: datetime | None = None) -> tuple[list[Missing], list[str]]:
        """Oppdater. Returnerer (nye alarmer, kilder som er tilbake)."""
        now = now or dt_util.utcnow()
        new: list[Missing] = []
        seen: set[str] = set()
        stale_on = bool(self.load.option(OPT_STALE_CHECK))
        for source in self.sources():
            if source.entity_id in seen:
                continue
            seen.add(source.entity_id)
            quiet = None
            if not self._missing(source.entity_id):
                quiet = (
                    self._stale(source.entity_id, now)
                    if stale_on and source.stale
                    else None
                )
                if quiet is None:
                    self._since.pop(source.entity_id, None)
                    continue
                # Har ikke meldt noe på lenge: regnes som borte fra sist den svarte
                self._since[source.entity_id] = quiet
            since = self._since.setdefault(source.entity_id, now)
            grace = GRACE_METER if source.meter else GRACE_OTHER
            # Etter oppstart får alt litt tid til å laste (også stale-sjekk)
            start = max(since, self._started)
            if (
                now - start
            ).total_seconds() >= grace and source.entity_id not in self.active:
                role = (
                    source.role
                    if quiet is None
                    else f"{source.role}, har ikke svart siden "
                    f"{dt_util.as_local(quiet).strftime('%d.%m %H:%M')}"
                )
                missing = Missing(source.entity_id, role, source.consequence, since)
                self.active[source.entity_id] = missing
                new.append(missing)
        # Fjernet fra oppsettet (eller overvåkes nå av TTS-soner): rydd uten «tilbake»-varsel
        removed = [e for e in self.active if e not in seen]
        for entity_id in removed:
            self.active.pop(entity_id, None)
            self._since.pop(entity_id, None)
        back = [e for e in self.active if e not in self._since]
        for entity_id in back:
            self.active.pop(entity_id, None)
        return new, back

    def as_store(self) -> dict[str, dict[str, str]]:
        """Til lagring, så varsler og siden-tid overlever omstart."""
        return {
            entity_id: {
                "role": m.role,
                "consequence": m.consequence,
                "since": m.since.isoformat(),
            }
            for entity_id, m in self.active.items()
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        """Gjenopprett manglende kilder etter omstart."""
        self.active.clear()
        self._since.clear()
        for entity_id, item in (data or {}).items():
            if not isinstance(item, dict):
                continue
            since = dt_util.parse_datetime(str(item.get("since") or ""))
            if since is None:
                continue
            utc_since = dt_util.as_utc(since)
            self.active[entity_id] = Missing(
                entity_id,
                str(item.get("role") or ""),
                str(item.get("consequence") or ""),
                utc_since,
            )
            self._since[entity_id] = utc_since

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
