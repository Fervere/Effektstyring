"""Varsler: logg på siden og utsending med TTS-soner (tts_soner.varsle).

Alle varsler lagres i loggen (vises på siden) uansett hva som er valgt. Push,
høyttalere, nattkø, alarmer som må kvitteres og varselloggen tas av TTS-soner.
"""

from __future__ import annotations

from collections import deque
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    NOTIFY_PRIORITIES,
    NOTIFY_RECEIVERS,
    OPT_NOTIFY_ACK,
    OPT_NOTIFY_ALARM_SPEAKERS,
    OPT_NOTIFY_AUTO_ACK,
    OPT_NOTIFY_BUTTON,
    OPT_NOTIFY_ENABLED,
    OPT_NOTIFY_IGNORE_SLEEP,
    OPT_NOTIFY_KINDS,
    OPT_NOTIFY_LINK,
    OPT_NOTIFY_MAX,
    OPT_NOTIFY_MIN,
    OPT_NOTIFY_REPEAT,
    OPT_NOTIFY_SAVE,
    OPT_NOTIFY_SPEAKERS,
    OPT_NOTIFY_SUBTITLE,
    PANEL_URL,
    TTS_DOMAIN,
)

if TYPE_CHECKING:
    from .load import LoadController

_LOGGER = logging.getLogger(__name__)

PRIORITIES = NOTIFY_PRIORITIES
LOG_SIZE = 50
SPEAK_MAX = 160  # tegn som leses opp; lengre meldinger: bare tittelen
PAGE = f"/{PANEL_URL}"
# Undertittel i push etter hva som har skjedd
KIND_NAMES = {
    "tier": "Kapasitetstrinn",
    "shed": "Utkobling",
    "fuse": "Sikring",
    "meter": "Måling",
    "sensor": "Sensorer",
    "charger": "Lader",
    "comfort": "Komfort",
    "week": "Ukesoppsummering",
    "month": "Månedsoppsummering",
    "door": "Dør og vindu",
    "setpoint": "Temperatur endret",
    "noheat": "Varmepumpe",
}


def rank(priority: str) -> int:
    """info < advarsel < alarm."""
    return PRIORITIES.index(priority) if priority in PRIORITIES else 0


def priority_of(title: str) -> str:
    """Prioritet ut fra hva som har skjedd."""
    if title.startswith("🚨") or "uten måling" in title:
        return "alarm"
    if title.startswith(("⚠️", "🔥", "📈")):
        return "advarsel"
    return "info"


def _plain(text: str) -> str:
    """Uten emoji først, til høyttalere."""
    return re.sub(r"^[^\wÆØÅæøå]+", "", text).strip()


def receiver_list(value: Any) -> list[str]:
    """Mottakere som `mobile_app_x` (uten «notify.» foran)."""
    if not value:
        return []
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    names: list[str] = []
    for item in value:
        name = str(item).strip().removeprefix("notify.")
        if name and name not in names:
            names.append(name)
    return names


def receiver_name(receiver: str) -> str:
    """`mobile_app_kjell_vegar_mobil` -> `Kjell vegar mobil` (som i TTS-soner)."""
    name = receiver.removeprefix("mobile_app_").replace("_", " ").strip()
    return name[:1].upper() + name[1:] if name else receiver


