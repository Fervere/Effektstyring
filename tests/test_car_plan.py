"""Tester for ladeplanen «Klar til avreise» med pris per kvarter."""

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.effektstyring.car_plan import choose_slots, merge, plan_level

from .test_extras import full_entry, tick  # noqa: F401 - fikstur
from .test_load import state

P = "effektstyring"
T0 = datetime(2026, 12, 3, 20, 0, tzinfo=dt_util.UTC)


def quarters(prices: list[float], kw: float = 7.0):
    """Kvarter fra T0 med gitte priser."""
    out = []
    for i, price in enumerate(prices):
        start = T0 + timedelta(minutes=15 * i)
        out.append((start, start + timedelta(minutes=15), price, kw))
    return out


def test_equal_night_prices_spread_over_whole_night():
    # Norgespris: dag 1,00, natt 0,80 i 8 timer. Behovet dekkes av to timer,
    # men alle nattkvarterene koster det samme og tas med.
    slots = quarters([1.0] * 8 + [0.8] * 32 + [1.0] * 8)
    chosen = choose_slots(slots, 14.0)
    assert len(chosen) == 32
    assert all(c[2] == 0.8 for c in chosen)
    assert merge(chosen) == [(T0 + timedelta(hours=2), T0 + timedelta(hours=10))]


def test_spot_picks_cheapest_but_keeps_near_equal():
    # Spot: to billige timer (0,30), to nesten like (0,33), resten dyrt
    slots = quarters([1.0] * 8 + [0.30] * 8 + [0.33] * 8 + [0.90] * 16)
    chosen = choose_slots(slots, 7.0)  # én time med 7 kW holder
    assert {c[2] for c in chosen} == {0.30, 0.33}
    assert len(chosen) == 16


def test_adds_dearer_slots_when_cheap_are_not_enough():
    slots = quarters([1.0] * 8 + [0.5] * 4)
    chosen = choose_slots(slots, 14.0)  # 2 t med 7 kW, bare 1 t billig
    assert len([c for c in chosen if c[2] == 0.5]) == 4
    assert len([c for c in chosen if c[2] == 1.0]) == 8


def test_uses_everything_when_impossible():
    slots = quarters([1.0] * 4)
    assert len(choose_slots(slots, 100.0)) == 4


def test_nothing_needed():
    assert choose_slots(quarters([1.0] * 4), 0) == []


def test_plan_level_is_even_when_there_is_room():
    # 8 timer med plass til 5 kW: 8 kWh gir 1 kW hele natten
    slots = quarters([1.0] * 32, kw=5.0)
    assert plan_level(slots, 8.0, T0) == pytest.approx(1.0, abs=0.01)


def test_plan_level_catches_up_outside_heavy_hours():
    # Fire timer, den tredje har bare plass til 1 kW (huset bruker mye):
    # 3 * L + 1 = 12 gir L = 3,67 kW i de andre timene
    slots = (
        quarters([1.0] * 8, kw=5.0)
        + [
            (s + timedelta(hours=2), e + timedelta(hours=2), p, 1.0)
            for s, e, p, _kw in quarters([1.0] * 4)
        ]
        + [
            (s + timedelta(hours=3), e + timedelta(hours=3), p, kw)
            for s, e, p, kw in quarters([1.0] * 4, kw=5.0)
        ]
    )
    assert plan_level(slots, 12.0, T0) == pytest.approx(11 / 3, abs=0.01)


def test_plan_level_keeps_reserve_before_departure():
    slots = quarters([1.0] * 16, kw=7.0)  # 4 timer
    # Ferdig en time før: 6 kWh på 3 timer = 2 kW (ikke 1,5)
    until = T0 + timedelta(hours=3)
    assert plan_level(slots, 6.0, T0, until) == pytest.approx(2.0, abs=0.01)
    # Rekker det ikke med reserven, brukes hele tiden
    assert plan_level(slots, 24.0, T0, until) == pytest.approx(6.0, abs=0.01)


def test_plan_level_counts_from_now_and_maxes_out():
    slots = quarters([1.0] * 4, kw=4.0)  # 1 time
    now = T0 + timedelta(minutes=30)
    assert plan_level(slots, 1.0, now) == pytest.approx(2.0, abs=0.01)
    assert plan_level(slots, 50.0, now) == 4.0


