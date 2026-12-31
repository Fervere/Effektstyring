"""Nye satser som tar over på en dato."""

from datetime import date, timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.effektstyring.config_flow import OPTION_SECTIONS
from custom_components.effektstyring.const import DEFAULTS
from custom_components.effektstyring.rates import NEW_KEYS, rate, shown, take_over

from .test_extras import full_entry, tick  # noqa: F401 - fikstur

DEC, JAN = date(2026, 12, 31), date(2027, 1, 1)
# Slik det gjerne er lagret fra før
STORED = {
    "grid_name": "L-nett",
    "grid_day": 32.0,
    "grid_night": 17.0,
    "tier_prices": "170,290,465,715,965,1215",
    "tiers": "2,5,10,15,20",
    "norgespris_ex": 40.0,
    "consumption_tax": 7.13,
    "support_threshold": 77.0,
    "supplier_markup": 5.9,
}
RATES_2027 = {
    "grid_day": 34.5,
    "grid_night": 19.5,
    "tier_prices": "165,275,440,715,990,1265",
    "norgespris_ex": 45.0,
    "consumption_tax": 7.32,
    "support_threshold": 79.0,
}


def test_known_rates_replace_stored_ones():
    for key, new in RATES_2027.items():
        assert rate(STORED, key, DEC) == STORED[key]
        assert rate(STORED, key, JAN) == new
    assert rate(STORED, "supplier_markup", JAN) == 5.9
    assert take_over(STORED, DEC) is None
    after = take_over(STORED, JAN)
    assert {k: after[k] for k in RATES_2027} == RATES_2027
    # Desember regnes fortsatt med de gamle, og byttet skjer bare én gang
    assert rate(after, "tier_prices", DEC) == STORED["tier_prices"]
    assert take_over(after, date(2027, 6, 1)) is None
    assert all(v == "" for v in shown(after).values())
    # Feltene er vanlige igjen
    assert rate({**after, "grid_day": 36.0}, "grid_day", date(2027, 6, 1)) == 36.0


def test_other_grid_company_only_gets_government_rates():
    options = {**STORED, "grid_name": "Elvia"}
    assert rate(options, "norgespris_ex", JAN) == 45.0
    assert rate(options, "grid_day", JAN) == 32.0
    assert rate(options, "tier_prices", JAN) == STORED["tier_prices"]
    assert shown(options)["new_grid_day"] == ""


def test_own_rates_empty_fields_and_vat():
    options = {
        **STORED,
        "new_rates_from": "2027-02-01",
        "new_grid_day": 40.0,
        "new_norgespris_ex": "",
    }
    feb = date(2027, 2, 1)
    assert rate(options, "grid_day", date(2027, 1, 31)) == 32.0
    assert rate(options, "grid_day", feb) == 40.0
    assert rate(options, "norgespris_ex", feb) == 40.0  # tomt: ingen endring
    assert rate({**options, "new_rates_from": ""}, "grid_day", feb) == 32.0
    without_vat = {**STORED, "grid_incl_vat": False}
    assert rate(without_vat, "grid_day", JAN) == 27.6
    assert rate(without_vat, "tier_prices", JAN) == "132,220,352,572,792,1012"
    # Egne trinngrenser: L-netts priser passer ikke
    odd = {**STORED, "tiers": "5,10"}
    assert rate(odd, "tier_prices", JAN) == STORED["tier_prices"]


def test_old_norgespris_option_with_vat():
    options = {"norgespris": 0.5}
    assert rate(options, "norgespris_ex", DEC) == pytest.approx(40)
    assert rate(options, "norgespris_ex", JAN) == 45.0


