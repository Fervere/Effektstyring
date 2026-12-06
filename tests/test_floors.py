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


async def _overlap(hass, alt, now):
    """A varmer, B starter 10 min etter og senkes."""
    hass.states.async_set(PA, "750")
    await alt.async_step(now, True)
    now += timedelta(minutes=10)
    hass.states.async_set(PB, "850")
    await alt.async_step(now, True)
    hass.states.async_set(PB, "0")
    return now


async def test_restart_remembers_lowered_setpoint(hass):
    alt, log = await setup(hass)
    now = await _overlap(hass, alt, dt_util.utcnow())
    assert alt.normal(B) == 23.0
    # Omstart: lagret og lest inn i en ny
    alt2 = FloorAlternator(hass, {A: PA, B: PB})
    alt2.restore(alt.as_dict())
    assert alt2.normal(B) == 23.0
    # Sensorene er borte en stund etter omstart: ingen endring, ingen falsk læring
    hass.states.async_set(PA, "unavailable")
    now += timedelta(minutes=1)
    await alt2.async_step(now, True)
    assert alt2.normal(B) == 23.0
    assert alt2.floors[A].runs == []
    # A melder at den er ferdig: B får 23 tilbake
    hass.states.async_set(PA, "0")
    for _ in range(3):
        now += timedelta(minutes=1)
        await alt2.async_step(now, True)
    assert log[-1] == (B, 23.0)
    assert alt2.normal(B) is None
    # Lenge nede: ventet for lenge, settes tilbake ved første sjekk
    alt3, log3 = alt, log
    now = await _overlap(hass, alt3, now + timedelta(hours=2))
    alt4 = FloorAlternator(hass, {A: PA, B: PB})
    alt4.restore(alt3.as_dict())
    await alt4.async_step(now + timedelta(hours=2), True)
    assert log3[-1] == (B, 23.0)


async def test_slow_thermostat_is_not_a_manual_change(hass):
    alt, log = await setup(hass)
    sent = []

    async def slow(call: ServiceCall) -> None:
        sent.append(call.data["temperature"])  # tilstanden kommer senere

    hass.services.async_register("climate", "set_temperature", slow)
    now = await _overlap(hass, alt, dt_util.utcnow())
    assert sent == [21.0]
    # Effektsensoren endrer seg sekunder etter: settpunktet er fortsatt 23
    now += timedelta(seconds=5)
    await alt.async_step(now, True)
    assert alt.normal(B) == 23.0
    # Termostaten melder aldri: etter 3 min slipper vi taket uten å sette noe
    now += timedelta(minutes=4)
    await alt.async_step(now, True)
    assert alt.normal(B) is None


async def test_failed_command_keeps_state_and_unavailable_thermostat(hass):
    alt, log = await setup(hass)
    now = await _overlap(hass, alt, dt_util.utcnow())
    calls = []

    async def broken(call: ServiceCall) -> None:
        calls.append(call.data["temperature"])
        raise RuntimeError("zigbee borte")

    hass.services.async_register("climate", "set_temperature", broken)
    hass.states.async_set(PA, "0")
    for _ in range(3):
        now += timedelta(minutes=1)
        await alt.async_step(now, True)
    assert calls  # prøvde
    assert alt.normal(B) == 23.0  # husker fortsatt
    # Termostaten utilgjengelig: venter
    hass.states.async_set(B, "unavailable", {})
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert alt.normal(B) == 23.0


async def test_cold_limit_follows_setting(hass):
    alt, log = await setup(hass)
    alt.cold = 0.5
    now = await _overlap(hass, alt, dt_util.utcnow())
    assert alt.normal(B) == 23.0
    floor(hass, B, 21.0, temp=22.4)  # 0,6 under vanlig: over grensen på 0,5
    now += timedelta(minutes=1)
    await alt.async_step(now, True)
    assert log[-1] == (B, 23.0)


async def test_set_normal_while_waiting_and_not(hass):
    alt, log = await setup(hass)
    now = await _overlap(hass, alt, dt_util.utcnow())
    assert alt.normal(B) == 23.0
    # Ny verdi mens B venter: lagres som vanlig, termostaten holdes 2 under
    assert await alt.async_set_normal(B, 24.0)
    assert log[-1] == (B, 22.0)
    assert alt.normal(B) == 24.0
    # A ferdig: B får den nye verdien
    hass.states.async_set(PA, "0")
    for _ in range(2):
        now += timedelta(minutes=1)
        await alt.async_step(now, True)
    assert log[-1] == (B, 24.0)
    # Ikke ventende: settes rett på termostaten, rundet til halve grader
    assert await alt.async_set_normal(A, 22.3)
    assert log[-1] == (A, 22.5)


async def test_swap_after_learned_cooling(hass):
    alt, log = await setup(hass)
    a, b = alt.floors[A], alt.floors[B]
    b.cools = [1.0, 1.0, 1.0]  # 1 °C/t: 0,5 grad på 30 min
    a.runs = [50, 50, 50]
    assert b.swap_after == timedelta(minutes=30)
    now = await _overlap(hass, alt, dt_util.utcnow())
    assert alt.normal(B) == 23.0
    for _ in range(29):
        now += timedelta(minutes=1)
        await alt.async_step(now, True)
    assert alt.normal(A) is None  # ikke byttet ennå
    now += timedelta(minutes=2)
    await alt.async_step(now, True)
    # Byttet: A senket, B tilbake
    assert alt.normal(A) == 24.0
    assert alt.normal(B) is None
    assert (A, 22.0) in log and log[-1] == (B, 23.0)


async def test_cooling_is_learned_from_off_periods(hass):
    alt, _ = await setup(hass)
    now = dt_util.utcnow()
    for _ in range(3):
        floor(hass, B, 23.0, temp=23.0)
        hass.states.async_set(PB, "850")
        await alt.async_step(now, True)
        now += timedelta(minutes=40)
        hass.states.async_set(PB, "0")
        await alt.async_step(now, True)
        now += timedelta(hours=1)
        floor(hass, B, 23.0, temp=21.8)
        hass.states.async_set(PB, "850")
        await alt.async_step(now, True)
        now += timedelta(minutes=1)
    assert alt.floors[B].cool_rate == 1.2
    assert alt.floors[B].swap_after == timedelta(minutes=25)
