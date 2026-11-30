"""A day's biosphere layers: free energy from the saved fluxes, the ocean mask, the world-GPP
check, and the codes that go into the PNGs and point chunks (milestone 28)."""

import numpy as np
import pytest

from pipeline import bio, derived
from pipeline.encode import FIRST_VALID, MASKED, decode
from pipeline.layers import LAYERS

LAT = 89.75 - 0.5 * np.arange(360)
LON = -179.75 + 0.5 * np.arange(720)
LAT2, LON2 = np.meshgrid(LAT, LON, indexing="ij")
# a land mask with about a third of the surface: bands of land and ocean
LAND = (np.sin(np.deg2rad(LON2) * 2) + np.cos(np.deg2rad(LAT2) * 3) > 0.9) & (np.abs(LAT2) < 70)
OCEAN = ~LAND


def co2_flux_for_world_gpp(tw: float, basis: str = "co2") -> float:
    """The uniform land flux (kg m-2 s-1 in `basis`) that makes world GPP `tw` TW."""
    ones = np.where(LAND, 1.0, np.nan)
    per_unit = derived.world_power_tw(derived.carbon_power_from_mass_flux(ones, basis))
    return tw / per_unit


def fields(gpp_tw=100.0, reco_tw=110.0, basis="co2"):
    g = np.where(LAND, co2_flux_for_world_gpp(gpp_tw, basis), 0.0)
    r = np.where(LAND, co2_flux_for_world_gpp(reco_tw, basis), 0.0)
    return {"gpp": g, "reco": r}


def test_the_fixture_gives_the_world_power_it_was_built_for():
    f = fields(100.0)
    w = np.where(OCEAN, np.nan, derived.carbon_power_from_mass_flux(f["gpp"], "co2"))
    assert derived.world_power_tw(w) == pytest.approx(100.0, rel=1e-9)


def test_the_three_layers_are_free_energy_with_the_ocean_masked():
    day = bio.day_layers(fields(100.0, 110.0), OCEAN)
    assert set(day.codes) == {"bio_gpp", "bio_reco", "bio_nee"}
    for codes in day.codes.values():
        assert codes.dtype == np.uint16 and codes.shape == (360, 720)
        assert (codes[OCEAN] == MASKED).all()  # land-only layers, ocean masked
        assert (codes[LAND] >= FIRST_VALID).all()
    spec = {k: LAYERS[k] for k in day.codes}

    def values(lid):
        s = spec[lid]
        return decode(day.codes[lid], *s.encode, log=False, step=s.resolution)

    f = fields(100.0, 110.0)
    gpp_w = derived.carbon_power_from_mass_flux(f["gpp"], "co2")
    reco_w = derived.carbon_power_from_mass_flux(f["reco"], "co2")
    step = 0.005
    np.testing.assert_allclose(values("bio_gpp")[LAND], gpp_w[LAND], atol=step)
    np.testing.assert_allclose(values("bio_reco")[LAND], reco_w[LAND], atol=step)
    # net exchange is production minus respiration (nothing negated downstream)
    np.testing.assert_allclose(values("bio_nee")[LAND], (gpp_w - reco_w)[LAND], atol=2 * step)
    assert (values("bio_nee")[LAND] < 0).all()  # respiration beat production in this fixture


def test_the_mass_basis_scales_the_power_by_the_ratio_of_molar_masses():
    f = fields(100.0, 100.0)
    co2 = bio.day_layers(f, OCEAN, basis="co2", check=False)
    carbon = bio.day_layers(f, OCEAN, basis="carbon", check=False)
    assert carbon.stats["world_gpp_tw"] == pytest.approx(
        co2.stats["world_gpp_tw"] / derived.CO2_TO_CARBON, rel=1e-9
    )


def test_stats_report_the_world_totals_in_terawatts():
    day = bio.day_layers(fields(100.0, 110.0), OCEAN)
    s = day.stats
    assert s["world_gpp_tw"] == pytest.approx(100.0, rel=1e-6)
    assert s["world_reco_tw"] == pytest.approx(110.0, rel=1e-6)
    assert s["world_nee_tw"] == pytest.approx(-10.0, rel=1e-4)
    for lid in day.codes:
        assert s[lid]["clipped"] == 0 and s[lid]["max"] >= s[lid]["min"]
    assert 0 < s["negative_nee_share"] < 1.01  # the share of land cells with net release


def test_the_share_of_negative_cells_is_reported():
    f = fields(100.0, 100.0)
    f["reco"] = np.where(np.arange(720)[None, :] < 360, f["reco"] * 2, f["reco"] * 0.1)
    s = bio.day_layers(f, OCEAN, check=False).stats
    assert 0.2 < s["negative_nee_share"] < 0.8


@pytest.mark.parametrize("tw", [20.0, 400.0])
def test_world_gpp_outside_the_range_leaves_the_biosphere_out_of_the_date(tw):
    with pytest.raises(bio.BioValidationError, match="world GPP"):
        bio.day_layers(fields(tw, tw), OCEAN)


def test_a_carbon_field_read_as_co2_is_diagnosed_as_the_wrong_basis():
    # 160 TW of carbon, read as CO2 mass: 3.67 times too large, above the bound
    f = fields(160.0, 160.0, basis="carbon")
    with pytest.raises(bio.BioValidationError, match="mass basis") as e:
        bio.day_layers(f, OCEAN, basis="co2")
    assert "carbon" in str(e.value)
    bio.day_layers(f, OCEAN, basis="carbon")  # and read as carbon it passes


def test_a_negative_world_gpp_is_diagnosed_as_a_sign_problem():
    f = fields(100.0, 100.0)
    f = {k: -v for k, v in f.items()}
    with pytest.raises(bio.BioValidationError, match="SOURCE_SIGN"):
        bio.day_layers(f, OCEAN)


def test_values_beyond_the_encode_range_are_clipped_and_counted_not_fatal():
    f = fields(100.0, 100.0)
    spike = co2_flux_for_world_gpp(100.0) * 40  # tens of W m-2: far beyond the 0-15 range
    f["gpp"][100, 100] = f["gpp"][LAND][0] * 0 + spike
    land_cell = LAND.copy()
    land_cell[100, 100] = True
    day = bio.day_layers(f, ~land_cell)
    assert day.stats["bio_gpp"]["clipped"] >= 1


def test_nan_land_cells_are_no_data_not_zero():
    f = fields(100.0, 100.0)
    j, i = np.argwhere(LAND)[0]
    f["gpp"][j, i] = np.nan
    day = bio.day_layers(f, OCEAN, check=False)
    assert day.codes["bio_gpp"][j, i] == 0 and day.codes["bio_nee"][j, i] == 0
    assert day.codes["bio_reco"][j, i] >= FIRST_VALID  # only the layers that need it are empty


def test_the_basis_comes_from_the_environment_or_the_default():
    assert bio.mass_basis({}) == bio.MASS_BASIS == "co2"
    assert bio.mass_basis({"BIO_MASS_BASIS": "carbon"}) == "carbon"
    with pytest.raises(ValueError, match="basis"):
        bio.mass_basis({"BIO_MASS_BASIS": "co2e"})


def test_the_ocean_mask_is_the_published_land_sea_mask_from_g_max():
    from pipeline.encode import quantise, scalar_png

    spec = LAYERS["g_max"]
    values = np.where(OCEAN, np.nan, 5.0)
    codes, _ = quantise(values, OCEAN, *spec.encode, step=spec.resolution)
    mask = bio.ocean_mask_from_png(scalar_png(codes))
    np.testing.assert_array_equal(mask, OCEAN)