def _nordpool(day: datetime, cheap: range) -> list[dict]:
    """Timepriser for et døgn (lokal tid), billig i timene i cheap."""
    local = dt_util.as_local(day).replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for hour in range(24):
        start = local + timedelta(hours=hour)
        out.append(
            {
                "start": start.isoformat(),
                "end": (start + timedelta(hours=1)).isoformat(),
                "value": 0.10 if hour in cheap else 1.50,
            }
        )
    return out


async def test_spot_plan_waits_for_cheapest_hours(hass, full_entry, easee, freezer):  # noqa: F811
    """Med spotavtale venter planen på de billigste timene i natt."""
    freezer.move_to("2026-12-03 21:00:00+01:00")
    now = dt_util.utcnow()
    hass.states.async_set(
        "sensor.nordpool",
        "1.5",
        {
            "unit_of_measurement": "NOK/kWh",
            "raw_today": _nordpool(now, range(0)),
            "raw_tomorrow": _nordpool(now + timedelta(days=1), range(2, 5)),
        },
    )
    hass.config_entries.async_update_entry(
        full_entry,
        data={**full_entry.data, "spot_sensor": "sensor.nordpool"},
        options={
            **full_entry.options,
            "charge_mode": "plan",
            "target_soc": 60,
            "price_agreement": "spot",
        },
    )
    await hass.async_block_till_done()
    await hass.config_entries.async_reload(full_entry.entry_id)
    await hass.async_block_till_done()
    load = full_entry.runtime_data.load
    await tick(hass, freezer)
    # 10 % av 78 kWh / 0,9 = 8,7 kWh: får plass i 02-05, ikke fra 22
    assert state(hass, f"sensor.{P}_ladestatus") == "waiting"
    assert dt_util.parse_datetime(load.plan["start"]).hour == 2
    assert load.plan["hours"] == pytest.approx(3.0)
    assert load.ready_by_departure is True
    assert load.plan["car_cap"] is None
    # Grense satt i bilen: planen regner med det bilen faktisk tar
    load.car_cap = 6
    load._plan_rule()
    assert load.plan["car_cap"] == 6
    assert load.plan["hours"] > 3.0


async def test_attribute_only_changes_written_once_a_minute(
    hass,
    full_entry,  # noqa: F811
    freezer,
):
    """Bare attributter endret: høyst én skriving i minuttet (databasen)."""
    from homeassistant.const import EVENT_STATE_CHANGED

    writes: list[str] = []

    def changed(event):
        old, new = event.data["old_state"], event.data["new_state"]
        if (
            event.data["entity_id"] == f"binary_sensor.{P}_nattsenk"
            and old
            and new
            and old.state == new.state
        ):
            writes.append(new.state)

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    for _ in range(18):  # 3 minutter, bilen lader så attributtene endres
        await tick(hass, freezer, 10, 3000, 16)
    assert 1 <= len(writes) <= 4


