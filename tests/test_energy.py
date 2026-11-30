"""Tester for husets energi rettet etter måleren."""

from datetime import timedelta

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.effektstyring.const import DEFAULTS, DOMAIN
from custom_components.effektstyring.energy import EnergyCounter

from .conftest import set_heater, set_power


def test_catches_up_with_meter():
    e = EnergyCounter()
    e.meter(1000.0)
    for _ in range(60):
        e.add(0.05)  # 3 kWh målt fra effekten
    assert round(e.total, 6) == 3.0
    e.meter(1003.6)  # måleren sier 3,6
    assert e.deviation == -0.6
    for _ in range(60):
        e.add(0.05)
    # Etter en time: 3 + 3 + 0,6
    assert round(e.total, 6) == 6.6
    assert round(e.debt, 6) == 0


def test_never_goes_backwards_when_ahead():
    e = EnergyCounter()
    e.meter(500.0)
    for _ in range(60):
        e.add(0.05)
    e.meter(502.0)  # vi er 1 kWh foran
    last = e.total
    for _ in range(120):
        e.add(0.05)
        assert e.total >= last
        last = e.total
    # Halv fart til den er tatt igjen: 1 kWh trukket fra over 40 minutter
    assert round(e.total, 6) == 3.0 + 6.0 - 1.0
    assert round(e.debt, 6) == 0


def test_new_meter_and_restore():
    e = EnergyCounter()
    e.meter(800.0)
    e.add(1.0)
    e.meter(10.0)  # ny måler: starter sammenligningen på nytt
    assert e.debt == 0 and e.meter_base == 10.0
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
    # Måleren melder mer enn vi har talt: tas igjen over neste time
    hass.states.async_set("sensor.han", "1005.0", {"unit_of_measurement": "kWh"})
    for i in range(70):
        freezer.tick(timedelta(seconds=60))
        set_power(hass, "sensor.hus", 6000 + i % 2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    state = hass.states.get("sensor.effektstyring_husets_energi")
    assert state.attributes["state_class"] == "total_increasing"
    target = c.energy.total_base + 5.0 + 0.1 * 70
    assert abs(c.energy.total - target) < 0.2
