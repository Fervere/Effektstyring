"""På vei hjem før planen: varm opp, spør på telefonen og avslutt når dere er fremme."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.effektstyring.homeward import Homeward

from .conftest import set_heater
from .test_extras import tts_soner
from .test_heaterlist import setup_list
from .test_vacation import run, setpoints  # noqa: F401 - fikstur

SENSOR = "sensor.hjem_a_distance"
STUE = "climate.stue"


def test_closer_needs_distance_and_time():
    start = dt_util.utcnow()

    def drive(*kms, every=5):
        h = Homeward()
        for i, km in enumerate(kms):
            h.add(start + timedelta(minutes=i * every), km)
        return h

    assert drive(44, 39, 34).closer(10)
    assert not drive(60, 52, 44, 36).closer(10)  # for langt unna ennå
    assert not drive(34, 33, 32, 31).closer(10)
    assert not drive(30, 36, 34).closer(10)  # på vei bort
    # Plutselig hjemme: en annen telefon på samme person
    assert not drive(50, 50, 0).closer(1)
    # Bare de siste 20 minuttene teller
    assert not drive(34, 25, 24, 24, 24, 24).closer(10)


@pytest.fixture
async def trip(hass, calls, setpoints, freezer):  # noqa: F811
    """Borte i to døgn, 50 km unna."""
    messages, _ = tts_soner(hass)
    freezer.move_to("2026-12-04 08:00:00+01:00")
    distance(hass, 50)
    entry = await setup_list(
        hass,
        calls,
        data={"vacation_proximity": [SENSOR]},
        notify_to_info=["mobile_app_annen"],
        vacation_notify_to=["mobile_app_bil", "mobile_app_test"],
    )
    entry.messages = messages
    now = dt_util.utcnow()
    entry.runtime_data.vacation.add_trip(
        "Hytta", now - timedelta(days=2), now + timedelta(days=5)
    )
    await run(hass, freezer, entry, 3)
    set_heater(hass, STUE, "off", current=17.0, target=16.0)
    assert STUE in entry.runtime_data.vacation.applied
    return entry


def distance(hass, km):
    hass.states.async_set(SENSOR, str(km * 1000), {"unit_of_measurement": "m"})


async def drive(hass, freezer, entry, *kms):
    for km in kms:
        distance(hass, km)
        await run(hass, freezer, entry, 5)


async def test_coming_home_early_ends_the_vacation(hass, trip, freezer):
    vac = trip.runtime_data.vacation
    await drive(hass, freezer, trip, 46, 41, 36)
    assert vac.eta is None
    await drive(hass, freezer, trip, 32)
    assert vac.eta is not None
    assert STUE not in vac.applied
    asked = [m for m in trip.messages if "På vei hjem" in m["tittel"]]
    assert len(asked) == 1
    # Vanlig varsel til dem som er valgt, uten høyttaler
    assert asked[0]["mottakere"] == ["mobile_app_bil", "mobile_app_test"]
    assert asked[0]["prioritet"] == "info"
    assert not asked[0]["varsle_tts"]
    button = asked[0]["knapper"][0]
    assert button["handling"] == "switch.turn_off"
    assert hass.states.get(button["mal"]).state == "on"
    # Ferge og kø på veien glemmer ikke ankomsten
    await drive(hass, freezer, trip, 28, 28, 28, 27.5, 27, 26, 25, 25, 24)
    assert vac.eta is not None
    await drive(hass, freezer, trip, 16, 8, 2, 0)
    assert vac.away_now(dt_util.utcnow())
    await run(hass, freezer, trip, 7)
    assert not vac.away_now(dt_util.utcnow())
    assert vac.history[-1]["name"] == "Hytta"
    assert len([m for m in trip.messages if "På vei hjem" in m["tittel"]]) == 1


async def test_button_ends_the_vacation(hass, trip, freezer):
    await drive(hass, freezer, trip, 42, 34, 30)
    button = next(m for m in trip.messages if "På vei hjem" in m["tittel"])["knapper"][
        0
    ]
    domain, service = button["handling"].split(".")
    await hass.services.async_call(
        domain, service, {"entity_id": button["mal"]}, blocking=True
    )
    assert not trip.runtime_data.vacation.away_now(dt_util.utcnow())


async def test_turning_back_lowers_again(hass, trip, freezer):
    vac = trip.runtime_data.vacation
    await drive(hass, freezer, trip, 42, 34, 30)
    assert vac.eta is not None
    assert STUE not in vac.applied
    await drive(hass, freezer, trip, 34, 42, 50, 50, 50, 50, 50, 50, 50, 50)
    assert vac.eta is None
    assert vac.away_now(dt_util.utcnow())
    assert STUE in vac.applied


async def test_sudden_home_and_short_drives_do_not_count(hass, trip, freezer):
    vac = trip.runtime_data.vacation
    # Reservetelefonen hjemme tar over posisjonen en stund
    await drive(hass, freezer, trip, 0, 0, 0, 0, 0, 50, 50)
    assert vac.eta is None
    assert vac.away_now(dt_util.utcnow())
    # Rundtur der dere er
    await drive(hass, freezer, trip, 48, 44, 40, 38, 41, 45, 50)
    assert vac.eta is None
    assert STUE in vac.applied


async def test_forgot_something_right_after_leaving(hass, trip, freezer):
    vac = trip.runtime_data.vacation
    vac.trips[0].start = dt_util.utcnow()
    await drive(hass, freezer, trip, 34, 28, 20, 12, 4, 0, 0, 0)
    assert vac.away_now(dt_util.utcnow())
    assert vac.eta is None
