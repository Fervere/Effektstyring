"""Gulvvarme som tar hver sin tur."""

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


async def setup(hass):
    log = []

    async def set_temp(call: ServiceCall) -> None:
        log.append((call.data["entity_id"], call.data["temperature"]))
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
    return FloorAlternator(hass, {A: PA, B: PB}), log


async def test_second_floor_waits_and_goes_first_next(hass):
    alt, log = await setup(hass)
    now = dt_util.utcnow()
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    now += timedelta(minutes=10)
    hass.states.async_set(PB, "850")
    await alt.async_step(now, True)
    # B startet sist og A ventes ferdig om ca. 40 min: B venter
    assert log == [(B, 21.0)]
    assert alt.normal(B) == 23.0
    hass.states.async_set(PB, "0")
    for _ in range(5):
        now += timedelta(minutes=1)
        await alt.async_step(now, True)
    assert alt.overlap_today > 0
    # A bryter: B får settpunktet tilbake og prioritet
    hass.states.async_set(PA, "0")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (B, 21.0)  # effekten får falle først
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (B, 23.0)
    assert alt.floors[B].priority
    # B går, så starter A: nå er det A som venter
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    hass.states.async_set(PA, "750")
    now += timedelta(minutes=10)
    await alt.async_step(now, True)
    assert log[-1] == (A, 22.0)


async def test_cold_floor_and_long_wait_released(hass):
    alt, log = await setup(hass)
    now = dt_util.utcnow()
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=10)
    await alt.async_step(now, True)
    assert alt.normal(B) == 23.0
    hass.states.async_set(PB, "0")
    # Gulvet blir kaldt: får gå
    floor(hass, B, 21.0, temp=21.8)
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (B, 23.0)
    assert alt.normal(B) is None


async def test_manual_change_and_disable(hass):
    alt, log = await setup(hass)
    now = dt_util.utcnow()
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=10)
    await alt.async_step(now, True)
    hass.states.async_set(PB, "0")
    # Noen setter B selv: vi lar den være
    floor(hass, B, 25.0, temp=25.0)
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert alt.normal(B) is None
    assert log == [(B, 21.0)]
    # Av i innstillingene: alt settes tilbake
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert alt.normal(B) == 25.0
    await alt.async_step(now + timedelta(minutes=1), False)
    assert log[-1] == (B, 25.0)
    assert alt.normal(B) is None


async def test_learns_run_and_does_not_wait_for_long_runner(hass):
    alt, log = await setup(hass)
    now = dt_util.utcnow()
    # A pleier å gå i 2 timer
    alt.floors[A].runs = [120, 120, 120]
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "850")
    now += timedelta(minutes=10)
    await alt.async_step(now, True)
    assert log == []  # A er ikke ferdig på lenge: begge får gå
    # Lagring
    data = alt.as_dict()
    alt2 = FloorAlternator(hass, {A: PA, B: PB})
    alt2.restore(data)
    assert alt2.floors[A].runs == [120, 120, 120]
    assert alt2.floors[B].peak == 850


async def test_learn_note_on_new_run(hass):
    alt, _ = await setup(hass)
    seen = []
    alt.on_learn = lambda e, m: seen.append((e, m))
    now = dt_util.utcnow()
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    hass.states.async_set(PA, "0")
    await alt.async_step(now + timedelta(minutes=40), True)
    assert alt.floors[A].runs == [40.0]
    assert seen == [(A, 50.0)]  # første læring: startverdien til tre perioder


async def test_planned_hold_only_when_start_falls_in_run(hass):
    alt, log = await setup(hass)
    now = dt_util.utcnow()
    a, b = alt.floors[A], alt.floors[B]
    a.runs = [50, 50, 50]
    b.offs = [60, 60, 60]
    # B stoppet for 20 min siden: ventes å starte om 40 min
    await alt.async_step(now, True)
    b.since = now - timedelta(minutes=20)
    hass.states.async_set(PA, "750")
    now += timedelta(seconds=10)
    await alt.async_step(now, True)
    assert log == []  # 40 min til B ventes: for tidlig å gjøre noe
    now += timedelta(minutes=31)
    await alt.async_step(now, True)
    assert log == []  # pausen er helt stabil: senkes først rett før
    now += timedelta(minutes=7, seconds=30)
    await alt.async_step(now, True)
    assert log == [(B, 21.0)]  # under 2 min til ventet start: senket én gang
    # A ferdig: B får tilbake settpunktet med en gang effekten har falt
    hass.states.async_set(PA, "0")
    now += timedelta(seconds=10)
    await alt.async_step(now, True)
    assert log[-1] == (B, 21.0)
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (B, 23.0)
    assert len(log) == 2


async def test_buffer_and_lead_follow_spread(hass):
    alt, _ = await setup(hass)
    a = alt.floors[A]
    assert a.run_buffer == timedelta(minutes=5)  # ikke lært
    a.runs = [50, 50, 51, 49, 50]
    assert a.run_buffer == timedelta(minutes=1)  # stabil: lite luft
    a.runs = [40, 50, 60, 45, 55]
    assert a.run_buffer == timedelta(minutes=10)  # varierer mye: mer luft
    a.offs = [60, 62, 58, 61, 59]
    assert a.lead == timedelta(minutes=2)


async def test_no_hold_when_start_is_after_run(hass):
    alt, log = await setup(hass)
    now = dt_util.utcnow()
    a, b = alt.floors[A], alt.floors[B]
    a.runs = [50, 50, 50]
    b.offs = [120, 120, 120]
    await alt.async_step(now, True)
    b.since = now - timedelta(minutes=50)  # ventes om 70 min, etter A + luft
    hass.states.async_set(PA, "750")
    for _ in range(50):
        now += timedelta(minutes=1)
        await alt.async_step(now, True)
    assert log == []
