"""Berederen på ferie: bare i billige timer."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest

from .test_car_plan import _nordpool
from .test_extras import full_entry, tick  # noqa: F401 - fikstur

BOILER = "input_boolean.bereder"


def options(hass, entry, **values):
    hass.config_entries.async_update_entry(entry, options={**entry.options, **values})


def local(moment):
    return dt_util.as_local(moment).strftime("%d %H:%M")


async def at(hass, freezer, when):
    """Gå til et tidspunkt, og la styringen få noen steg."""
    freezer.move_to(when)
    for _ in range(3):
        await tick(hass, freezer)


@pytest.fixture
async def cheap(hass, full_entry, freezer):  # noqa: F811
    """På ferie fra onsdag kveld, med «Bare billige timer»."""
    hass.states.async_set("sensor.lader_status", "disconnected")
    options(hass, full_entry, vacation_water="cheap")
    now = dt_util.utcnow()
    full_entry.runtime_data.vacation.add_trip("Hytta", now, now + timedelta(days=12))
    return full_entry


async def test_night_only_without_spot(hass, cheap, freezer):
    water = cheap.runtime_data.load.water
    await at(hass, freezer, "2026-12-03 01:00:00+01:00")
    assert hass.states.get(BOILER).state == "on"
    assert water.reason == "vacation_cheap"
    # Varmer fortsatt kl. 06: slås av med en gang, ikke først når den er full
    hass.states.async_set("sensor.bereder_w", "2000", {"unit_of_measurement": "W"})
    await at(hass, freezer, "2026-12-03 06:00:05+01:00")
    assert hass.states.get(BOILER).state == "off"
    assert water.reason == "vacation_wait"
    hass.states.async_set("sensor.bereder_w", "0", {"unit_of_measurement": "W"})
    await at(hass, freezer, "2026-12-03 13:00:00+01:00")
    assert hass.states.get(BOILER).state == "off"
    # Fridag: hele døgnet har nattpris, men den går likevel bare om natten
    hass.states.async_set("binary_sensor.arbeidsdag", "off")
    await at(hass, freezer, "2026-12-05 13:00:00+01:00")
    assert hass.states.get(BOILER).state == "off"
    await at(hass, freezer, "2026-12-05 22:00:05+01:00")
    assert hass.states.get(BOILER).state == "on"


async def test_cheapest_hours_with_spot(hass, cheap, freezer):
    c = cheap.runtime_data
    freezer.move_to("2026-12-03 00:30:00+01:00")
    now = dt_util.utcnow()
    unit = {"unit_of_measurement": "NOK/kWh"}
    today = _nordpool(now, range(11, 15))
    hass.states.async_set("sensor.nordpool", "1.5", {**unit, "raw_today": today})
    hass.config_entries.async_update_entry(
        cheap,
        data={**cheap.data, "spot_sensor": "sensor.nordpool"},
        options={
            **cheap.options,
            "price_agreement": "spot",
            "vacation_water_cheap_h": 4,
        },
    )
    await hass.async_block_till_done()
    c = cheap.runtime_data
    water = c.load.water
    blocks = [(local(s), local(e)) for s, e in water.cheap_blocks(now)]
    assert blocks == [("03 11:00", "03 15:00")]
    await at(hass, freezer, "2026-12-03 02:00:00+01:00")
    assert hass.states.get(BOILER).state == "off"  # natt, men ikke billigst
    await at(hass, freezer, "2026-12-03 12:00:00+01:00")
    assert hass.states.get(BOILER).state == "on"
    # Valget ligger fast gjennom døgnet, og morgendagen kommer i tillegg
    tomorrow = _nordpool(now + timedelta(days=1), range(2, 6))
    hass.states.async_set(
        "sensor.nordpool",
        "1.5",
        {**unit, "raw_today": today, "raw_tomorrow": tomorrow},
    )
    await at(hass, freezer, "2026-12-03 15:00:05+01:00")
    assert hass.states.get(BOILER).state == "off"
    shown = c.vacation.summary(dt_util.utcnow())["water"]
    assert shown["spot"]
    assert [local(dt_util.parse_datetime(s)) for s, _e in shown["blocks"]] == [
        "03 11:00",
        "04 02:00",
    ]
    # Prisene mangler: natten brukes
    hass.states.async_set("sensor.nordpool", "unavailable")
    await at(hass, freezer, "2026-12-03 23:00:00+01:00")
    assert hass.states.get(BOILER).state == "on"


async def test_fill_before_return_only_when_not_warm(hass, cheap, freezer):
    vac = cheap.runtime_data.vacation
    end = vac.trips[0].end
    before = end - timedelta(hours=3)
    # Full i natt: ingen ekstra fylling i en dyr time
    vac.water["last_full"] = (end - timedelta(hours=20)).isoformat()
    assert vac.water_hold(before) == "cheap"
    # Ikke full det siste døgnet: fylles før hjemkomst
    vac.water["last_full"] = (end - timedelta(hours=40)).isoformat()
    assert vac.water_hold(end - timedelta(hours=10)) == "cheap"
    assert vac.water_hold(before) == "boost"
    assert vac.water["boost"]["why"] == "return"


async def test_full_tank_is_remembered(hass, cheap, freezer):
    vac = cheap.runtime_data.vacation
    await at(hass, freezer, "2026-12-03 01:00:00+01:00")
    assert not vac.water.get("last_full")
    for _ in range(35):  # på uten å trekke strøm: termostaten har brutt
        await tick(hass, freezer)
    assert vac.water["last_full"]
    assert hass.states.get(BOILER).state == "on"


async def test_as_usual_after_vacation(hass, cheap, freezer):
    c = cheap.runtime_data
    await at(hass, freezer, "2026-12-03 13:00:00+01:00")
    assert c.load.water.reason == "vacation_wait"
    c.vacation.stop_now()
    await tick(hass, freezer)
    assert not c.load.water.reason.startswith("vacation")
