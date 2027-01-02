"""Ovnene deler effektgrensen når huset varmes opp til hjemkomst."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest

from .conftest import set_heater
from .test_heaterlist import H, setup_list
from .test_vacation import run, setpoints  # noqa: F401 - setpoints er et testoppsett

END = "2026-12-20 12:00:00+01:00"


@pytest.fixture
async def cold(hass, calls, setpoints, freezer):  # noqa: F811
    """Fire ovner på 1000 W trenger 3 timer hver. Listen har plass til to."""
    freezer.move_to("2026-12-18 08:00:00+01:00")
    entry = await setup_list(hass, calls, list_boost_vacation_pct=0)
    vac = entry.runtime_data.vacation
    vac.add_trip("Hytta", dt_util.utcnow(), dt_util.parse_datetime(END))
    await run(hass, freezer, entry, 2)
    assert set(vac.applied) == set(H)
    for h in H:
        set_heater(hass, h, "off", current=16.0, target=16.0)
    await run(hass, freezer, entry, 1)
    return entry


def up(vac, entity_id):
    trip = vac.active(dt_util.utcnow())
    zone = dt_util.parse_datetime(END).tzinfo
    return vac.up_at(entity_id, trip).astimezone(zone).strftime("%H:%M")


async def test_start_counts_the_others(hass, cold):
    """Fire ovner à 3 timer, to om gangen: 6 timer og en halv time margin."""
    vac = cold.runtime_data.vacation
    assert {up(vac, h) for h in H} == {"05:30"}
    # Tre er nesten varme: den siste får nok plass og starter etter egen tid
    for h in H[1:]:
        set_heater(hass, h, "off", current=20.9, target=16.0)
    await hass.async_block_till_done()
    assert up(vac, H[0]) == "08:30"
    assert up(vac, H[1]) > "11:00"


async def test_higher_limit_starts_later(hass, cold):
    """Plass til alle fire på en gang: hver starter etter sin egen tid."""
    hass.config_entries.async_update_entry(
        cold, options={**cold.options, "list_boost_vacation_pct": 50}
    )
    await hass.async_block_till_done()
    vac = cold.runtime_data.vacation
    assert {up(vac, h) for h in H} == {"08:30"}


async def test_count_limit(hass, cold):
    vac = cold.runtime_data.vacation
    hass.config_entries.async_update_entry(
        cold, options={**cold.options, "list_limit": "count", "list_count": 1}
    )
    await hass.async_block_till_done()
    vac = cold.runtime_data.vacation
    assert vac.warm_hours(H[0]) == pytest.approx(12.5)


async def test_next_starts_when_there_is_room(hass, cold, freezer):
    vac = cold.runtime_data.vacation
    for i, h in enumerate(H):
        set_heater(hass, h, "off", current=17.0 + i, target=16.0)
    await hass.async_block_till_done()
    trip = vac.active(dt_util.utcnow())
    starts = {h: vac.up_at(h, trip) for h in H}
    first, second, third, last = sorted(H, key=starts.get)
    # Ingen har startet: det er ledig effekt, men det er ikke tid ennå
    freezer.move_to(starts[first] - (starts[second] - starts[first]))
    await run(hass, freezer, cold, 1)
    assert set(vac.applied) == set(H)
    # Den første starter. Nummer to venter: det er lenge til den trengs
    freezer.move_to(starts[first])
    await run(hass, freezer, cold, 4)
    assert set(vac.applied) == {second, third, last}
    # En time før egen tid får den resten av plassen
    freezer.move_to(starts[second] - timedelta(minutes=58))
    await run(hass, freezer, cold, 4)
    assert dt_util.utcnow() < starts[second]
    assert set(vac.applied) == {third, last}
    assert set(cold.runtime_data.heater_list.on) == {first, second}
    # Begge er på: den tredje får ikke plass før en av dem er varm
    freezer.move_to(starts[third] - timedelta(minutes=50))
    await run(hass, freezer, cold, 1)
    assert third in vac.applied
    set_heater(hass, second, "off", current=21.2, target=21.0)
    await run(hass, freezer, cold, 3)
    assert dt_util.utcnow() < starts[third]
    assert third not in vac.applied
    assert last in vac.applied


async def test_learns_only_time_switched_on(hass, cold, freezer):
    """Står ovnen i kø, skal den ikke læres som treg."""
    vac = cold.runtime_data.vacation
    now = dt_util.utcnow()
    h = H[0]
    hass.config_entries.async_update_entry(
        cold, options={**cold.options, "list_budget_w": 0}
    )
    vac._episodes[h] = {
        "kind": "heat",
        "t0": now.isoformat(),
        "temp0": 16.0,
        "target": 21.0,
    }
    for _ in range(60):  # i kø
        freezer.tick(60)
        vac._learn_step(dt_util.utcnow())
    set_heater(hass, h, "heat", current=16.0, target=21.0)
    for _ in range(60):  # på
        freezer.tick(60)
        vac._learn_step(dt_util.utcnow())
    set_heater(hass, h, "heat", current=21.0, target=21.0)
    freezer.tick(1)
    vac._learn_step(dt_util.utcnow())
    assert vac.learned[h]["heat"] == pytest.approx(5.0, abs=0.1)