async def test_switch_at_midnight(hass, full_entry, freezer):  # noqa: F811
    c = full_entry.runtime_data
    load = c.load
    hass.config_entries.async_update_entry(
        full_entry, options={**full_entry.options, **STORED}
    )
    freezer.move_to("2026-12-31 23:58:30+01:00")
    await tick(hass, freezer)
    assert c.price_settings().norgespris == pytest.approx(0.40)
    assert load.tier_prices()[1] == 290
    # Planen for natten bruker de nye satsene fra midnatt
    now = dt_util.utcnow()
    slots = c.slot_prices(now, now + timedelta(minutes=30), agreement="norgespris")
    midnight = dt_util.parse_datetime("2027-01-01T00:00:00+01:00")
    old = {p for s, _e, p in slots if s < midnight}
    new = {p for s, _e, p in slots if s >= midnight}
    assert old == {round((0.40 + 0.0472 + 0.136 + 0.0713 + 0.01) * 1.25, 4)}
    assert new == {round((0.45 + 0.0472 + 0.156 + 0.0732 + 0.01) * 1.25, 4)}

    # Rett etter midnatt gjelder de nye, også før feltene er flyttet
    freezer.move_to("2027-01-01 00:00:01+01:00")
    assert c.price_settings().norgespris == pytest.approx(0.45)
    assert load.tier_prices() == [165, 275, 440, 715, 990, 1265]
    for _ in range(7):
        await tick(hass, freezer)
    assert {k: full_entry.options[k] for k in RATES_2027} == RATES_2027
    assert load.notifier.latest["title"] == "💡 Nye priser gjelder"
    assert c.price_settings().norgespris == pytest.approx(0.45)

    # Desember avsluttes med prisene som gjaldt da
    load.daily_peaks = {"2026-12-01": 6.2, "2026-12-10": 7.1, "2026-12-20": 5.0}
    load._close_month("2027-01")
    assert load.last_month["cost"] == 465


async def test_page_and_dialog(hass, full_entry, hass_ws_client):  # noqa: F811
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "effektstyring/info"})
    settings = (await client.receive_json())["result"]["entries"][0]["settings"]
    section = next(s for s in settings["sections"] if s["name"] == "new_rates")
    assert section["fields"][0] == {"key": "new_rates_from", "type": "date"}
    assert settings["values"]["new_rates_from"] == "2027-01-01"
    assert settings["values"]["new_grid_day"] == 34.5

    async def set_option(key, value):
        await client.send_json_auto_id(
            {
                "type": "effektstyring/set_option",
                "entry_id": full_entry.entry_id,
                "key": key,
                "value": value,
            }
        )
        return (await client.receive_json())["success"]

    assert await set_option("new_rates_from", "2028-01-01")
    assert not await set_option("new_rates_from", "i morgen")
    assert await set_option("new_grid_day", "")
    assert shown(full_entry.options)["new_rates_from"] == "2028-01-01"
    assert shown(full_entry.options)["new_grid_day"] == ""


