"""Tester for husets energi rettet etter måleren."""

from datetime import timedelta

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.effektstyring.const import DEFAULTS, DOMAIN
from custom_components.effektstyring.energy import EnergyCounter

from .conftest import set_heater, set_power


def test_jumps_up_to_meter():
    e = EnergyCounter()
    e.boundary()
    e.meter(1000.0)
    for _ in range(60):
        e.add(0.05)  # 3 kWh målt fra effekten
    e.boundary()  # timeskifte
    e.add(0.01)  # litt av den nye timen før måleren melder
    e.meter(1003.6)  # måleren sier 3,6 for timen som gikk
    assert round(e.total, 6) == 3.61
    assert e.deviation == 0
    assert round(e.jumped, 6) == 0.6


def test_slows_down_when_ahead_and_never_backwards():
    e = EnergyCounter()
    e.boundary()
    e.meter(500.0)
    for _ in range(60):
        e.add(0.05)
    e.boundary()
    e.meter(502.0)  # vi er 1 kWh foran
    assert e.deviation == 1.0
    last = e.total
    for _ in range(60):
        e.add(0.05)
        assert e.total >= last
        last = e.total
    # Halv fart til 1 kWh er telt bort (40 minutter), så full fart
    assert round(e.total, 6) == 3.0 + 3.0 - 1.0
    assert e.deviation == 0


def test_restart_late_in_hour_is_not_counted_as_ahead():
    e = EnergyCounter()
    e.boundary()
    e.meter(100.0)
    e.add(4.0)  # 11:00-11:59
    # Nede 11:59-12:30: forrige time fullføres, timeskiftet, så 12:00-12:30 estimert
    e.add(0.1)
    e.boundary()
    e.add(2.5)
    e.meter(104.0)  # måleren for 11-12 (litt under det vi estimerte)
    assert e.deviation == 0.1  # bare avviket for timen, ikke 12:00-12:30
    assert round(e.total, 6) == 6.6


def test_new_meter_and_restore():
    e = EnergyCounter()
    e.meter(800.0)
    e.add(1.0)
    e.meter(10.0)  # ny måler: starter sammenligningen på nytt
    assert e.ahead == 0 and e.meter_base == 10.0
    f = EnergyCounter()
    f.restore(e.as_dict())
    assert f.total == e.total and f.meter_base == 10.0


async def test_house_energy_sensor(hass, calls, freezer):
    set_heater(hass, "climate.stue", "off")
    set_power(hass, "sensor.hus", 6000)
    hass.states.async_set("sensor.han", "1000.0", {"unit_of_measurement": "kWh"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        data={
            "heaters": ["climate.stue"],
            "house_power": "sensor.hus",
            "meter_energy": "sensor.han",
        },
        options={**DEFAULTS},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    for i in range(10):
        freezer.tick(timedelta(seconds=60))
        set_power(hass, "sensor.hus", 6000 + i % 2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    before = c.energy.total
    assert before > 0.9  # rundt 1 kWh på 10 minutter (+ estimert før start)
    # Måleren melder mer enn vi har talt: hopper opp med en gang
    hass.states.async_set("sensor.han", "1005.0", {"unit_of_measurement": "kWh"})
    for i in range(70):
        freezer.tick(timedelta(seconds=60))
        set_power(hass, "sensor.hus", 6000 + i % 2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    state = hass.states.get("sensor.effektstyring_husets_energi")
    assert state.attributes["state_class"] == "total_increasing"
    assert c.energy.jumped > 3
    assert c.energy.total > before + 5


def test_restart_across_hour_uses_average_power():
    from datetime import UTC, datetime

    from custom_components.effektstyring.controller import HourMeter

    h = HourMeter()
    t0 = datetime(2026, 12, 1, 11, 0, tzinfo=UTC)
    h.update(t0, 6000)
    h.update(t0 + timedelta(minutes=59), 6000)  # 5,9 kWh
    saved = h.as_dict()
    # Omstart: oppe igjen 12:01 med 2000 W; snittet 4000 W fyller hullet
    r = HourMeter()
    r.restore(saved)
    r.update(datetime(2026, 12, 1, 12, 1, tzinfo=UTC), 2000)
    start, energy, estimated = r.completed
    assert start == t0
    assert abs(energy - (5.9 + 4000 / 60 / 1000)) < 1e-6  # 11:59-12:00 i riktig time
    assert abs(r.energy - 4000 / 60 / 1000) < 1e-6  # 12:00-12:01
    # Neste minutt bruker målt effekt igjen
    r.update(datetime(2026, 12, 1, 12, 2, tzinfo=UTC), 2000)
    assert abs(r.energy - 6000 / 60 / 1000) < 1e-6
