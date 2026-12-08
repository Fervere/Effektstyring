"""Analyse av forbruket: tips som faktisk gjelder dette hjemmet.

Bygger på timeloggen (forbruk per time per forbruker, 31 døgn), døgntoppene,
kapasitetsleddet og det som er lært. Hver regel gir et tips bare når dataene
viser noe å gjøre noe med; ellers er den stille.

Rene funksjoner, så de er lette å teste.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .tariff import TariffStatus, tier_label, tier_of

LEVELS = {"warn": 0, "tip": 1, "info": 2, "good": 3}
MIN_DAYS = 3


@dataclass
class Inputs:
    """Det analysen trenger."""

    now: datetime
    hourly: dict[str, dict[str, float]]
    names: dict[str, str]  # nøkkel -> navn
    flexible: list[str]  # forbrukere som kan flyttes (bereder, lader, egne)
    heaters: dict[str, dict[str, Any]]  # id -> {rated, deviation, on_today}
    daily_peaks: dict[str, float]
    tiers: list[float]
    prices: list[float]
    status: TariffStatus | None
    is_cheap: Callable[[datetime], bool]
    water_mode: str | None = None
    charge_mode: str | None = None
    meter: bool = False
    meter_deviation: float | None = None
    water_history: list[dict[str, Any]] = field(default_factory=list)
    water_power: bool = False
    outdoor: float | None = None  # utetemperatur nå


def tip(
    area: str,
    level: str,
    title: str,
    text: str,
    value: float | None = None,
    key: str = "",
) -> dict[str, Any]:
    """Ett tips."""
    return {
        "id": key or f"{area}:{title}",
        "area": area,
        "level": level,
        "title": title,
        "text": text,
        "value": None if value is None else round(value),
    }


def _hours(inp: Inputs, days: int) -> list[tuple[datetime, dict[str, float]]]:
    since = inp.now - timedelta(days=days)
    out = []
    for key, values in inp.hourly.items():
        start = dt_util.parse_datetime(key)
        if start is not None and since <= start < inp.now:
            out.append((dt_util.as_local(start), values))
    return sorted(out, key=lambda x: x[0])


def _num(value: float, decimals: int = 1) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


def _kwh(value: float, decimals: int = 1) -> str:
    return _num(value, decimals) + " kWh"


def _kr(value: float) -> str:
    return f"{value:.0f} kr"


def _names(inp: Inputs, keys: list[str]) -> str:
    names = [inp.names.get(k, k) for k in keys]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " og " + names[-1]


def _price_of(inp: Inputs, average: float) -> float | None:
    index = tier_of(average, inp.tiers)
    return inp.prices[index] if index < len(inp.prices) else None


# ---------------------------------------------------------------------- regler


def peak_drivers(inp: Inputs) -> list[dict[str, Any]]:
    """Hva lager månedens toppdøgn, og hva hadde det spart å flytte det."""
    month = dt_util.as_local(inp.now).strftime("%Y-%m")
    peaks = {d: v for d, v in inp.daily_peaks.items() if d[:7] == month}
    if len(peaks) < 3 or not inp.tiers:
        return []
    top = sorted(peaks.items(), key=lambda kv: -kv[1])[:3]
    average = sum(v for _, v in top) / 3
    by_day: dict[str, list[tuple[datetime, dict[str, float]]]] = {}
    for start, values in _hours(inp, 31):
        by_day.setdefault(start.date().isoformat(), []).append((start, values))
    best = None
    for day, peak in top:
        hours = by_day.get(day)
        if not hours:
            continue
        hours.sort(key=lambda x: -x[1].get("house", 0.0))
        start, values = hours[0]
        flex = {
            k: values.get(k, 0.0) for k in inp.flexible if values.get(k, 0.0) >= 0.3
        }
        moved = sum(flex.values())
        if moved < 0.5:
            continue
        second = hours[1][1].get("house", 0.0) if len(hours) > 1 else 0.0
        new_peak = max(peak - moved, second)
        others = sorted(
            [v for d, v in peaks.items() if d != day] + [new_peak], reverse=True
        )[:3]
        new_average = sum(others) / 3
        before = _price_of(inp, average)
        after = _price_of(inp, new_average)
        saving = (before - after) if before is not None and after is not None else 0.0
        parts = ", ".join(
            f"{inp.names.get(k, k).lower()} {_kwh(v)}"
            for k, v in sorted(flex.items(), key=lambda kv: -kv[1])
        )
        candidate = (saving, moved, day, start, peak, parts, new_average, list(flex))
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    if best is None:
        return []
    saving, _moved, day, start, peak, parts, new_average, keys = best
    text = (
        f"Toppen {day[8:10]}.{day[5:7]} kl. {start.hour:02d} var {_kwh(peak)}, "
        f"med {parts}. Uten {_names(inp, keys).lower()} i den timen hadde snittet "
        f"vært {_kwh(new_average, 2)}"
    )
    if saving > 0:
        text += (
            f", trinn {tier_label(tier_of(new_average, inp.tiers), inp.tiers)}, "
            f"{_kr(saving)} mindre per måned."
        )
    else:
        text += "."
    return [
        tip("tier", "tip" if saving > 0 else "info", "Hva lager toppene", text, saving)
    ]


def expensive_hours(inp: Inputs) -> list[dict[str, Any]]:
    """Flyttbart forbruk i dyrere timer, regnet med prisen du faktisk har."""
    hours = _hours(inp, 14)
    if not hours:
        return []
    covered = len({s.date() for s, _ in hours})
    by_day_min: dict[Any, float] = {}
    for start, values in hours:
        price = values.get("price")
        if price is not None:
            day = start.date()
            by_day_min[day] = min(by_day_min.get(day, price), price)
    prices = [v.get("price") for _, v in hours if v.get("price") is not None]
    varies = prices and max(prices) - min(prices) > 0.05
    out = []
    for key in inp.flexible:
        total = sum(v.get(key, 0.0) for _, v in hours)
        if total < 5:
            continue
        name = inp.names.get(key, key)
        if varies:
            extra = 0.0
            dear = 0.0
            for start, values in hours:
                kwh = values.get(key, 0.0)
                price = values.get("price")
                low = by_day_min.get(start.date())
                if kwh <= 0 or price is None or low is None:
                    continue
                extra += kwh * (price - low)
                if price > low + 0.05:
                    dear += kwh
            month = extra * 30 / max(covered, 1)
            share = dear / total
            if month >= 10 and share >= 0.3:
                out.append(
                    tip(
                        "cost",
                        "tip",
                        f"{name} i dyre timer",
                        f"{share * 100:.0f} % av strømmen til {name.lower()} ble brukt i "
                        f"timer som var dyrere enn den billigste samme døgn. Flyttet til "
                        f"de billigste timene sparer det ca. {_kr(month)} per måned.",
                        month,
                    )
                )
        else:
            cheap = sum(v.get(key, 0.0) for s, v in hours if inp.is_cheap(s))
            share = cheap / total
            if share < 0.7:
                out.append(
                    tip(
                        "cost",
                        "tip",
                        f"{name} utenfor billig periode",
                        f"Bare {share * 100:.0f} % av {name.lower()} sitt forbruk "
                        f"({_kwh(total)} siste {covered} døgn) var i billig periode.",
                    )
                )
    return out


def evening_overlap(inp: Inputs) -> list[dict[str, Any]]:
    """Døgnets topp kl. 16–21 mens bereder eller bil gikk."""
    hours = _hours(inp, 14)
    by_day: dict[Any, tuple[datetime, dict[str, float]]] = {}
    for start, values in hours:
        day = start.date()
        if day not in by_day or values.get("house", 0) > by_day[day][1].get("house", 0):
            by_day[day] = (start, values)
    if len(by_day) < MIN_DAYS:
        return []
    hits: dict[str, int] = {}
    for start, values in by_day.values():
        if 16 <= start.hour <= 21:
            for key in ("water", "charger"):
                if values.get(key, 0.0) >= 0.5:
                    hits[key] = hits.get(key, 0) + 1
    out = []
    advice = {
        "water": (
            "Smart for berederen legger varmingen utenom kveldstimene.",
            inp.water_mode not in ("smart", "spot", "learned"),
        ),
        "charger": (
            "Smart lading venter til billig periode.",
            inp.charge_mode not in ("smart", "plan"),
        ),
    }
    for key, count in hits.items():
        if count < 3:
            continue
        text, show = advice[key]
        name = inp.names.get(key, key)
        out.append(
            tip(
                "tier",
                "tip",
                f"{name} i kveldstoppen",
                f"På {count} av de siste {len(by_day)} døgnene kom døgnets høyeste time "
                f"kl. 16–21 mens {name.lower()} gikk." + (f" {text}" if show else ""),
            )
        )
    return out


def _duration(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} t {minutes % 60} min"


def heaters(inp: Inputs) -> list[dict[str, Any]]:
    """Ovner som står på hele tiden, og ovner som slås av og på mye."""
    hours = _hours(inp, 7)
    out = []
    count = len(hours)
    rates = sorted(
        i["cool_rate"]
        for i in inp.heaters.values()
        if i.get("cool_rate") is not None and (i.get("cool_n") or 0) >= 5
    )
    median_cool = rates[len(rates) // 2] if len(rates) >= 3 else None
    for entity_id, info in inp.heaters.items():
        name = inp.names.get(entity_id, entity_id)
        rated = (info.get("rated") or 0) / 1000
        if rated > 0 and count >= 24:
            kwh = sum(v.get(entity_id, 0.0) for _, v in hours)
            duty = kwh / (rated * count)
            deviation = info.get("deviation")
            if duty >= 0.85 and deviation is not None and deviation <= -0.5:
                cool = info.get("cool_rate")
                known = (
                    cool is not None
                    and median_cool is not None
                    and (info.get("cool_n") or 0) >= 5
                )
                out_txt = (
                    f" med {_num(inp.outdoor)} °C ute"
                    if inp.outdoor is not None
                    else ""
                )
                if known and cool >= 2 * median_cool:
                    title = f"{name} får ikke nok varme"
                    why = (
                        "Rommet mister også varmen dobbelt så fort som snittet, så sjekk "
                        "dør, vindu, ventil eller tetting først."
                    )
                elif known:
                    title = f"{name}: ovnen er trolig for liten"
                    why = (
                        "Rommet holder varmen omtrent som de andre, så det er trolig "
                        "ovnen som ikke rekker. Blir det kaldere ute, blir avviket større."
                    )
                else:
                    title = f"{name} får ikke nok varme"
                    why = "Sjekk settpunkt og vindu, eller om ovnen er for liten for rommet."
                out.append(
                    tip(
                        "heaters",
                        "warn",
                        title,
                        f"{name} har stått på {duty * 100:.0f} % av tiden siste uke og er "
                        f"{_num(abs(deviation))}° under settpunktet{out_txt}. {why}",
                        key=f"heater_duty:{entity_id}",
                    )
                )
        cool = info.get("cool_rate")
        fast = (
            cool is not None and median_cool and cool >= 2 * median_cool and cool >= 0.5
        )
        if fast and (info.get("cool_n") or 0) >= 5:
            out.append(
                tip(
                    "heaters",
                    "tip",
                    f"{name} mister varmen fort",
                    f"Når ovnen er av, faller {name} {_num(cool)}° i timen, dobbelt så "
                    f"fort som snittet av rommene ({_num(median_cool)}°/t). Derfor slår den "
                    "seg ofte på. Sjekk dør, vindu, ventil eller tetting der.",
                    key=f"heater_cool:{entity_id}",
                )
            )
        elif (info.get("on_today") or 0) >= 15:
            on = info["on_today"]
            door = info.get("door_on_today") or 0
            if door * 2 > on:
                minutes = info.get("open_minutes") or 0
                out.append(
                    tip(
                        "heaters",
                        "tip",
                        f"{name} slås på mye når døren er åpen",
                        f"{door} av {on} oppstarter i dag var med døren åpen eller "
                        f"under en halvtime etter at den ble lukket. Døren er åpnet "
                        f"{info.get('opened_today') or 0} ganger og har stått åpen "
                        f"{_duration(minutes)} til sammen. Innstillingene for ovnen "
                        "hjelper lite mot det.",
                        key=f"heater_switch:{entity_id}",
                    )
                )
            elif on - door >= 15:
                extra = f" ({door} til med døren åpen)" if door else ""
                out.append(
                    tip(
                        "heaters",
                        "tip",
                        f"{name} slås av og på mye",
                        f"{name} er slått på {on - door} ganger i dag{extra}. Velg «Til "
                        "settpunktet» eller øk «Bytt ved avvik større enn» under ⚙ → Ovner.",
                        key=f"heater_switch:{entity_id}",
                    )
                )
    return out


def charging(inp: Inputs) -> list[dict[str, Any]]:
    """Hvor mye av ladingen som skjer i billig periode."""
    hours = _hours(inp, 14)
    total = sum(v.get("charger", 0.0) for _, v in hours)
    if total < 20:
        return []
    cheap = sum(v.get("charger", 0.0) for s, v in hours if inp.is_cheap(s))
    share = cheap / total
    if share >= 0.9:
        return [
            tip(
                "charging",
                "good",
                "Ladingen er i billig periode",
                f"{share * 100:.0f} % av ladingen ({_kwh(total)} siste 14 døgn) var i billig periode.",
            )
        ]
    if inp.charge_mode not in ("smart", "plan"):
        return [
            tip(
                "charging",
                "tip",
                "Lad i billig periode",
                f"{share * 100:.0f} % av ladingen var i billig periode. Smart lading eller "
                "«Klar til avreise» legger den til natten.",
            )
        ]
    return []


def tier_margin(inp: Inputs) -> list[dict[str, Any]]:
    """Nær neste trinn."""
    s = inp.status
    if s is None or s.to_next is None or s.next_cost is None or s.cost is None:
        return []
    if s.days < 3:
        return []  # snittet er kunstig lavt før måneden har tre døgn
    if s.to_next > 0.5:
        return []
    raise_needed = s.to_next * 3
    return [
        tip(
            "tier",
            "warn",
            "Nær neste trinn",
            f"Snittet er {_kwh(s.to_next, 2)} under neste trinn. Én time som er "
            f"{_kwh(raise_needed)} høyere enn den laveste av toppdøgnene gir "
            f"+{_kr(s.next_cost - s.cost)} per måned. Unngå bil og bereder samtidig "
            "i kveldstimene resten av måneden.",
            s.next_cost - s.cost,
        )
    ]


def meter(inp: Inputs) -> list[dict[str, Any]]:
    """Effektsensoren mot måleren."""
    if not inp.meter:
        return [
            tip(
                "meter",
                "info",
                "Bruk målerens teller",
                "Velg målerens kWh-teller under Konfigurer på nytt → Måling. Da blir "
                "kapasitetsleddet og kostnaden lik fakturaen.",
            )
        ]
    d = inp.meter_deviation
    if d is None or abs(d) < 3:
        return []
    return [
        tip(
            "meter",
            "warn",
            "Effektsensoren avviker",
            f"Effektsensoren har målt {_num(abs(d))} % {'mindre' if d < 0 else 'mer'} enn "
            "måleren siste uke. Kapasitetsleddet bruker måleren, men styringen i timen "
            "bruker effekten. Sjekk husets effektsensor.",
        )
    ]


def water(inp: Inputs) -> list[dict[str, Any]]:
    """Berederen."""
    if inp.water_mode is None:
        return []
    if inp.water_mode == "auto" and inp.water_power:
        return [
            tip(
                "water",
                "tip",
                "Prøv Smart for berederen",
                "Smart lærer hvor lenge berederen må varme, og legger det i natten og "
                "i de roligste timene. Velg under ⚙ → Bereder.",
            )
        ]
    night = [h for h in inp.water_history if h.get("block") == "night"][-3:]
    if len(night) == 3 and not any(h.get("full") for h in night):
        return [
            tip(
                "water",
                "warn",
                "Berederen blir ikke full om natten",
                "De tre siste nettene ble ikke tanken full før perioden sluttet. Blokken "
                "blir lengre for hver natt; sjekk også termostaten på berederen.",
            )
        ]
    return []


RULES = (
    peak_drivers,
    tier_margin,
    evening_overlap,
    expensive_hours,
    charging,
    heaters,
    water,
    meter,
)


def analyse(inp: Inputs) -> list[dict[str, Any]]:
    """Alle tips, viktigste først."""
    days = len({k[:10] for k in inp.hourly})
    out: list[dict[str, Any]] = []
    for rule in RULES:
        if days < MIN_DAYS and rule not in (tier_margin, meter, water):
            continue
        try:
            out.extend(rule(inp))
        except KeyError, TypeError, ValueError, ZeroDivisionError:
            continue
    if days < MIN_DAYS:
        out.append(
            tip(
                "data",
                "info",
                "Samler data",
                f"Har {days} av {MIN_DAYS} døgn med forbruk per time. Flere tips kommer "
                "når det er nok data.",
            )
        )
    out.sort(key=lambda t: (LEVELS[t["level"]], -(t["value"] or 0)))
    return out[:10]