def _tts_entry(hass: HomeAssistant) -> Any:
    for entry in hass.config_entries.async_entries(TTS_DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry
    return None


def tts_available(hass: HomeAssistant) -> bool:
    """TTS-soner er satt opp og har handlingen varsle."""
    return hass.services.has_service(TTS_DOMAIN, "varsle")


def _tts_options(hass: HomeAssistant) -> dict[str, Any]:
    entry = _tts_entry(hass)
    return {} if entry is None else {**entry.data, **entry.options}


def tts_fire_sensors(hass: HomeAssistant) -> list[str]:
    """Røykvarslerne TTS-soner gir brannalarm for (tom: TTS-soner har ingen brannalarm)."""
    return [str(e) for e in (_tts_options(hass).get("brann_sensorer") or [])]


def tts_watch_on(hass: HomeAssistant) -> bool:
    """Enhetsvakten i TTS-soner er på og melder sikkerhetsutstyr som mister kontakten."""
    return bool(_tts_options(hass).get("ev_pa"))


def tts_receivers(hass: HomeAssistant) -> list[str]:
    """Push-mottakerne som er satt opp i TTS-soner."""
    entry = _tts_entry(hass)
    if entry is None:
        return []
    return receiver_list({**entry.data, **entry.options}.get("mottakere"))


def alarm_id(group: str) -> str:
    """Samme problem har samme alarm i TTS-soner (erstattes og kvitteres samlet)."""
    return f"{DOMAIN}_{group}"


class Notifier:
    """Sender og husker varsler."""

    def __init__(self, load: LoadController) -> None:
        """Tom logg."""
        self.load = load
        self.hass = load.hass
        self.log: deque[dict[str, Any]] = deque(maxlen=LOG_SIZE)
        self._next_id = 1
        self._missing_warned = False

    # ------------------------------------------------------------------ lagring

    def as_list(self) -> list[dict[str, Any]]:
        """Nyeste først."""
        return list(reversed(self.log))

    def restore(self, items: list[dict[str, Any]]) -> None:
        """Gjenopprett (lagret nyeste først)."""
        self.log.clear()
        for item in reversed(items or []):
            self.log.append(item)
        self._next_id = max((int(i.get("id", 0)) for i in self.log), default=0) + 1

    def as_store(self) -> list[dict[str, Any]]:
        """For lagring."""
        return self.as_list()

    @property
    def unread(self) -> int:
        """Antall uleste."""
        return sum(1 for item in self.log if not item.get("read"))

    @property
    def latest(self) -> dict[str, Any] | None:
        """Siste varsel."""
        return self.log[-1] if self.log else None

    def mark_read(self) -> None:
        """Merk alle som lest."""
        for item in self.log:
            item["read"] = True

    # ------------------------------------------------------------------ valg

    def _levels(self, key: str) -> list[str]:
        value = self.load.option(key)
        return [p for p in (value or []) if p in PRIORITIES]

    def receivers(self, priority: str) -> list[str]:
        """Push-mottakere for prioriteten."""
        return receiver_list(self.load.option(NOTIFY_RECEIVERS[priority]))

    @staticmethod
    def _minutes(value: Any) -> float | None:
        if value in (None, ""):
            return None
        try:
            return max(float(value), 0.0)
        except TypeError, ValueError:
            return None

    # ------------------------------------------------------------------ sending

    def send(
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
        """Logg, send hendelse og varsle med TTS-soner.

        kind velger om varselet sendes ut (alt logges på siden). group knytter
        et problem og «løst»-varselet sammen: samme tag i push, og en alarm som
        må kvitteres, kvitteres når problemet er løst. speak=False: bare push,
        ingen høyttaler. quiet=True: bare på siden (TTS-soner sier fra selv).
        spoken: kort, fast tekst til høyttalerne i stedet for tittelen. Uten den
        sier høyttalerne bare tittelen; meldingen med tall står på telefonen.
        buttons: egne knapper på telefonen, foran «Åpne Effektstyring».
        receivers: andre mottakere enn de som er valgt for prioriteten.
        """
        priority = priority or priority_of(title)
        entry = {
            "id": self._next_id,
            "time": dt_util.utcnow().isoformat(),
            "priority": priority,
            "title": title,
            "message": message,
            "read": False,
        }
        self._next_id += 1
        self.log.append(entry)
        self.load._event(
            "notification", title=title, message=message, priority=priority
        )
        option = self.load.option
        kinds = option(OPT_NOTIFY_KINDS)
        wanted = kind is None or kinds is None or kind in kinds
        group = group or kind
        calls: list[tuple[str, dict[str, Any]]] = []
        if option(OPT_NOTIFY_ENABLED) and not quiet:
            if resolves and group and option(OPT_NOTIFY_AUTO_ACK):
                calls.append(("kvitter", {"alarm_id": alarm_id(group)}))
            if wanted and rank(priority) >= rank(str(option(OPT_NOTIFY_MIN))):
                calls.append(
                    (
                        "varsle",
                        self.varsle_data(
                            title,
                            message,
                            priority,
                            kind,
                            group,
                            speak,
                            spoken,
                            buttons,
                            receivers,
                        ),
                    )
                )
        if calls:
            if tts_available(self.hass):
                self._missing_warned = False
                self.load.entry.async_create_background_task(
                    self.hass, self._run(calls), f"{DOMAIN} varsel"
                )
            elif not self._missing_warned:
                self._missing_warned = True
                _LOGGER.warning(
                    "TTS-soner er ikke satt opp: varsler vises bare på siden"
                )
        self.load._notify()
        self.load._save()

    def varsle_data(
        self,
        title: str,
        message: str,
        priority: str,
        kind: str | None = None,
        group: str | None = None,
        speak: bool = True,
        spoken: str | None = None,
        buttons: list[dict[str, str]] | None = None,
        receivers: Any = None,
    ) -> dict[str, Any]:
        """Feltene til tts_soner.varsle etter valgene for prioriteten."""
        option = self.load.option
        receivers = receiver_list(receivers) or self.receivers(priority)
        if not spoken:
            # Høyttalerne sier bare tittelen: tall og detaljer står på telefonen
            spoken = _plain(title)
        if len(spoken) > SPEAK_MAX:
            spoken = spoken[:SPEAK_MAX]
        data: dict[str, Any] = {
            "message": message or title,
            "tittel": title,
            "prioritet": priority,
            "varsle_tts": speak and priority in self._levels(OPT_NOTIFY_SPEAKERS),
            "tts_melding": spoken,
            "ignorer_sovn": priority in self._levels(OPT_NOTIFY_IGNORE_SLEEP),
            "push": bool(receivers),
            "mottakere": receivers,
            "lagre": priority in self._levels(OPT_NOTIFY_SAVE),
        }
        if group:
            # Samme tag: «løst» erstatter problemet på mobilen
            data["tag"] = f"{DOMAIN}_{group}"
        if option(OPT_NOTIFY_SUBTITLE):
            name = KIND_NAMES.get(kind or "")
            data["undertittel"] = f"Effektstyring · {name}" if name else "Effektstyring"
        if option(OPT_NOTIFY_LINK):
            data["url"] = PAGE
        keys: list[dict[str, str]] = [*(buttons or [])]
        if option(OPT_NOTIFY_BUTTON):
            keys.append({"tittel": "Åpne Effektstyring", "uri": PAGE})
        if keys:
            data["knapper"] = keys
        if priority in self._levels(OPT_NOTIFY_ACK):
            data["kvittering"] = True
            if group:
                data["alarm_id"] = alarm_id(group)
            if (repeat := self._minutes(option(OPT_NOTIFY_REPEAT))) is not None:
                data["gjenta_hvert"] = repeat
            if (longest := self._minutes(option(OPT_NOTIFY_MAX))) is not None:
                data["maks_varighet"] = longest
        if not speak and tts_fire_sensors(self.hass):
            # TTS-soner 0.17 og nyere (har brannalarm): ingen høyttaler, heller ikke ekstra
            data["tale"] = False
        speakers = str(option(OPT_NOTIFY_ALARM_SPEAKERS) or "standard")
        if priority == "alarm" and speakers != "standard":
            data["alarm_hoyttalere"] = speakers
        return data

    async def _run(self, calls: list[tuple[str, dict[str, Any]]]) -> None:
        """Etter hverandre: kvitter først, så kommer «løst» med samme tag."""
        for service, data in calls:
            try:
                await self.hass.services.async_call(
                    TTS_DOMAIN, service, data, blocking=True
                )
            except Exception as err:  # noqa: BLE001 - varsling skal aldri stoppe styringen
                _LOGGER.warning(
                    "Varsling via %s.%s feilet: %s", TTS_DOMAIN, service, err
                )
