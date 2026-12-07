"""Varsler: logg på siden, mobiler/notify-tjenester og valgfritt skript.

Alle varsler lagres i loggen (vises på siden) uansett hvilke mottakere som er
valgt. Mottakere velges i tre lister etter laveste prioritet.
"""

from __future__ import annotations

from collections import deque
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.service import async_get_all_descriptions
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    OPT_NOTIFY_ALARM,
    OPT_NOTIFY_ALL,
    OPT_NOTIFY_KINDS,
    OPT_NOTIFY_PERSISTENT,
    OPT_NOTIFY_SCRIPT,
    OPT_NOTIFY_STICKY,
    OPT_NOTIFY_TTS,
    OPT_NOTIFY_WARNING,
    OPT_SCRIPT_ENABLED,
    OPT_SCRIPT_FIELDS,
    OPT_SCRIPT_MIN,
)

if TYPE_CHECKING:
    from .load import LoadController

_LOGGER = logging.getLogger(__name__)

PRIORITIES = ["info", "advarsel", "alarm"]
ENGLISH = {"info": "info", "advarsel": "warning", "alarm": "alarm"}
LOG_SIZE = 50
# Felt Effektstyring fyller selv når skriptet har dem
AUTO_FIELDS = {
    "message",
    "title",
    "tts_melding",
    "tts_message",
    "tag",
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


def _service_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        value = [v for v in value.replace(";", ",").split(",") if v.strip()]
    names = []
    for item in value:
        name = str(item).strip()
        if name.startswith("notify."):
            name = name.removeprefix("notify.")
        if name:
            names.append(name)
    return names


class Notifier:
    """Sender og husker varsler."""

    def __init__(self, load: LoadController) -> None:
        """Tom logg."""
        self.load = load
        self.hass = load.hass
        self.log: deque[dict[str, Any]] = deque(maxlen=LOG_SIZE)
        # Feltene hvert skript tar imot, lest fra Home Assistant
        self.script_fields: dict[str, dict[str, Any]] = {}
        self._next_id = 1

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

    # ------------------------------------------------------------------ mottakere

    def targets(self) -> dict[str, str]:
        """notify-tjeneste -> laveste prioritet den skal ha."""
        option = self.load.option
        result: dict[str, str] = {}
        for key, minimum in (
            (OPT_NOTIFY_ALARM, "alarm"),
            (OPT_NOTIFY_WARNING, "advarsel"),
            (OPT_NOTIFY_ALL, "info"),
        ):
            for name in _service_list(option(key)):
                result[name] = minimum  # lavere grense vinner (alle står sist)
        return result

    # ------------------------------------------------------------------ sending

    def send(
        self,
        title: str,
        message: str,
        priority: str | None = None,
        kind: str | None = None,
        group: str | None = None,
        resolves: bool = False,
    ) -> None:
        """Logg, send hendelse og varsle mottakerne.

        kind velger om varselet sendes ut (alt logges på siden). group knytter
        et problem og «løst»-varselet sammen: et faste varsel fjernes når
        problemet er løst.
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
        calls: list[tuple[str, str, dict[str, Any]]] = []
        kinds = self.load.option(OPT_NOTIFY_KINDS)
        wanted = kind is None or kinds is None or kind in kinds
        group = group or kind
        sticky = bool(self.load.option(OPT_NOTIFY_STICKY))
        calls += self._persistent(title, message, priority, group, resolves, wanted)
        if resolves and sticky and group:
            # Fjern et fast alarmvarsel på mobilen
            for name in self.targets():
                if name.startswith("mobile_app_") and self.hass.services.has_service(
                    "notify", name
                ):
                    calls.append(
                        (
                            "notify",
                            name,
                            {
                                "message": "clear_notification",
                                "data": {"tag": f"{DOMAIN}_{group}"},
                            },
                        )
                    )
        for name, minimum in self.targets().items() if wanted else ():
            if rank(priority) < rank(minimum):
                continue
            if not self.hass.services.has_service("notify", name):
                _LOGGER.warning("Fant ikke varslingstjenesten notify.%s", name)
                continue
            data: dict[str, Any] = {"title": title, "message": message}
            if name.startswith("mobile_app_"):
                data["data"] = self._mobile_data(priority)
                if priority == "alarm" and sticky and group:
                    # Android: blir liggende til problemet er løst
                    data["data"].update(
                        {
                            "sticky": "true",
                            "persistent": True,
                            "tag": f"{DOMAIN}_{group}",
                        }
                    )
            calls.append(("notify", name, data))
        if wanted and (script := self._script_call(title, message, priority, group)):
            calls.append(script)
        for domain, service, data in calls:
            self.load.entry.async_create_background_task(
                self.hass, self._call(domain, service, data), f"{DOMAIN} varsel"
            )
        self.load._notify()
        self.load._save()

    def _persistent(
        self,
        title: str,
        message: str,
        priority: str,
        group: str | None,
        resolves: bool,
        wanted: bool,
    ) -> list[tuple[str, str, dict[str, Any]]]:
        """Faste varsler i Home Assistant (klokka), ett per gruppe."""
        level = str(self.load.option(OPT_NOTIFY_PERSISTENT) or "off")
        if level == "off":
            return []
        notification_id = f"{DOMAIN}_{self.load.entry.entry_id}_{group or 'info'}"
        if resolves:
            return [
                (
                    "persistent_notification",
                    "dismiss",
                    {"notification_id": notification_id},
                )
            ]
        if not wanted or rank(priority) < rank(level):
            return []
        return [
            (
                "persistent_notification",
                "create",
                {
                    "notification_id": notification_id,
                    "title": f"Effektstyring: {_plain(title)}",
                    "message": message,
                },
            )
        ]

    @staticmethod
    def _mobile_data(priority: str) -> dict[str, Any]:
        """Viktighet i Home Assistant-appen (Android og iPhone)."""
        if priority == "alarm":
            return {
                "priority": "high",
                "ttl": 0,
                "push": {"interruption-level": "time-sensitive"},
                "tag": f"{DOMAIN}_alarm",
            }
        if priority == "advarsel":
            return {
                "push": {"interruption-level": "active"},
                "tag": f"{DOMAIN}_warning",
            }
        return {"push": {"interruption-level": "passive"}}

    async def async_script_fields(self, script: str) -> dict[str, Any] | None:
        """Feltene skriptet tar imot (fra Home Assistants beskrivelse)."""
        if not script.startswith("script."):
            return None
        descriptions = await async_get_all_descriptions(self.hass)
        info = descriptions.get("script", {}).get(script.removeprefix("script."))
        if info is None:
            return None
        fields = dict(info.get("fields") or {})
        self.script_fields[script] = fields
        return fields

    async def _fetch_fields(self, script: str) -> None:
        """Hent feltene i bakgrunnen. Feiler det (f.eks. en annen integrasjons
        tjenestebeskrivelse), sendes varselet uten dem og det prøves neste gang."""
        try:
            await self.async_script_fields(script)
        except Exception as err:  # noqa: BLE001 - bare et hjelpemiddel
            _LOGGER.debug("Kunne ikke lese feltene til %s: %s", script, err)

    def _script_call(
        self, title: str, message: str, priority: str, group: str | None = None
    ) -> tuple[str, str, dict[str, Any]] | None:
        option = self.load.option
        script = str(option(OPT_NOTIFY_SCRIPT) or "").strip()
        if not script.startswith("script.") or not option(OPT_SCRIPT_ENABLED):
            return None
        if rank(priority) < rank(str(option(OPT_SCRIPT_MIN))):
            return None
        if self.hass.states.get(script) is None:
            _LOGGER.warning("Fant ikke varslingsskriptet %s", script)
            return None
        spoken = f"{_plain(title)}. {message}"
        tts = priority == "alarm" and bool(option(OPT_NOTIFY_TTS))
        # Både norske og engelske feltnavn, så egne skript kan bruke det de vil
        variables = {
            "title": title,
            "message": f"{title}: {message}",
            "prioritet": priority,
            "priority": ENGLISH[priority],
            "tts_melding": spoken,
            "tts_message": spoken,
            "varsle_tts": tts,
            "tts": tts,
            "tag": f"{DOMAIN}_{group or 'info'}",
        }
        fields = self.script_fields.get(script)
        if fields is None:
            # Feltene er ikke lest ennå: hent dem til neste gang
            self.load.entry.async_create_background_task(
                self.hass, self._fetch_fields(script), f"{DOMAIN} skriptfelt"
            )
        chosen = (option(OPT_SCRIPT_FIELDS) or {}).get(priority) or {}
        if fields:
            # Bare det skriptet tar imot: automatiske felt, så valgene per nivå
            variables = {
                k: v
                for k, v in variables.items()
                if k in fields and (k in AUTO_FIELDS or k not in chosen)
            }
            variables.update({k: v for k, v in chosen.items() if k in fields})
        else:
            variables.update(chosen)
        return "script", "turn_on", {"entity_id": script, "variables": variables}

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except Exception as err:  # noqa: BLE001 - varsling skal aldri stoppe styringen
            _LOGGER.warning("Varsling via %s.%s feilet: %s", domain, service, err)


def notify_services(hass: Any) -> list[str]:
    """Tilgjengelige notify-tjenester (uten de generelle)."""
    services = hass.services.async_services().get("notify", {})
    return sorted(
        name
        for name in services
        if name not in ("send_message", "persistent_notification", "notify")
    )
