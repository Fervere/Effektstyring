"""Tester for ladeplanen «Klar til avreise» med pris per kvarter."""

from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.effektstyring.car_plan import choose_slots, merge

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
