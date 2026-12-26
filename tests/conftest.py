"""Testoppsett med simulerte ovner."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.effektstyring.const import DEFAULTS, DOMAIN

A = ["climate.stue", "climate.kjokken"]
B = ["climate.gang"]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Tillat egne integrasjoner."""


@pytest.fixture(autouse=True)
def no_command_gap(monkeypatch):
    """Ingen pause mellom kommandoene, så testene ikke venter."""
    monkeypatch.setattr("custom_components.effektstyring.pacer.COMMAND_GAP", 0)


@pytest.fixture(autouse=True)
def fixed_day(request):
    """Tester som styrer klokka starter midt på dagen.

    Ellers kan et døgnskifte midt i testen nullstille tellerne (testene går i
    US/Pacific, så rundt kl. 08 norsk tid er det midnatt der).
    """
    if "freezer" in request.fixturenames:
        request.getfixturevalue("freezer").move_to("2026-01-14 20:00:00+00:00")


@pytest.fixture(autouse=True)
async def unload_entries(hass: HomeAssistant):
    """Last ut alle rotasjoner etter testen så ingen timere henger igjen."""
    yield
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            await hass.config_entries.async_unload(entry.entry_id)


def set_heater(hass, entity_id, state="heat", current=21.0, target=21.0):
    hass.states.async_set(
        entity_id, state, {"current_temperature": current, "temperature": target}
    )


def set_power(hass, entity_id, value, unit="W"):
    hass.states.async_set(
        entity_id, str(value), {"unit_of_measurement": unit, "device_class": "power"}
    )


@pytest.fixture
async def calls(hass: HomeAssistant):
    """Falske climate-tjenester som oppdaterer tilstanden."""
    await async_setup_component(hass, "homeassistant", {})
    log: list[tuple[str, str]] = []

    async def handle(call: ServiceCall) -> None:
        ids = call.data["entity_id"]
        for entity_id in [ids] if isinstance(ids, str) else ids:
            log.append((call.service, entity_id))
            old = hass.states.get(entity_id)
            new = "heat" if call.service == "turn_on" else "off"
            hass.states.async_set(entity_id, new, old.attributes)

    for service in ("turn_on", "turn_off"):
        hass.services.async_register("climate", service, handle)
    for entity_id in A:
        set_heater(hass, entity_id, "heat")
    for entity_id in B:
        set_heater(hass, entity_id, "off")
    set_power(hass, "sensor.a", 1200)
    set_power(hass, "sensor.b", 0)
    set_power(hass, "sensor.hus", 4.0, "kW")
    return log


@pytest.fixture
async def entry(hass: HomeAssistant, calls):
    """Ferdig oppsatt rotasjon uten pause."""
    config = MockConfigEntry(
        domain=DOMAIN,
        title="Effektstyring",
        version=2,
        minor_version=3,
        data={"heaters": [*A, *B], "house_power": "sensor.hus"},
        options={**DEFAULTS},
    )
    config.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config.entry_id)
    await hass.async_block_till_done()
    return config


@pytest.fixture
async def easee(hass):
    """Falsk Easee-tjeneste."""
    log: list[dict] = []

    async def handle(call):
        log.append(dict(call.data))

    hass.services.async_register("easee", "set_circuit_dynamic_limit", handle)
    return log
