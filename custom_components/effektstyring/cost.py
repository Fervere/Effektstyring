"""Hva strømmen koster, med Norgespris og med spotpris, og hva som bruker mest.

Forbruket tas fra timesmåleren (samme tall som kapasitetsleddet), og prisen
leses samtidig, så 15-minutterspriser blir riktige. Norgespris gjelder opp til
taket per måned; forbruk over taket koster spotpris. Uten spotpris regnes bare
Norgespris. Prisene kan være bare strømmen eller alt inkludert (nettleie,
avgifter og påslag), så lenge begge regnes likt.

Forbrukerne (ovner, bereder, lader og egne sensorer) får kWh fra effekten og
samme pris per kWh som huset hadde det minuttet. «Resten» er huset minus dem.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util

KEEP_MONTHS = 60  # 5 år med månedstall
KEEP_DAY_MONTHS = 13  # døgntall: samme dager i fjor
HOURLY_KEEP = 31 * 24
REST = "rest"


def _empty() -> dict[str, float]:
    # norges_s: Norgespris for de minuttene spotprisen var kjent (for «spart»)
    # raw: spot uten strømstøtte; spot_r/norges_r/raw_kwh: de minuttene den ble regnet
    return {
        "kwh": 0.0,
        "norges": 0.0,
        "spot": 0.0,
        "norges_s": 0.0,
        "actual": 0.0,
        "raw": 0.0,
        "spot_r": 0.0,
        "norges_r": 0.0,
        "raw_kwh": 0.0,
    }


def _previous(month: str) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    return f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"


class CostTracker:
    """Summerer kWh og kostnad per døgn og måned, og per forbruker."""

    def __init__(self) -> None:
        """Tom."""
        self.days: dict[str, dict[str, float]] = {}
        self.months: dict[str, dict[str, float]] = {}
        # Forbrukere: {dag/måned: {nøkkel: {"kwh", "kr"}}}
        self.use_days: dict[str, dict[str, dict[str, float]]] = {}
        self.use_months: dict[str, dict[str, dict[str, float]]] = {}
        # Siste timer: {timestart: {"kwh", "norges", "spot", "spot_kwh"}} for snittpris
        self.hours: dict[str, dict[str, float]] = {}
        # Forbruk per time og forbruker, 31 døgn: {timestart: {"house": kWh, nøkkel: kWh}}
        self.hourly: dict[str, dict[str, float]] = {}
        # Løpende kroner med avtalen din, nullstilles aldri (Energi-dashbordet)
        self.total_cost = 0.0

    def add(
        self,
        now: datetime,
        kwh: float,
        spot: float | None,
        norgespris: float | None,
        cap: float,
        consumers: dict[str, float] | None = None,
        over_cap: float | None = None,
        actual: float | None = None,
        agreement: str = "norgespris",
    ) -> None:
        """Legg til husets forbruk med prisene nå (kr/kWh, alt inkludert).

        norgespris gjelder opp til taket, over taket over_cap (spot uten støtte).
        actual er prisen med avtalen du har (fastpris); for Norgespris og spot
        brukes kostnaden regnet over.
        """
        if kwh <= 0 or (spot is None and norgespris is None):
            return
        local = dt_util.as_local(now)
        day = local.date().isoformat()
        month = day[:7]
        spot_price = spot
        m = self.months.setdefault(month, _empty())
        if norgespris is None:
            norges = kwh * spot_price
        else:
            under = max(0.0, min(kwh, cap - m["kwh"])) if cap > 0 else kwh
            over_price = (
                over_cap
                if over_cap is not None
                else (spot_price if spot_price is not None else norgespris)
            )
            norges = under * norgespris + (kwh - under) * over_price
        if agreement == "spot" and spot_price is not None:
            paid = kwh * spot_price
        elif agreement == "fixed" and actual is not None:
            paid = kwh * actual
        else:
            paid = norges
        self.total_cost += paid
        for bucket in (m, self.days.setdefault(day, _empty())):
            bucket["kwh"] += kwh
            bucket["norges"] += norges
            bucket["actual"] += paid
            if spot_price is not None:
                bucket["spot"] += kwh * spot_price
                bucket["norges_s"] += norges
                if over_cap is not None:
                    bucket["raw"] += kwh * over_cap
                    bucket["spot_r"] += kwh * spot_price
                    bucket["norges_r"] += norges
                    bucket["raw_kwh"] += kwh
        hour = now.replace(minute=0, second=0, microsecond=0).isoformat()
        h = self.hours.setdefault(
            hour,
            {"kwh": 0.0, "norges": 0.0, "spot": 0.0, "spot_kwh": 0.0, "actual": 0.0},
        )
        h["kwh"] += kwh
        h["norges"] += norges
        h["actual"] = h.get("actual", 0.0) + paid
        if spot_price is not None:
            h["spot"] += kwh * spot_price
            h["spot_kwh"] += kwh
            if over_cap is not None:
                h["raw"] = h.get("raw", 0.0) + kwh * over_cap
                h["raw_kwh"] = h.get("raw_kwh", 0.0) + kwh
        self.hours = dict(sorted(self.hours.items())[-4:])
        log = self.hourly.setdefault(hour, {})
        log["house"] = log.get("house", 0.0) + kwh
        log["price"] = round(h["actual"] / h["kwh"], 4)
        for key, value in (consumers or {}).items():
            if value and value > 0:
                log[key] = log.get(key, 0.0) + value
        if len(self.hourly) > HOURLY_KEEP:
            self.hourly = dict(sorted(self.hourly.items())[-HOURLY_KEEP:])
        self._add_consumers(day, month, kwh, paid / kwh, consumers or {})
        self._prune(month)

    def correct(self, hour_start: datetime, kwh: float) -> None:
        """Rett en hel time etter måleren (kan være negativ), med timens snittpris.

        Legges på døgnet og måneden timen hørte til, og på «resten av huset».
        """
        h = self.hours.get(hour_start.isoformat())
        if not kwh or h is None or h["kwh"] <= 0:
            return
        norges = kwh * h["norges"] / h["kwh"]
        paid = kwh * h.get("actual", h["norges"]) / h["kwh"]
        spot = kwh * h["spot"] / h["spot_kwh"] if h["spot_kwh"] > 0 else None
        raw_kwh = h.get("raw_kwh", 0.0)
        raw = kwh * h["raw"] / raw_kwh if raw_kwh > 0 else None
        local = dt_util.as_local(hour_start)
        day = local.date().isoformat()
        month = day[:7]
        self.total_cost += paid
        for bucket in (self.months.get(month), self.days.get(day)):
            if bucket is None:
                continue
            bucket["kwh"] = max(0.0, bucket["kwh"] + kwh)
            bucket["norges"] += norges
            bucket["actual"] = max(0.0, bucket.get("actual", 0.0) + paid)
            if spot is not None:
                bucket["spot"] += spot
                bucket["norges_s"] += norges
                if raw is not None:
                    bucket["raw"] = bucket.get("raw", 0.0) + raw
                    bucket["spot_r"] = bucket.get("spot_r", 0.0) + spot
                    bucket["norges_r"] = bucket.get("norges_r", 0.0) + norges
                    bucket["raw_kwh"] = max(0.0, bucket.get("raw_kwh", 0.0) + kwh)
        log = self.hourly.get(hour_start.isoformat())
        if log is not None:
            log["house"] = max(0.0, log.get("house", 0.0) + kwh)
        for store, key in ((self.use_days, day), (self.use_months, month)):
            rest = store.setdefault(key, {}).setdefault(REST, {"kwh": 0.0, "kr": 0.0})
            rest["kwh"] = max(0.0, rest["kwh"] + kwh)
            rest["kr"] = max(0.0, rest["kr"] + paid)

    def _add_consumers(
        self,
        day: str,
        month: str,
        house: float,
        price: float,
        consumers: dict[str, float],
    ) -> None:
        parts = {k: max(0.0, v) for k, v in consumers.items() if v and v > 0}
        total = sum(parts.values())
        if total > house:
            # Målt mer enn huset (forsinkede sensorer): skaler ned
            parts = {k: v * house / total for k, v in parts.items()}
            total = house
        parts[REST] = house - total
        for store, key in ((self.use_days, day), (self.use_months, month)):
            bucket = store.setdefault(key, {})
            for name, value in parts.items():
                item = bucket.setdefault(name, {"kwh": 0.0, "kr": 0.0})
                item["kwh"] += value
                item["kr"] += value * price

    def _prune(self, month: str) -> None:
        keep = sorted(self.months)[-KEEP_MONTHS:]
        self.months = {k: self.months[k] for k in keep}
        self.use_months = {k: v for k, v in self.use_months.items() if k in keep}
        recent = (month, _previous(month))
        day_months = {month}
        for _ in range(KEEP_DAY_MONTHS - 1):
            day_months.add(_previous(min(day_months)))
        self.days = {d: v for d, v in self.days.items() if d[:7] in day_months}
        self.use_days = {d: v for d, v in self.use_days.items() if d[:7] in recent}

    @staticmethod
    def _round(bucket: dict[str, float] | None) -> dict[str, Any] | None:
        if bucket is None:
            return None
        has_spot = bucket["spot"] > 0
        raw_kwh = bucket.get("raw_kwh", 0.0)
        has_raw = raw_kwh > 0 and bucket.get("raw", 0.0) > 0
        actual = (
            bucket["norges"] if bucket.get("actual") is None else bucket["actual"]
        )
        return {
            "kwh": round(bucket["kwh"], 3),
            "norges": round(bucket["norges"], 2),
            # Lagret før «actual» fantes: Norgespris var avtalen
            "actual": round(actual, 2),
            "spot": round(bucket["spot"], 2) if has_spot else None,
            "saved": round(bucket["spot"] - bucket["norges_s"], 2)
            if has_spot
            else None,
            # Spot uten strømstøtte, bare for minuttene den er regnet (fra 3.24)
            "raw": round(bucket["raw"], 2) if has_raw else None,
            "saved_raw": round(bucket["raw"] - bucket["norges_r"], 2)
            if has_raw
            else None,
            "support": round(bucket["raw"] - bucket["spot_r"], 2) if has_raw else None,
            "raw_kwh": round(raw_kwh, 3),
            "raw_partial": has_raw and raw_kwh < bucket["kwh"] * 0.98,
        }

    @staticmethod
    def _uses(
        bucket: dict[str, dict[str, float]] | None,
    ) -> dict[str, dict[str, float]]:
        return {
            k: {"kwh": round(v["kwh"], 3), "kr": round(v["kr"], 2)}
            for k, v in (bucket or {}).items()
        }

    def keys(self, now: datetime) -> tuple[str, str, str]:
        """Dag, måned og forrige måned."""
        day = dt_util.as_local(now).date().isoformat()
        return day, day[:7], _previous(day[:7])

    def summary(self, now: datetime) -> dict[str, Any]:
        """I dag, denne og forrige måned, døgnene i måneden og forbrukerne."""
        day, month, previous = self.keys(now)
        return {
            "today": self._round(self.days.get(day)),
            "month": self._round(self.months.get(month)),
            "last_month": self._round(self.months.get(previous)),
            "days": {
                d: self._round(v)
                for d, v in sorted(self.days.items())
                if d[:7] == month
            },
            "last_days": {
                d: self._round(v)
                for d, v in sorted(self.days.items())
                if d[:7] == previous
            },
            "uses": {
                "today": self._uses(self.use_days.get(day)),
                "month": self._uses(self.use_months.get(month)),
                "last_month": self._uses(self.use_months.get(previous)),
            },
        }

    def total(self, now: datetime, period: str, field: str) -> float | None:
        """Én verdi for sensorene: period «today»/«month», field «norges»/«saved»/«kwh»."""
        day, month, _ = self.keys(now)
        bucket = self.days.get(day) if period == "today" else self.months.get(month)
        rounded = self._round(bucket)
        return None if rounded is None else rounded[field]

    def fold(self, keys: set[str]) -> None:
        """Forbrukere som var talt dobbelt, legges tilbake i resten av huset."""
        for bucket in (*self.use_days.values(), *self.use_months.values()):
            for key in keys & bucket.keys():
                item = bucket.pop(key)
                rest = bucket.setdefault(REST, {"kwh": 0.0, "kr": 0.0})
                rest["kwh"] += item["kwh"]
                rest["kr"] += item["kr"]

    def uses(self, now: datetime, period: str) -> dict[str, dict[str, float]]:
        """Forbrukerne for en periode."""
        day, month, _ = self.keys(now)
        store = (
            self.use_days.get(day) if period == "today" else self.use_months.get(month)
        )
        return self._uses(store)

    def as_dict(self) -> dict[str, Any]:
        """Til lagring."""
        return {
            "days": self.days,
            "months": self.months,
            "use_days": self.use_days,
            "use_months": self.use_months,
            "hours": self.hours,
            "total_cost": round(self.total_cost, 4),
            "hourly": {
                k: {n: round(v, 4) for n, v in d.items()}
                for k, d in self.hourly.items()
            },
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Fra lagring."""
        self.days = {k: {**_empty(), **v} for k, v in (data.get("days") or {}).items()}
        self.months = {
            k: {**_empty(), **v} for k, v in (data.get("months") or {}).items()
        }
        # Lagret før «norges_s» fantes: alt hadde spotpris
        for bucket in (*self.days.values(), *self.months.values()):
            if not bucket["norges_s"] and bucket["spot"]:
                bucket["norges_s"] = bucket["norges"]
            # Lagret før «actual» fantes: Norgespris var avtalen
            if not bucket["actual"] and bucket["norges"]:
                bucket["actual"] = bucket["norges"]
        self.use_days = data.get("use_days") or {}
        self.use_months = data.get("use_months") or {}
        self.hours = data.get("hours") or {}
        self.hourly = data.get("hourly") or {}
        self.total_cost = float(data.get("total_cost") or 0.0)
