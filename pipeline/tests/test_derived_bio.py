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


# ---- bio_eff and bio_wue (milestone 29) ---------------------------------------------------


def test_photosynthetic_efficiency_fixture():
    # 10 g C m-2 day-1 of production on 200 W m-2 of absorbed sunlight -> 2.30 %
    gpp = d.carbon_power(10.0)
    eff, masked = d.photosynthetic_efficiency(gpp, 200.0)
    assert float(eff) == pytest.approx(2.30, abs=0.005)
    assert not masked


def test_photosynthetic_efficiency_is_masked_in_the_dark():
    gpp = np.array([1.0, 1.0, 1.0])
    asr = np.array([9.99, 10.0, 200.0])
    eff, masked = d.photosynthetic_efficiency(gpp, asr)
    assert masked.tolist() == [True, False, False]
    assert np.isnan(eff[0]) and eff[1] == pytest.approx(10.0)  # 1/10 * 100 %


def test_free_energy_per_evaporation_fixture():
    # the same production over a latent heat flux of 100 W m-2 -> 0.0461
    wue, masked = d.free_energy_per_evaporation(d.carbon_power(10.0), 100.0)
    assert float(wue) == pytest.approx(0.0461, abs=5e-5)
    assert not masked


def test_free_energy_per_evaporation_is_masked_where_there_is_no_evaporation():
    wue, masked = d.free_energy_per_evaporation(
        np.array([2.0, 2.0]), np.array([d.MIN_TURBULENT_FLUX - 0.01, d.MIN_TURBULENT_FLUX])
    )
    assert masked.tolist() == [True, False]
    assert np.isnan(wue[0]) and wue[1] == pytest.approx(0.2)


def test_the_two_ratios_do_not_negate_anything():
    # a cell where respiration beats production still has a non-negative GPP: the ratios are
    # of GPP alone, so nothing here depends on bio_nee's sign
    eff, _ = d.photosynthetic_efficiency(np.array([0.0]), np.array([100.0]))
    wue, _ = d.free_energy_per_evaporation(np.array([0.0]), np.array([100.0]))
    assert eff[0] == 0.0 and wue[0] == 0.0


def test_the_theoretical_ceiling_is_zhu_long_ort_2008():
    # Zhu, Long & Ort (2008), Curr. Opin. Biotechnol. 19: 153-159, "What is the maximum
    # efficiency with which photosynthesis can convert solar energy into biomass?": about 4.6 %
    # of total (full-spectrum) incident sunlight for C3 and 6 % for C4, at 30 C and today's CO2.
    # (Of photosynthetically active radiation alone: 9.4 % and 12.3 %, not used here.)
    assert d.PHOTOSYNTHESIS_CEILING_PCT == {"c3": 4.6, "c4": 6.0}
    assert d.PHOTOSYNTHESIS_CEILING_REFERENCE.startswith("Zhu")
    # so the display range of bio_eff (0-3 %) sits below the C3 ceiling, and real values are far
    # below it: 150 TW of gross production over 84 000 TW absorbed at the surface is 0.18 %
    assert 3.0 < d.PHOTOSYNTHESIS_CEILING_PCT["c3"]
    assert 100 * 150e12 / 84_000e12 < 0.25


def test_carbon_per_water_turns_the_ratio_into_the_unit_ecologists_use():
    # 10 g C m-2 day-1 over 100 W m-2 of latent heat: ratio 0.0461; each kg of water evaporated
    # takes 2.45 MJ, 4.61 % of which is stored: 113 kJ = 2.84 g C per kg of water
    ratio = float(d.carbon_power(10.0)) / 100.0
    assert d.carbon_per_water(ratio) == pytest.approx(2.84, abs=0.01)
    assert d.LATENT_HEAT_VAPORISATION == 2.45e6
    # ecosystem-scale water-use efficiencies are of the order 1-4 g C per kg of water
    assert 1 < d.carbon_per_water(0.02) < 4


def test_a_world_total_in_terawatts_is_a_whole_earth_mean_in_watts_per_square_metre():
    # 125 Pg C a year is 157.6 TW and 0.309 W m-2 over the whole Earth (the fixture above)
    assert d.earth_mean_from_tw(157.6) == pytest.approx(0.309, abs=0.001)
    field = np.full((360, 720), 0.309)
    assert d.earth_mean_from_tw(d.world_power_tw(field)) == pytest.approx(0.309, rel=2e-4)


def test_human_power_as_a_share_of_biosphere_power():
    # 18.7 TW against 157.6 TW: 11.9 %, the strip's "humans = 12 % of it"
    assert d.share_pct(18.7, 157.6) == pytest.approx(11.87, abs=0.01)
    assert d.share_pct(1.0, 0.0) is None  # no biosphere power: no share
