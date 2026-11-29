"""Varsler: logg på siden, mobiler/notify-tjenester og valgfritt skript.

Alle varsler lagres i loggen (vises på siden) uansett hvilke mottakere som er
valgt. Mottakere velges i tre lister etter laveste prioritet.
"""

from __future__ import annotations

from collections import deque
import logging
import re
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    OPT_NOTIFY,
    OPT_NOTIFY_ALARM,
    OPT_NOTIFY_ALL,
    OPT_NOTIFY_SCRIPT,
    OPT_NOTIFY_TTS,
    OPT_NOTIFY_WARNING,
    OPT_SCRIPT_ENABLED,
    OPT_SCRIPT_MIN,
)

if TYPE_CHECKING:
    from .load import LoadController

_LOGGER = logging.getLogger(__name__)

PRIORITIES = ["info", "advarsel", "alarm"]
ENGLISH = {"info": "info", "advarsel": "warning", "alarm": "alarm"}
LOG_SIZE = 50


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
        # Overgang fra eldre versjon: én tekstverdi
        if not result:
            for name in _service_list(option(OPT_NOTIFY)):
                result[name] = "info"
        return result

    # ------------------------------------------------------------------ sending

    def send(self, title: str, message: str, priority: str | None = None) -> None:
        """Logg, send hendelse og varsle mottakerne."""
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
        for name, minimum in self.targets().items():
            if rank(priority) < rank(minimum):
                continue
            if not self.hass.services.has_service("notify", name):
                _LOGGER.warning("Fant ikke varslingstjenesten notify.%s", name)
                continue
            data: dict[str, Any] = {"title": title, "message": message}
            if name.startswith("mobile_app_"):
                data["data"] = self._mobile_data(priority)
            calls.append(("notify", name, data))
        if script := self._script_call(title, message, priority):
            calls.append(script)
        for domain, service, data in calls:
            self.load.entry.async_create_background_task(
                self.hass, self._call(domain, service, data), f"{DOMAIN} varsel"
            )
        self.load._notify()
        self.load._save()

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

    def _script_call(
        self, title: str, message: str, priority: str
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
        }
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