async def test_untouched_fields_are_not_stored(hass, entry):
    """Lagres dialogen uten å røre feltene, følger de fortsatt de kjente satsene."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    current = {**DEFAULTS, **entry.options, **shown(entry.options)}
    values = {
        name: {
            str(k): current[str(k)]
            for k in fields
            if current.get(str(k)) not in (None, "")
        }
        for name, fields in OPTION_SECTIONS.items()
    }
    values["new_rates"]["new_grid_night"] = 21.0
    await hass.config_entries.options.async_configure(result["flow_id"], values)
    assert {k for k in entry.options if k in NEW_KEYS} == {"new_grid_night"}
    assert rate(entry.options, "grid_night", JAN) == 21.0
    assert rate(entry.options, "grid_day", JAN) == 34.5


STATE_2027 = {
    "norgespris_ex": 45.0,
    "consumption_tax": 7.32,
    "support_threshold": 79.0,
}


@pytest.mark.parametrize("name", ["Elvia", "L-nett"])
@pytest.mark.parametrize("start", ["2027-02-01", ""])
def test_government_rates_ignore_own_date(name, start):
    """Egen dato for nettleien flytter eller stopper ikke satsene fra staten."""
    options = {
        **STORED,
        "grid_name": name,
        "new_rates_from": start,
        "new_grid_day": 40.0,
    }
    mid = date(2027, 1, 15)
    for key, value in STATE_2027.items():
        assert rate(options, key, DEC) == STORED[key]
        assert rate(options, key, mid) == value
    assert rate(options, "grid_day", mid) == 32.0


def test_two_changes_on_different_dates():
    """Først staten, så nettleien. Alt er likt før og etter at feltene flyttes."""
    options = {**STORED, "new_rates_from": "2027-02-01", "new_grid_day": 40.0}
    jan, feb = date(2027, 1, 15), date(2027, 2, 1)

    first = take_over(options, JAN)
    assert {k: first[k] for k in STATE_2027} == STATE_2027
    assert first["grid_day"] == 32.0
    # L-netts satser som sto i skjemaet, blir ikke borte
    assert shown(first)["new_grid_night"] == 19.5
    assert shown(first)["new_rates_from"] == "2027-02-01"
    assert take_over(first, date(2027, 1, 31)) is None

    second = take_over(first, feb)
    assert (second["grid_day"], second["grid_night"]) == (40.0, 19.5)
    assert all(v == "" for v in shown(second).values())
    assert take_over(second, date(2027, 6, 1)) is None

    # Var Home Assistant av hele januar, gir det samme resultat
    assert take_over(options, feb) == second
    for state in (options, first, second):
        for key in RATES_2027:
            assert rate(state, key, DEC) == STORED[key]
        assert rate(state, "norgespris_ex", jan) == 45.0
        assert rate(state, "grid_day", jan) == 32.0
        assert rate(state, "grid_day", feb) == 40.0


def test_history_keeps_two_changes_in_one_month():
    after = take_over(STORED, JAN)
    after = take_over(
        {**after, "new_rates_from": "2027-01-15", "new_grid_day": 50.0},
        date(2027, 1, 15),
    )
    assert rate(after, "grid_day", DEC) == 32.0
    assert rate(after, "grid_day", date(2027, 1, 10)) == 34.5
    assert rate(after, "grid_day", date(2027, 1, 15)) == 50.0
    assert rate(after, "norgespris_ex", DEC) == 40.0
    for month in range(2, 9):
        day = date(2027, month, 1)
        after = take_over(
            {**after, "new_rates_from": day.isoformat(), "new_grid_day": 50.0 + month},
            day,
        )
    assert str(after["rates_before"]).count("'from'") == 3  # vokser ikke


def test_own_government_rate_wins():
    options = {**STORED, "new_norgespris_ex": 46.0}
    assert rate(options, "norgespris_ex", JAN) == 46.0
    options["new_rates_from"] = "2027-02-01"
    assert rate(options, "norgespris_ex", JAN) == 45.0
    assert rate(options, "norgespris_ex", date(2027, 2, 1)) == 46.0
    options["new_rates_from"] = "2026-12-15"
    assert rate(options, "norgespris_ex", DEC) == 46.0
    assert rate(options, "norgespris_ex", JAN) == 46.0


async def test_tier_prices_are_checked(hass, full_entry, hass_ws_client):  # noqa: F811
    """Feil antall eller ugyldige trinnpriser stoppes før de lagres."""
    client = await hass_ws_client(hass)

    async def set_option(key, value):
        await client.send_json_auto_id(
            {
                "type": "effektstyring/set_option",
                "entry_id": full_entry.entry_id,
                "key": key,
                "value": value,
            }
        )
        return (await client.receive_json())["success"]

    for key in ("tier_prices", "new_tier_prices"):
        assert not await set_option(key, "165,275,440")
        assert not await set_option(key, "165,275,440,715,990,tull")
        assert not await set_option(key, "165,275,440,715,990,-1")
        assert await set_option(key, "165, 275, 440, 715, 990, 1265")
    # Nye grenser først, så prisene
    assert await set_option("tiers", "5,10")
    assert await set_option("tier_prices", "100,200,300")


async def test_tier_prices_are_checked_in_dialog(hass, entry):
    current = {**DEFAULTS, **entry.options, **shown(entry.options)}

    def values(**changed):
        return {
            name: {
                str(k): v
                for k in fields
                if (v := {**current, **changed}.get(str(k))) not in (None, "")
            }
            for name, fields in OPTION_SECTIONS.items()
        }

    before = dict(entry.options)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values(new_tier_prices="1,2")
    )
    assert result["errors"] == {"base": "tier_prices"}
    assert dict(entry.options) == before
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], values(new_tier_prices="1,2,3,4,5,6")
    )
    assert result["type"] == "create_entry"
    assert entry.options["new_tier_prices"] == "1,2,3,4,5,6"


async def test_old_mismatch_does_not_block_dialog(hass, entry):
    """Gammelt avvik i trinnprisene stopper ikke andre endringer."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "tier_prices": "1,2"}
    )
    current = {**DEFAULTS, **entry.options, **shown(entry.options)}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            name: {
                str(k): current[str(k)]
                for k in fields
                if current.get(str(k)) not in (None, "")
            }
            for name, fields in OPTION_SECTIONS.items()
        },
    )
    assert result["type"] == "create_entry"
