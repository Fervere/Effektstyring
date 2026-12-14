"""Ukestatistikk og oppsummering."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

STRUGGLE_DEVIATION = -1.0  # minst 1° under settpunkt ...
STRUGGLE_SHARE = 0.8  # ... mens ovnen trekker minst 80 % av merkeeffekten
STRUGGLE_FLAG_HOURS = 3.0  # flagges i oppsummeringen over dette per uke
SWITCH_FLAG_DAY = 12  # slått på flere ganger enn dette i ett døgn: flagges


def week_key(now: datetime) -> str:
    """ISO-uke i lokal tid, f.eks. «2026-W48»."""
    year, week, _ = dt_util.as_local(now).isocalendar()
    return f"{year}-W{week:02d}"


class WeekStats:
    """Tellere for inneværende og forrige uke."""

    def __init__(self) -> None:
        """Tomme tellere."""
        self.week: str | None = None
        self.current: dict[str, Any] = self._empty()
        self.previous: dict[str, Any] | None = None

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "sheds": 0,
            "emergencies": 0,
            "fuse_over": 0,  # ganger over sikringen
            "fuse_over_s": 0,  # sekunder over sikringen til sammen
            "fuse_over_max_a": 0.0,  # høyeste strøm over sikringen
            "fuse_over_longest_s": 0,  # lengste periode over sikringen
            "car_kwh": 0.0,
            "water_hours": 0.0,
            "peak_hour_kwh": 0.0,
            "tier_changes": 0,
            "struggle_hours": {},
            "heater_on": {},  # ganger slått på i uka per ovn
            "heater_max_day": {},  # flest ganger i ett døgn per ovn
            "extra_on": 0,  # ganger styringen slo på en ekstra ovn / fra listen
        }

    def roll(self, now: datetime) -> bool:
        """Ny uke? Returnerer sann når forrige uke ble avsluttet."""
        key = week_key(now)
        if self.week is None:
            self.week = key
            return False
        if key != self.week:
            self.previous = {**self.current, "week": self.week}
            self.current = self._empty()
            self.week = key
            return True
        return False

    def add(self, key: str, value: float = 1) -> None:
        """Legg til i en teller."""
        self.current[key] = round(self.current.get(key, 0) + value, 4)

    def peak(self, kwh: float) -> None:
        """Høyeste time i uka."""
        self.current["peak_hour_kwh"] = round(
            max(self.current.get("peak_hour_kwh", 0.0), kwh), 3
        )

    def heater_day(self, heater: str, on: int, extra: int) -> None:
        """Ett døgn med av/på for en ovn."""
        totals = self.current.setdefault("heater_on", {})
        totals[heater] = totals.get(heater, 0) + on
        most = self.current.setdefault("heater_max_day", {})
        most[heater] = max(most.get(heater, 0), on)
        self.current["extra_on"] = self.current.get("extra_on", 0) + extra

    def switching(self, data: dict[str, Any] | None = None) -> list[str]:
        """Ovner som slås av og på for ofte."""
        most = (data or self.current).get("heater_max_day", {})
        return sorted(h for h, v in most.items() if v > SWITCH_FLAG_DAY)

    def struggle(self, heater: str, seconds: float) -> None:
        """Ovn som varmer for fullt uten å nå settpunktet."""
        hours = self.current.setdefault("struggle_hours", {})
        hours[heater] = round(hours.get(heater, 0.0) + seconds / 3600, 3)

    def struggling(self, data: dict[str, Any] | None = None) -> list[str]:
        """Ovner over grensen for uka."""
        hours = (data or self.current).get("struggle_hours", {})
        return sorted(h for h, v in hours.items() if v >= STRUGGLE_FLAG_HOURS)

    def as_dict(self) -> dict[str, Any]:
        """Lagring."""
        return {"week": self.week, "current": self.current, "previous": self.previous}

    def restore(self, data: dict[str, Any]) -> None:
        """Gjenopprett."""
        self.week = data.get("week")
        self.current = {**self._empty(), **(data.get("current") or {})}
        self.previous = data.get("previous")


def _duration(seconds: float) -> str:
    """«45 s» eller «3 min 20 s»."""
    seconds = round(seconds or 0)
    if seconds < 60:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def summary_text(
    data: dict[str, Any], tier_label: str | None, names: dict[str, str]
) -> str:
    """Kort ukesoppsummering for varsel."""
    lines = [
        f"Høyeste time: {data.get('peak_hour_kwh', 0):.2f} kWh",
    ]
    if tier_label:
        lines.append(f"Kapasitetstrinn nå: {tier_label}")
    lines.append(
        f"Laststyring: {data.get('sheds', 0)} utkoblinger, "
        f"{data.get('emergencies', 0)} nødstopp"
    )
    if data.get("fuse_over"):
        lines.append(
            f"Over sikringen: {data['fuse_over']} ganger, til sammen "
            f"{_duration(data.get('fuse_over_s', 0))}, lengste "
            f"{_duration(data.get('fuse_over_longest_s', 0))}, høyeste "
            f"{data.get('fuse_over_max_a', 0):.1f} A"
        )
    if data.get("car_kwh"):
        lines.append(f"Billading: {data['car_kwh']:.1f} kWh")
    if data.get("water_hours"):
        lines.append(f"Bereder: {data['water_hours']:.1f} timer")
    hours = data.get("struggle_hours", {})
    flagged = sorted(
        (h for h, v in hours.items() if v >= STRUGGLE_FLAG_HOURS),
        key=lambda h: -hours[h],
    )
    if flagged:
        worst = ", ".join(f"{names.get(h, h)} ({hours[h]:.1f} t)" for h in flagged)
        lines.append(f"Klarer ikke settpunktet: {worst}")
    if data.get("extra_on"):
        lines.append(f"Ovner slått på av styringen: {data['extra_on']} ganger")
    most = data.get("heater_max_day", {})
    often = sorted(
        (h for h, v in most.items() if v > SWITCH_FLAG_DAY), key=lambda h: -most[h]
    )
    if often:
        text = ", ".join(f"{names.get(h, h)} ({most[h]} på ett døgn)" for h in often)
        lines.append(
            f"Slås av og på ofte: {text}. Vurder høyere «Trenger varme under» "
            "eller lengre tid mellom bytter i listen."
        )
    return "\n".join(lines)