async def test_water_spot_plan_counts_grid_tariff(hass, full_entry, freezer):  # noqa: F811
    """Bereder på spot: nattens lave nettleie slår en litt lavere spotpris om dagen."""
    freezer.move_to("2026-12-03 15:00:00+01:00")
    now = dt_util.utcnow()

    def day(start: datetime, values: dict[range, float]) -> list[dict]:
        local = dt_util.as_local(start).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        out = []
        for hour in range(24):
            begin = local + timedelta(hours=hour)
            value = next((v for r, v in values.items() if hour in r), 0.80)
            out.append(
                {
                    "start": begin.isoformat(),
                    "end": (begin + timedelta(hours=1)).isoformat(),
                    "value": value,
                }
            )
        return out

    # Spot (uten mva): kl. 16-18 i dag 0,50, natt 0,55. Nettleie dag 32, natt 17 øre.
    hass.states.async_set(
        "sensor.nordpool",
        "0.8",
        {
            "unit_of_measurement": "NOK/kWh",
            "raw_today": day(now, {range(16, 18): 0.50, range(22, 24): 0.55}),
            "raw_tomorrow": day(now + timedelta(days=1), {range(0, 6): 0.55}),
        },
    )
    hass.config_entries.async_update_entry(
        full_entry, data={**full_entry.data, "spot_sensor": "sensor.nordpool"}
    )
    await hass.config_entries.async_reload(full_entry.entry_id)
    await hass.async_block_till_done()
    water = full_entry.runtime_data.load.water
    prices = water._prices(dt_util.utcnow())
    assert prices and all(
        (e - s) <= timedelta(hours=1) for s, e, _ in prices
    )  # hele timer
    by_hour = {dt_util.as_local(s).hour: p for s, _e, p in prices}
    # Natt er billigst totalt selv om spotprisen er høyere
    assert by_hour[23] < by_hour[16]
    cheapest = min(by_hour, key=by_hour.get)
    assert cheapest in (22, 23, 0, 1, 2, 3, 4, 5)
    # Planen: sammenhengende timer blir én blokk med snittpris
    water._make_plan(dt_util.utcnow(), "spot")
    blocks = [v for k, v in water.plan.items() if k.startswith("spot")]
    assert blocks
    starts = [dt_util.as_local(dt_util.parse_datetime(b[0])).hour for b in blocks]
    assert all(h in (22, 23, 0, 1, 2, 3, 4, 5) for h in starts)
    assert len(blocks) == len({b[0] for b in blocks})
    for i, (_a, b) in enumerate(sorted(blocks)[:-1]):
        assert b != sorted(blocks)[i + 1][0]  # ingen tilstøtende blokker
    assert all("price" in r for r in water.plan_reason.values())


# ------------------------------------------------------------------ traff planen?


def test_plan_log_trip_ready_and_saved():
    from custom_components.effektstyring.plan_log import PlanLog

    log = PlanLog()
    dep = T0 + timedelta(hours=11)
    common = {"active": True, "connected": True, "target": 80.0, "departure": dep}
    log.update(
        T0,
        soc=50.0,
        need_kwh=26.0,
        planned_price=0.8,
        now_price=1.2,
        kwh=0,
        price=None,
        **common,
    )
    # Lader 26 kWh til 0,80 kr
    for i in range(1, 27):
        log.update(
            T0 + timedelta(minutes=10 * i),
            soc=50.0 + i,
            need_kwh=26.0 - i,
            planned_price=0.8,
            now_price=1.0,
            kwh=1.0,
            price=0.8,
            **common,
        )
    assert log.trip["done_at"] is not None
    done = log.update(
        dep,
        soc=80.0,
        need_kwh=0,
        planned_price=None,
        now_price=None,
        kwh=0,
        price=None,
        **common,
    )
    assert done["ready"] and done["reason"] == "departure"
    assert done["kwh"] == pytest.approx(26.0)
    assert done["price"] == pytest.approx(0.8)
    assert done["now_price"] == 1.2  # fra starten
    assert done["saved"] == pytest.approx(0.4 * 26)
    # Rett etter avreise: planen peker fortsatt på samme avreise, ingen ny tur
    log.update(
        dep + timedelta(seconds=10),
        soc=80.0,
        need_kwh=0,
        planned_price=None,
        now_price=None,
        kwh=0,
        price=None,
        **common,
    )
    assert log.trip is None
    s = log.summary()
    assert s["count"] == 1 and s["ready"] == 1 and s["saved"] == pytest.approx(10.4)


def test_plan_log_disconnected_early_not_ready():
    from custom_components.effektstyring.plan_log import PlanLog

    log = PlanLog()
    dep = T0 + timedelta(hours=11)
    args = {
        "target": 80.0,
        "departure": dep,
        "planned_price": None,
        "now_price": None,
        "price": 1.0,
    }
    log.update(T0, active=True, connected=True, soc=40.0, need_kwh=30.0, kwh=0, **args)
    log.update(
        T0 + timedelta(hours=1),
        active=True,
        connected=True,
        soc=50.0,
        need_kwh=22.0,
        kwh=8.0,
        **args,
    )
    done = log.update(
        T0 + timedelta(hours=2),
        active=True,
        connected=False,
        soc=50.0,
        need_kwh=22.0,
        kwh=0,
        **args,
    )
    assert done["reason"] == "disconnected" and not done["ready"]
    assert done["cost"] == pytest.approx(8.0)
    assert done["saved"] is None


