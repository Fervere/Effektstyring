"""Tester for prismodellen (L-nett 2026 som eksempel)."""

import pytest

from custom_components.effektstyring.prices import PriceSettings, prices_now, support

L_NETT = PriceSettings(markup=0.0472, grid_day=0.256, grid_night=0.136)


def test_norgespris_day_and_night():
    day = prices_now(L_NETT, None, night=False, month_kwh=0)
    # (0,40 + 0,0472 + 0,256 + 0,0713 + 0,01) × 1,25
    assert day.norgespris.total == pytest.approx(0.98063, abs=1e-4)
    assert day.agreement is day.norgespris
    assert day.spot is None
    night = prices_now(L_NETT, None, night=True, month_kwh=0)
    assert night.norgespris.total == pytest.approx(0.83063, abs=1e-4)
    parts = night.norgespris.parts
    assert parts["grid"] == pytest.approx(0.17)  # 13,60 øre + mva
    assert parts["consumption_tax"] == pytest.approx(0.0891, abs=1e-4)
    assert sum(v for k, v in parts.items() if k != "of_which_vat") == pytest.approx(
        night.norgespris.total, abs=1e-3
    )


def test_spot_with_support_and_cap():
    p = prices_now(L_NETT, 1.50, night=False, month_kwh=100)
    # Støtte 90 % over 0,77: (1,50 - 0,77) × 0,9 = 0,657
    assert p.spot.parts["support"] == pytest.approx(-0.657 * 1.25, abs=1e-4)
    assert p.spot.total == pytest.approx(
        (1.50 + 0.0472 + 0.256 + 0.0813 - 0.657) * 1.25, abs=1e-4
    )
    # Over taket: ingen støtte
    assert support(L_NETT, 1.50, month_kwh=5000) == 0.0
    # Norgespris over taket: spot uten støtte
    assert p.over_cap.total == pytest.approx(
        (1.50 + 0.0472 + 0.256 + 0.0813) * 1.25, abs=1e-4
    )
    assert support(L_NETT, 0.50, 0) == 0.0


def test_agreements_and_vat():
    spot = PriceSettings(agreement="spot", grid_day=0.256)
    assert prices_now(spot, 1.0, False, 0).agreement.total == pytest.approx(
        (1.0 + 0.256 + 0.0813 - 0.23 * 0.9) * 1.25, abs=1e-4
    )
    fixed = PriceSettings(agreement="fixed", fixed=0.89, vat=0)
    assert prices_now(fixed, None, False, 0).agreement.total == pytest.approx(
        0.89 + 0.0813
    )


@pytest.mark.freeze_time("2026-12-01 12:00:00+01:00")  # satsene for 2026
async def test_defaults_with_vat_match_lnett_and_lyse(hass, entry):
    """Standard (Lyse og L-nett 2026, med mva) gir samme pris som uten mva."""
    c = entry.runtime_data
    s = c.price_settings()
    assert s.markup == pytest.approx(0.0472)
    assert s.grid_day == pytest.approx(0.256)
    assert s.grid_night == pytest.approx(0.136)
    assert c.monthly_fees()["supplier"] == 55
    assert c.load.tier_prices() == [150, 250, 400, 650, 900, 1150]
