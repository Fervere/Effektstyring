"""Ferie: vanlig forbruk uten ferietimene, sparing per døgn og oppsett fra siden."""

from datetime import date, timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.effektstyring.forecast import (
    Away,
    away_rows,
    month_energy,
    rest_of_day,
    tier_forecast,
)

from .conftest import set_heater
from .test_heaterlist import setup_list, step
from .test_vacation import run, setpoints  # noqa: F401 - fikstur

NOW = "2026-12-20 12:00:00+01:00"
PUMP = "climate.varmepumpe"


def hours(start, end, house, **more):
    out = {}
    at = dt_util.as_utc(start)
    while at < end:
        out[at.isoformat()] = {"house": house, "price": 1.0, **more}
        at += timedelta(hours=1)
    return out


def at(text):
    return dt_util.as_utc(dt_util.parse_datetime(text))


@pytest.fixture
async def away(hass, calls, setpoints, freezer):  # noqa: F811
    """Borte i to døgn: 2 kWh i timen til vanlig, 0,5 borte."""
    freezer.move_to(NOW)
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    now = dt_util.utcnow()
    left = now - timedelta(days=2)
    c.cost.hourly = {
        **hours(now - timedelta(days=16), left, 2.0, water=0.5),
        **hours(left, now, 0.5),
    }
    c.vacation.add_trip("Hytta", left, now + timedelta(days=5))
    return entry


async def test_normal_use_leaves_out_vacation(away):
    c = away.runtime_data
    normal = c.normal_hourly(dt_util.utcnow())
    assert len(normal) == 14 * 24
    assert {v["house"] for v in normal.values()} == {2.0}
    # Det målte er urørt
    assert len(c.cost.hourly) == 16 * 24


async def test_too_little_left_uses_everything(away):
    c = away.runtime_data
    now = dt_util.utcnow()
    c.cost.hourly = hours(now - timedelta(days=6), now, 1.0)
    assert c.normal_hourly(now) is c.cost.hourly


async def test_saving_while_away_and_in_history(hass, away, freezer, monkeypatch):
    c = away.runtime_data
    monkeypatch.setattr(c, "consumers", lambda: {"water": ("sensor.vvb", "Bereder")})
    vac = c.vacation
    await step(hass, freezer, away, seconds=660)
    saving = vac.saving_summary()
    # Timen etter avreise til timen før nå: 48 hele timer à 1,5 kWh
    assert saving["kwh"] == pytest.approx(72.0)
    assert saving["kr"] == 72
    assert saving["by"]["Bereder"] == pytest.approx(24.0)
    assert saving["by"]["Resten av huset"] == pytest.approx(48.0)
    assert sum(d["normal"] for d in saving["days"].values()) == pytest.approx(96.0)
    # Timeloggen glemmer, men sparingen står
    c.cost.hourly = {}
    vac.restore(vac.as_dict())
    assert vac.saving_summary()["kwh"] == pytest.approx(72.0)
    vac.stop_now()
    assert vac.saving == {}
    item = vac.history[-1]
    assert item["saved_kwh"] == pytest.approx(72.0)
    assert len(item["by_day"]) == 3
    assert vac.away_on(date(2026, 12, 19))
    assert not vac.away_on(date(2026, 12, 17))


async def home_again(hass, away, freezer, monkeypatch):
    """Turen avsluttes med kaldt hus, og bilen lades når dere er hjemme."""
    c = away.runtime_data
    names = {
        "water": ("sensor.vvb", "Bereder"),
        "charger": ("sensor.lader", "Billader"),
    }
    monkeypatch.setattr(c, "consumers", lambda: names)
    vac = c.vacation
    await run(hass, freezer, away, 11)
    assert set(vac.applied) >= {"climate.stue", "climate.gang"}
    for room in ("stue", "kjokken", "gang", "bad"):
        set_heater(hass, f"climate.{room}", "off", current=15.0, target=16.0)
    before = vac.saving_summary()["kwh"]
    vac.stop_now()
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    # 5 kWh i timen til varme over de vanlige 2, og 7 kWh til bilen
    c.cost.hourly.update(hours(now, now + timedelta(days=2), 14.0, charger=7.0))
    return vac, before


