"""Gulvvarme som tar hver sin tur, med en fast temperatur."""

from datetime import timedelta

from homeassistant.core import ServiceCall
from homeassistant.util import dt as dt_util

from custom_components.effektstyring.floors import FloorAlternator

A, B = "climate.bad_a", "climate.bad_b"
PA, PB = "sensor.a_w", "sensor.b_w"


def floor(hass, entity_id, setpoint, temp=22.0):
    hass.states.async_set(
        entity_id, "heat", {"temperature": setpoint, "current_temperature": temp}
    )


def temp(hass, entity_id, value):
    old = hass.states.get(entity_id)
    hass.states.async_set(
        entity_id, old.state, {**old.attributes, "current_temperature": value}
    )


async def setup(hass, echo=True):
    """echo=False: termostaten melder ikke tilbake før vi gjør det selv."""
    log = []

    async def set_temp(call: ServiceCall) -> None:
        log.append((call.data["entity_id"], call.data["temperature"]))
        if not echo:
            return
        old = hass.states.get(call.data["entity_id"])
        hass.states.async_set(
            old.entity_id,
            old.state,
            {**old.attributes, "temperature": call.data["temperature"]},
        )

    hass.services.async_register("climate", "set_temperature", set_temp)
    floor(hass, A, 24.0, temp=24.0)
    floor(hass, B, 23.0, temp=23.0)
    hass.states.async_set(PA, "0")
    hass.states.async_set(PB, "0")
    alt = FloorAlternator(hass, {A: PA, B: PB})
    now = dt_util.utcnow()
    await alt.async_step(now, True)
    return alt, log, now


async def test_second_waits_then_goes_first(hass):
    alt, log, now = await setup(hass)
    assert alt.normal(A) == 24.0 and alt.normal(B) == 23.0
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    now += timedelta(minutes=10)
    hass.states.async_set(PB, "850")
    await alt.async_step(now, True)
    assert log == [(B, 21.0)]
    assert alt.waiting(B)
    assert alt.normal(B) == 23.0  # den faste temperaturen står
    hass.states.async_set(PB, "0")
    now += timedelta(minutes=5)
    await alt.async_step(now, True)
    assert alt.overlap_today > 0
    # A er ferdig: B tilbake til den faste temperaturen og går først
    hass.states.async_set(PA, "0")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (B, 23.0)
    assert alt.floors[B].priority
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    hass.states.async_set(PA, "750")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (A, 22.0)  # nå venter A


async def test_no_double_lowering_when_thermostat_is_slow(hass):
    """Dagens feil: senket fra et settpunkt som allerede var senket."""
    alt, log, now = await setup(hass, echo=False)
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    for _ in range(5):
        now += timedelta(seconds=20)
        await alt.async_step(now, True)  # termostaten viser fortsatt 23
    assert log == [(B, 21.0)]
    assert alt.normal(B) == 23.0
    # Termostaten melder tilbake, A ferdig: tilbake til 23, ikke lavere
    floor(hass, B, 21.0, temp=23.0)
    hass.states.async_set(PA, "0")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (B, 23.0)
    assert all(value >= 21.0 for _, value in log)


async def test_manual_change_becomes_fixed_and_is_not_overridden(hass):
    alt, log, now = await setup(hass)
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    now += timedelta(minutes=5)
    hass.states.async_set(PB, "850")
    await alt.async_step(now, True)
    assert alt.waiting(B)
    # Noen setter 25 på termostaten mens den venter
    now += timedelta(minutes=5)
    floor(hass, B, 25.0, temp=22.0)
    await alt.async_step(now, True)
    assert alt.normal(B) == 25.0
    assert not alt.waiting(B)
    # Begge varmer, men B ble justert for hånd: A venter (ikke B igjen)
    assert log[-1] == (A, 22.0)
    assert alt.waiting(A)
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert not alt.waiting(B)
    # B er ferdig: senkes som vanlig neste gang
    hass.states.async_set(PB, "0")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert not alt.floors[B].free


async def test_set_from_panel_while_waiting(hass):
    alt, log, now = await setup(hass)
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert await alt.async_set_normal(B, 24.0)
    assert log[-1] == (B, 22.0)  # venter fortsatt, nå 2 under 24
    assert alt.normal(B) == 24.0
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert alt.normal(B) == 24.0


async def test_cold_and_max_wait_release(hass):
    alt, log, now = await setup(hass)
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert alt.waiting(B)
    # For kaldt: slippes inn
    temp(hass, B, 21.5)
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert not alt.waiting(B)
    assert (B, 23.0) in log
    # Lenge nok: ventetiden er lært fra nedkjølingen
    alt.floors[B].cools = [1.0, 1.0, 1.0]  # 0,5° tar 30 min
    assert alt.floors[B].max_wait == timedelta(minutes=30)


async def test_waited_long_enough_swaps(hass):
    alt, log, now = await setup(hass)
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    now += timedelta(minutes=31)
    await alt.async_step(now, True)
    assert log[-1] == (A, 22.0)  # B har forrang: A venter
    assert alt.waiting(A) and not alt.waiting(B)


async def test_learns_run_off_and_cooling(hass):
    alt, log, now = await setup(hass)
    learned = []
    alt.on_learn = lambda e, m: learned.append((e, m))
    for _ in range(3):
        hass.states.async_set(PA, "750")
        temp(hass, A, 23.0)
        await alt.async_step(now, True)
        now += timedelta(minutes=40)
        hass.states.async_set(PA, "0")
        temp(hass, A, 24.0)
        await alt.async_step(now, True)
        now += timedelta(minutes=60)
    hass.states.async_set(PA, "750")
    temp(hass, A, 23.0)
    await alt.async_step(now, True)
    f = alt.floors[A]
    assert f.expected_run == 40.0
    assert f.expected_off == 60.0
    assert f.cool_rate == 1.0
    assert learned[-1] == (A, 40.0)


async def test_restart_remembers_fixed_and_waiting(hass):
    alt, log, now = await setup(hass)
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    data = alt.as_dict()
    again = FloorAlternator(hass, {A: PA, B: PB})
    again.restore(data)
    assert again.normal(B) == 23.0 and again.waiting(B)
    now += timedelta(minutes=1)
    await again.async_step(now, True)
    assert again.normal(B) == 23.0  # 21 på termostaten er vår senking


async def test_old_storage_and_vacation(hass):
    alt, log, now = await setup(hass)
    alt.restore({"floors": {B: {"restore": 23.0, "lowered_to": 21.0}}})
    assert alt.normal(B) == 23.0
    # Ferien styrer B: vi rører den ikke, og tar ikke ferietemperaturen
    floor(hass, B, 16.0)
    await alt.async_step(now, True, {B})
    assert alt.normal(B) == 23.0
    floor(hass, B, 23.0)
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert alt.normal(B) == 23.0


async def test_disabled_restores(hass):
    alt, log, now = await setup(hass)
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert alt.waiting(B)
    now += timedelta(minutes=1)
    await alt.async_step(now, False)
    assert not alt.waiting(B)
    assert log[-1] == (B, 23.0)
