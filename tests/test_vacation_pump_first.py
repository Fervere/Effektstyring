"""Varmepumpen starter før ovnene i rommene den når."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest

from .conftest import set_heater
from .test_heaterlist import setup_list
from .test_vacation import run, setpoints  # noqa: F401 - setpoints er et testoppsett

PUMP = "climate.varmepumpe"
HEATER = "climate.stue"
END = "2026-12-20 12:00:00+01:00"


@pytest.fixture
async def away(hass, calls, setpoints, freezer):  # noqa: F811
    """Borte: ovnen trenger 3,5 timer (kl. 8:30), pumpen 0,5 (kl. 11:30)."""
    freezer.move_to("2026-12-18 08:00:00+01:00")
    set_heater(hass, PUMP, "heat", current=22.0, target=22.0)
    entry = await setup_list(
        hass,
        calls,
        data={"vacation_extra": [PUMP]},
        vacation_devices={
            PUMP: {"type": "pump", "action": "lower"},
            HEATER: {"type": "heater", "action": "lower", "pumped": True},
        },
    )
    vac = entry.runtime_data.vacation
    vac.add_trip("Hytta", dt_util.utcnow(), dt_util.parse_datetime(END))
    await run(hass, freezer, entry, 2)
    assert {PUMP, HEATER} <= set(vac.applied)
    set_heater(hass, PUMP, "heat", current=22.0, target=17.0)
    set_heater(hass, HEATER, "off", current=16.0, target=16.0)
    await run(hass, freezer, entry, 1)
    return entry


def options(hass, entry, **new):
    hass.config_entries.async_update_entry(entry, options={**entry.options, **new})


async def test_pump_starts_three_hours_before(hass, away, setpoints, freezer):  # noqa: F811
    vac = away.runtime_data.vacation
    freezer.move_to("2026-12-20 05:20:00+01:00")
    await run(hass, freezer, away, 2)
    assert PUMP in vac.applied
    row = next(r for r in vac.plan(dt_util.utcnow()) if r["entity_id"] == PUMP)
    assert dt_util.parse_datetime(row["up"]) == dt_util.parse_datetime(
        "2026-12-20 05:30:00+01:00"
    )
    freezer.move_to("2026-12-20 05:31:00+01:00")
    await run(hass, freezer, away, 2)
    assert PUMP not in vac.applied
    assert ("temp", PUMP, 22.0) in setpoints
    assert HEATER in vac.applied
    # Pumpen har varmet rommet til 19: ovnen venter til kl. 10:18, ikke 8:30
    set_heater(hass, HEATER, "off", current=19.0, target=16.0)
    freezer.move_to("2026-12-20 09:00:00+01:00")
    await run(hass, freezer, away, 2)
    assert HEATER in vac.applied
    assert PUMP not in vac.applied  # senkes ikke igjen
    freezer.move_to("2026-12-20 10:20:00+01:00")
    await run(hass, freezer, away, 2)
    assert HEATER not in vac.applied


@pytest.mark.parametrize("why", ["lead", "room", "keep"])
async def test_no_head_start(hass, away, freezer, why):
    vac = away.runtime_data.vacation
    devices = away.options["vacation_devices"]
    if why == "lead":
        options(hass, away, vacation_pump_lead_h=0)
    else:
        change = {"pumped": False} if why == "room" else {"action": "keep"}
        options(
            hass,
            away,
            vacation_devices={**devices, HEATER: {**devices[HEATER], **change}},
        )
    freezer.move_to("2026-12-20 11:00:00+01:00")
    await run(hass, freezer, away, 2)
    assert PUMP in vac.applied


async def test_no_head_start_when_home_early(hass, away):
    vac = away.runtime_data.vacation
    trip = vac.active(dt_util.utcnow())
    vac.eta = dt_util.utcnow() + timedelta(hours=5)
    assert vac.up_at(PUMP, trip) == vac.eta - timedelta(hours=0.5)
    vac.eta = None
    assert vac.up_at(PUMP, trip) < trip.end - timedelta(hours=6)


async def test_choose_room_from_panel(hass, away, hass_ws_client):
    client = await hass_ws_client(hass)

    async def send(**msg):
        await client.send_json_auto_id(
            {
                "type": "effektstyring/vacation",
                "entry_id": away.entry_id,
                "action": "device",
                "entity_id": HEATER,
                **msg,
            }
        )
        assert (await client.receive_json())["success"]
        await hass.async_block_till_done()
        return away.runtime_data.vacation.device(HEATER)

    assert (await send(temp=15))["pumped"]  # valget beholdes
    assert not (await send(pumped=False))["pumped"]
    assert (await send(pumped=True))["pumped"]
    # Gulvvarme starter for tidlig til at pumpen skal gå foran den
    assert not (await send(device_type="floor"))["pumped"]
