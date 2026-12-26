"""Pause mellom kommandoer til termostatene."""

import asyncio

import pytest

from custom_components.effektstyring import pacer

from .conftest import set_heater
from .test_heaterlist import setup_list


@pytest.fixture
def gap(monkeypatch, no_command_gap):
    """Kort, men målbar pause."""
    monkeypatch.setattr(pacer, "COMMAND_GAP", 0.05)


@pytest.fixture
async def sent(hass, calls, gap):
    """Når hver kommando ble sendt."""
    entry = await setup_list(hass, calls)
    c = entry.runtime_data
    times = []

    async def handle(call):
        times.append(asyncio.get_running_loop().time())

    for service in ("turn_on", "turn_off", "set_temperature"):
        hass.services.async_register("climate", service, handle)
    rooms = list(c.heaters)
    for room in rooms:
        set_heater(hass, room, "heat")
    return c, rooms, times


async def test_commands_are_spread_out(sent):
    c, rooms, times = sent
    assert len(rooms) >= 3
    assert await c.async_command(rooms, "turn_off") == []
    assert len(times) >= len(rooms)
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert min(gaps) >= 0.045


async def test_emergency_does_not_wait(sent):
    c, rooms, times = sent
    await c.async_command(rooms, "turn_off", hard=True)
    assert times[-1] - times[0] < 0.04


async def test_fire_lets_waiting_commands_through(sent):
    c, rooms, times = sent
    c.pacer.rush = True
    await c.async_command(rooms, "turn_off")
    assert times[-1] - times[0] < 0.04
