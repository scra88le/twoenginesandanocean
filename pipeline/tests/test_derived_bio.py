"""The biosphere's free-energy accounting (Kleidon 2024): formulas in `pipeline.derived`.

Written before the implementation (CLAUDE.md: test-first for `pipeline.derived`). Fixtures are
PROPOSALS-v3 F16's.
"""

import numpy as np
import pytest

from pipeline import derived as d

EARTH_AREA_M2 = 4 * np.pi * d.EARTH_RADIUS**2


def test_constants():
    assert d.E_CARBON_KJ_PER_MOL == 478.0
    assert d.CARBON_MOLAR_MASS == 12.011
    assert d.CO2_MOLAR_MASS == 44.009
    # 478 kJ per mol C = 39.80 kJ per g C
    assert d.E_CARBON == pytest.approx(39_800, abs=5.0)  # J per g C (39 796.9)
    # CO2 mass to carbon mass
    assert d.CO2_TO_CARBON == pytest.approx(0.27292, abs=1e-5)


def test_one_gram_of_carbon_per_day_is_0_4606_watts():
    assert d.carbon_power(1.0) == pytest.approx(0.4606, abs=5e-5)


def test_carbon_mass_basis_takes_kg_c_per_m2_per_second():
    # 1 g C m-2 day-1 as kg C m-2 s-1
    rate = 1e-3 / 86_400
    assert d.carbon_power_from_mass_flux(rate, basis="carbon") == pytest.approx(0.4606, abs=5e-5)


def test_co2_mass_basis_fixture():
    # 1e-7 kg CO2 m-2 s-1 -> 1.086 W m-2
    assert d.carbon_power_from_mass_flux(1e-7, basis="co2") == pytest.approx(1.086, abs=5e-4)


def test_the_two_bases_differ_by_the_mass_ratio():
    x = np.array([1e-8, 3e-8, 1e-7])
    co2 = d.carbon_power_from_mass_flux(x, basis="co2")
    carbon = d.carbon_power_from_mass_flux(x, basis="carbon")
    np.testing.assert_allclose(co2 / carbon, d.CO2_TO_CARBON)


def test_unknown_basis_is_an_error():
    with pytest.raises(ValueError, match="basis"):
        d.carbon_power_from_mass_flux(1e-8, basis="co2e")


def test_world_gpp_of_125_pg_c_per_year():
    seconds_per_year = 365.25 * 86_400
    watts = 125e15 * d.E_CARBON / seconds_per_year  # 125 Pg C = 1.25e17 g C
    assert watts / 1e12 == pytest.approx(157.6, abs=0.1)  # TW
    assert watts / EARTH_AREA_M2 == pytest.approx(0.309, abs=0.001)  # W m-2, whole Earth


def test_the_world_gpp_bound_tells_the_mass_bases_apart():
    # 125 Pg C/yr: right if the fields are carbon, 3.67 times too large if read as CO2 mass
    carbon_tw = 157.6
    assert d.BIO_RANGE_TW[0] < carbon_tw < d.BIO_RANGE_TW[1]
    assert carbon_tw / d.CO2_TO_CARBON > d.BIO_RANGE_TW[1]
    assert d.BIO_RANGE_TW == (60.0, 300.0)


def test_world_power_is_an_area_weighted_sum_in_terawatts():
    lat = 89.75 - 0.5 * np.arange(360)
    field = np.full((360, 720), 0.309)
    assert d.world_power_tw(field) == pytest.approx(0.309 * EARTH_AREA_M2 / 1e12, rel=2e-4)
    # masked (NaN) cells are left out
    half = field.copy()
    half[:, 360:] = np.nan
    assert d.world_power_tw(half) == pytest.approx(d.world_power_tw(field) / 2, rel=1e-6)
    assert lat.size == 360


def test_net_exchange_is_production_minus_respiration():
    gpp = np.array([4.0, 1.0, 0.0])
    reco = np.array([3.0, 1.5, 0.0])
    np.testing.assert_allclose(d.net_ecosystem_exchange(gpp, reco), [1.0, -0.5, 0.0])