def test_plan_log_nothing_to_do_is_not_a_trip():
    from custom_components.effektstyring.plan_log import PlanLog

    log = PlanLog()
    dep = T0 + timedelta(hours=11)
    args = {
        "target": 80.0,
        "departure": dep,
        "planned_price": None,
        "now_price": None,
        "price": None,
    }
    log.update(T0, active=True, connected=True, soc=80.0, need_kwh=0.0, kwh=0, **args)
    assert (
        log.update(
            dep, active=True, connected=True, soc=80.0, need_kwh=0, kwh=0, **args
        )
        is None
    )
    assert log.trips == []


async def test_plan_log_records_trip(hass, full_entry, easee, freezer):  # noqa: F811
    """Planmodus fra kveld til avreise gir én rad i loggen."""
    freezer.move_to("2026-12-03 21:00:00+01:00")
    hass.config_entries.async_update_entry(
        full_entry,
        options={**full_entry.options, "charge_mode": "plan", "target_soc": 60},
    )
    await hass.async_block_till_done()
    load = full_entry.runtime_data.load
    await tick(hass, freezer)
    await tick(hass, freezer, 10, 3000, 16)
    assert load.plan_log.trip is not None
    assert load.plan_log.trip["now_price"] is not None
    hass.states.async_set("sensor.soc", "60", {"unit_of_measurement": "%"})
    freezer.move_to("2026-12-04 07:00:05+01:00")
    await tick(hass, freezer)
    await tick(hass, freezer)
    assert len(load.plan_log.trips) == 1
    trip = load.plan_log.trips[0]
    assert trip["ready"] and trip["reason"] == "departure"
    assert (
        load.plan_log.trip is None
        or load.plan_log.trip["departure"] > trip["departure"]
    )


async def test_car_limited_in_car_warns_once_and_plans_honestly(hass, full_entry):  # noqa: F811
    """Grensen i bilen er 6 A: varsel én gang, andelen læres ikke, planen regner med 6 A."""
    load = full_entry.runtime_data.load
    full_entry.messages.clear()
    load.car_ratio, load.car_ratio_n = 1.0, 10
    voltage = load.voltage or 230
    now = dt_util.utcnow()
    six = 6 * voltage
    # Kortere enn CAP_HOLD: ingen grense ennå, men heller ingen læring
    assert load._check_cap(now, six, 16) is True
    assert load.car_cap is None
    assert load._check_cap(now + timedelta(minutes=16), six, 16) is True
    assert load.car_cap == 6
    assert load._check_cap(now + timedelta(minutes=17), six, 16) is True
    await hass.async_block_till_done()
    warned = [m for m in full_entry.messages if "Bilen tar mindre" in m["tittel"]]
    assert len(warned) == 1
    assert warned[0]["prioritet"] == "advarsel" and warned[0]["varsle_tts"] is False
    assert "6 A" in warned[0]["message"]
    assert load.car_ratio == 1.0  # lærte ikke 6/16 som andel
    # Grensen i bilen skrudd opp: bilen tar det den får igjen
    assert load._check_cap(now + timedelta(minutes=20), 16 * voltage, 16) is False
    assert load.car_cap is None


async def test_car_cap_ignored_when_battery_nearly_full(hass, full_entry):  # noqa: F811
    """Over 90 %: bilen trapper ned selv, det er ingen grense i bilen."""
    load = full_entry.runtime_data.load
    hass.states.async_set("sensor.soc", "95", {"unit_of_measurement": "%"})
    load.car_ratio, load.car_ratio_n = 1.0, 10
    voltage = load.voltage or 230
    now = dt_util.utcnow()
    assert load._check_cap(now, 6 * voltage, 16) is False
    assert load._check_cap(now + timedelta(minutes=20), 6 * voltage, 16) is False
    assert load.car_cap is None


async def test_car_cap_needs_learned_ratio(hass, full_entry):  # noqa: F811
    """Ny bil: andelen er ikke lært ennå (kan lade på én fase), ingen grense."""
    load = full_entry.runtime_data.load
    load.car_ratio, load.car_ratio_n = 1.0, 0
    voltage = load.voltage or 230
    assert load._check_cap(dt_util.utcnow(), 6 * voltage, 16) is False