async def test_reheating_after_return_is_subtracted(hass, away, freezer, monkeypatch):
    vac, before = await home_again(hass, away, freezer, monkeypatch)
    item = vac.history[-1]
    assert item["counting"]
    assert item["saved_kwh"] == pytest.approx(before)
    await run(hass, freezer, away, 130)
    # Overlever en omstart
    vac.restore(vac.as_dict())
    item = vac.history[-1]
    assert item["counting"]
    # To hele timer à 7 kWh uten bilen, mot 2 til vanlig
    assert item["saved_kwh"] == pytest.approx(before - 2 * 5)
    for room in ("stue", "kjokken", "gang", "bad"):
        set_heater(hass, f"climate.{room}", "off", current=20.9, target=21.0)
    await run(hass, freezer, away, 75)
    item = vac.history[-1]
    assert not item["counting"]
    assert vac.after == {}
    final = item["saved_kwh"]
    assert final == pytest.approx(before - 3 * 5)
    await run(hass, freezer, away, 70)
    assert vac.history[-1]["saved_kwh"] == final


async def test_reheating_counts_at_most_a_day(hass, away, freezer, monkeypatch):
    vac, _before = await home_again(hass, away, freezer, monkeypatch)
    freezer.tick(timedelta(hours=26))
    await run(hass, freezer, away, 2)
    assert vac.after == {}
    assert not vac.history[-1]["counting"]


async def test_warm_house_is_final_at_once(hass, away, freezer, monkeypatch):
    vac = away.runtime_data.vacation
    await run(hass, freezer, away, 11)
    vac.stop_now()
    assert vac.after == {}
    assert not vac.history[-1]["counting"]


async def test_deleted_trip_is_still_kept_out(away):
    c = away.runtime_data
    c.vacation.delete_trip(c.vacation.trips[0].id)
    assert c.vacation.active(dt_util.utcnow()) is None
    assert len(c.normal_hourly(dt_util.utcnow())) == 14 * 24


async def test_old_history_becomes_away_log(away):
    vac = away.runtime_data.vacation
    old = {"start": at("2026-12-01 10:00+01:00"), "end": at("2026-12-03 10:00+01:00")}
    vac.restore({"history": [{k: v.isoformat() for k, v in old.items()}]})
    assert vac.spans(dt_util.utcnow()) == [(old["start"], old["end"])]


def test_forecast_uses_away_hours_until_home():
    now = at("2026-12-20 12:00+01:00")
    rows = away_rows(
        hours(now - timedelta(days=1), now, 0.5), now - timedelta(days=1), now
    )
    home = now + timedelta(hours=6)
    away = Away(home, rows)
    profile = dict.fromkeys((True, False), dict.fromkeys(range(24), (2.0, 1.0)))
    day = rest_of_day(profile, now, None, away)
    hour = dt_util.as_local(home).hour
    assert day.hours[hour - 1] == 0.5
    assert day.hours[hour] == 2.0
    totals = {date(2026, 12, d): 48.0 for d in range(1, 11)}
    late = Away(None, rows)
    normal = month_energy(profile, now, 0.0, 0.0, totals, 1.0)
    empty = month_energy(profile, now, 0.0, 0.0, totals, 1.0, None, late)
    assert empty.kwh == pytest.approx(normal.kwh / 4, abs=0.2)


def test_tier_uses_away_peak_for_days_away():
    now = at("2026-12-20 12:00+01:00")
    history = {date(2026, 11, d): 8.0 for d in range(1, 15)}
    rows = dict.fromkeys(range(24), (0.5, 1.0))
    args = ({"2026-12-01": 1.0}, 1.0, now, history, [2, 5, 10], [100, 200, 300])
    assert tier_forecast(*args).average_p50 == 8.0
    assert tier_forecast(*args, away=Away(None, rows)).average_p50 < 1.0


def test_away_rows_need_six_hours():
    now = at("2026-12-20 12:00+01:00")
    left = now - timedelta(hours=4)
    assert away_rows(hours(left, now, 0.5), left, now) is None


async def test_changed_away_temperature_applies_at_once(hass, away, setpoints, freezer):  # noqa: F811
    set_heater(hass, "climate.bad", "heat", current=15.0, target=21.0)
    await run(hass, freezer, away, 3)
    assert ("temp", "climate.bad", 16.0) in setpoints
    hass.config_entries.async_update_entry(
        away,
        options={
            **away.options,
            "vacation_devices": {"climate.bad": {"type": "heater", "temp": 14.0}},
        },
    )
    await hass.async_block_till_done()
    await run(hass, freezer, away, 3)
    assert ("temp", "climate.bad", 14.0) in setpoints


async def send(hass, client, entry, **msg):
    await client.send_json_auto_id(
        {"type": "effektstyring/vacation", "entry_id": entry.entry_id, **msg}
    )
    reply = await client.receive_json()
    await hass.async_block_till_done()
    return reply


async def save(hass, client, entry, **changes):
    await client.send_json_auto_id(
        {"type": "effektstyring/setup", "entry_id": entry.entry_id, "changes": changes}
    )
    reply = await client.receive_json()
    await hass.async_block_till_done()
    return reply


async def test_setup_from_panel(hass, away, hass_ws_client):
    client = await hass_ws_client(hass)
    set_heater(hass, PUMP, "heat", current=21.0, target=22.0)
    # Flere valg lagres samlet, med én omstart
    before = away.runtime_data
    ok = await save(
        hass,
        client,
        away,
        vacation_extra=[PUMP],
        vacation_keyword=" hytta ",
        vacation_calendar="calendar.a",
        vacation_persons=["person.a"],
        vacation_proximity=["sensor.a_distance"],
    )
    assert ok["success"], ok
    assert away.data["vacation_extra"] == [PUMP]
    assert away.data["vacation_keyword"] == "hytta"
    # Lastet på nytt, og turen pågår fortsatt
    c = away.runtime_data
    assert c is not before
    assert PUMP in c.vacation.entities()
    assert c.vacation.away_now(dt_util.utcnow())
    assert PUMP in c.floors
    # Som varmepumpe er den ikke med i gulvvarmen. Det gjelder uten omstart
    ok = await send(
        hass, client, away, action="device", entity_id=PUMP, device_type="pump"
    )
    assert ok["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert away.runtime_data is c
    assert c.vacation.device(PUMP)["type"] == "pump"
    assert c.vacation.device(PUMP)["temp"] == 17.0
    assert PUMP not in c.floors
    await send(hass, client, away, action="device", entity_id=PUMP, device_type="floor")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert away.runtime_data is c
    assert PUMP in c.floors
    for field, value in (
        ("vacation_extra", ["light.stue"]),
        ("vacation_extra", ["climate.bad"]),
        ("vacation_calendar", ["calendar.a"]),
        ("vacation_persons", "sensor.a"),
    ):
        bad = await save(hass, client, away, **{field: value})
        assert not bad["success"], field
    # Bare kalenderen: tomme felt fjernes
    ok = await save(
        hass,
        client,
        away,
        vacation_extra=[],
        vacation_persons=[],
        vacation_proximity=[],
    )
    assert ok["success"]
    assert not {"vacation_extra", "vacation_persons", "vacation_proximity"} & set(
        away.data
    )
    assert away.data["vacation_calendar"] == "calendar.a"
    assert away.runtime_data.vacation.away_now(dt_util.utcnow())


async def test_removed_thermostat_gets_its_heat_back(
    hass,
    away,
    setpoints,  # noqa: F811
    freezer,
):
    set_heater(hass, PUMP, "heat", current=21.0, target=22.0)
    before = dict(away.data)
    hass.config_entries.async_update_entry(
        away, data={**before, "vacation_extra": [PUMP]}
    )
    await hass.async_block_till_done()
    await run(hass, freezer, away, 2)
    assert PUMP in away.runtime_data.vacation.applied
    hass.config_entries.async_update_entry(away, data=before)
    await hass.async_block_till_done()
    await run(hass, freezer, away, 2)
    assert PUMP not in away.runtime_data.vacation.applied
    assert ("temp", PUMP, 22.0) in setpoints


async def test_untracked_saving_goes_to_the_rest(hass, away, freezer):
    vac = away.runtime_data.vacation
    await step(hass, freezer, away, seconds=660)
    vac.saving["by"]["sensor.borte"] = 10.0
    by = vac.saving_summary()["by"]
    assert "sensor.borte" not in by
    assert sum(by.values()) == pytest.approx(72.0)
