"""The CAMS loader: day totals from accumulations, the source's signs, and the 0.1 to 0.5 degree
regrid (milestone 28).

The files are synthetic but built to the structure the real ADS returned on 2026-11-30
(docs/DECISIONS.md): dims `forecast_period` (0 and 24 h), `forecast_reference_time`,
`latitude` (90 to -90, poles included) and `longitude` (0 to 359.9), variables `aco2gpp` and
`aco2rec` in kg m-2 accumulated since the forecast start, GPP positive and respiration negative.
"""

import zipfile
from datetime import date

import numpy as np
import pytest
import xarray as xr

from pipeline import bio, derived

DAY = 86_400.0


def _field(lat, lon, kind):
    """A smooth positive field standing in for a flux rate, kg m-2 s-1."""
    la, lo = np.meshgrid(np.deg2rad(lat), np.deg2rad(lon), indexing="ij")
    base = {"gpp": 2.0e-8, "reco": 1.5e-8}[kind]
    return base * (1.2 + np.sin(2 * la) * np.cos(3 * lo)) * (np.abs(lat)[:, None] < 70)


def cams_file(path, days=(date(2026, 11, 20),), step=0.5, steps_h=(0, 24), units="kg m**-2",
              names=("aco2gpp", "aco2rec"), squeeze=False, scale=1.0):  # fmt: skip
    """A CAMS-like file for `days`: day d has rate = field * (1 + k), k the day's index, so
    each day's total differs."""
    lat = np.arange(90, -90 - 1e-9, -step)
    lon = np.arange(0, 360, step)
    refs = np.array([np.datetime64(d.isoformat()) for d in days], dtype="datetime64[ns]")
    fp = np.array(steps_h, dtype="timedelta64[h]").astype("timedelta64[ns]")
    rates = {}
    data = {}
    for name, kind, sign in zip(names, ("gpp", "reco"), (+1.0, -1.0), strict=False):
        acc = np.zeros((len(days), len(steps_h), lat.size, lon.size), dtype="float32")
        for k, _ in enumerate(days):
            rate = _field(lat, lon, kind) * (1 + k) * scale
            rates[(kind, k)] = rate
            for j, h in enumerate(steps_h):
                acc[k, j] = sign * rate * h * 3600  # accumulated since the start
        dims = ("forecast_reference_time", "forecast_period", "latitude", "longitude")
        if squeeze:
            acc, dims = acc[0], dims[1:]
        data[name] = (dims, acc, {"units": units, "long_name": f"Accumulated {kind}"})
    coords = {"forecast_period": fp, "latitude": lat, "longitude": lon}
    if not squeeze:
        coords["forecast_reference_time"] = refs
    ds = xr.Dataset(data, coords=coords)
    if squeeze:
        ds = ds.assign_coords(forecast_reference_time=refs[0])
    ds.to_netcdf(path)
    return path, rates, (lat, lon)


# ---- constants ---------------------------------------------------------------------------


def test_the_sources_signs_are_the_ones_the_ads_returned():
    # positive downward: GPP into the plants (+), respiration out to the air (-)
    assert bio.SOURCE_SIGN == {"gpp": +1.0, "reco": -1.0}
    assert bio.NETCDF_NAMES == {"gpp": "aco2gpp", "reco": "aco2rec"}


# ---- day totals --------------------------------------------------------------------------


def test_each_day_is_step_24_minus_step_0_over_a_day_with_the_sign_applied(tmp_path):
    days = (date(2026, 11, 20), date(2026, 11, 21))
    path, rates, _ = cams_file(tmp_path / "c.nc", days)
    got = dict(bio.read_chunk(path))
    assert list(got) == list(days)
    for k, d in enumerate(days):
        # stored positive in the direction the title names: respiration's sign is flipped once
        np.testing.assert_allclose(got[d]["gpp"], rates[("gpp", k)], rtol=1e-4, atol=1e-12)
        np.testing.assert_allclose(got[d]["reco"], rates[("reco", k)], rtol=1e-4, atol=1e-12)
        assert got[d]["gpp"].min() >= 0 and got[d]["reco"].min() >= 0


def test_a_single_day_file_with_the_reference_time_squeezed_out_still_reads(tmp_path):
    path, rates, _ = cams_file(tmp_path / "c.nc", squeeze=True)
    ((d, fields),) = bio.read_chunk(path)
    assert d == date(2026, 11, 20)
    np.testing.assert_allclose(fields["gpp"], rates[("gpp", 0)], rtol=1e-4, atol=1e-12)


def test_a_zipped_netcdf_reads_like_a_plain_one(tmp_path):
    path, rates, _ = cams_file(tmp_path / "c.nc")
    zpath = tmp_path / "c.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.write(path, "data.nc")
    ((_, fields),) = bio.read_chunk(zpath)
    np.testing.assert_allclose(fields["gpp"], rates[("gpp", 0)], rtol=1e-4, atol=1e-12)


def test_the_loader_leaves_the_mass_basis_alone(tmp_path):
    # Stored in the source's units (kg m-2 s-1, CO2 or carbon): the basis is applied when the
    # layers are built, so a wrong guess is fixed by a constant and not a re-download.
    path, rates, _ = cams_file(tmp_path / "c.nc")
    ((_, fields),) = bio.read_chunk(path)
    assert fields["gpp"].max() == pytest.approx(rates[("gpp", 0)].max(), rel=1e-4)
    assert 1e-9 < fields["gpp"].max() < 1e-7  # kg m-2 s-1, not W m-2


@pytest.mark.parametrize("steps_h", [(0, 12), (3, 27), (0, 24, 48)])
def test_steps_other_than_0_and_24_hours_are_refused(tmp_path, steps_h):
    path, _, _ = cams_file(tmp_path / "c.nc", steps_h=steps_h)
    with pytest.raises(ValueError, match="step"):
        list(bio.read_chunk(path))


def test_units_that_are_not_an_accumulated_mass_are_refused(tmp_path):
    path, _, _ = cams_file(tmp_path / "c.nc", units="kg m**-2 s**-1")
    with pytest.raises(ValueError, match="units"):
        list(bio.read_chunk(path))


def test_a_missing_variable_lists_what_the_file_has(tmp_path):
    path, _, _ = cams_file(tmp_path / "c.nc", names=("aco2gpp", "other"))
    with pytest.raises(ValueError, match="aco2rec") as e:
        list(bio.read_chunk(path))
    assert "other" in str(e.value)


def test_a_variable_is_found_by_its_long_name_when_the_short_name_differs(tmp_path):
    path, rates, _ = cams_file(tmp_path / "c.nc", names=("var228081", "var228082"))
    ds = xr.open_dataset(path).load()
    ds["var228081"].attrs["long_name"] = "Accumulated Carbon Dioxide Gross Primary Production"
    ds["var228082"].attrs["long_name"] = "Accumulated Carbon Dioxide Ecosystem Respiration"
    ds.to_netcdf(tmp_path / "renamed.nc")
    ((_, fields),) = bio.read_chunk(tmp_path / "renamed.nc")
    np.testing.assert_allclose(fields["reco"], rates[("reco", 0)], rtol=1e-4, atol=1e-12)


# ---- onto the 0.5 degree grid ------------------------------------------------------------


def _area_mean_point_centred(x, lat, mask=None):
    """The area-weighted mean on a point-centred latitude grid (pole points are half cells)."""
    step = abs(lat[1] - lat[0])
    w = np.sin(np.deg2rad(np.minimum(lat + step / 2, 90))) - np.sin(
        np.deg2rad(np.maximum(lat - step / 2, -90))
    )
    return float((x.mean(axis=1) * w).sum() / w.sum())


def test_regridding_preserves_the_global_area_weighted_mean(tmp_path):
    path, _, (lat, lon) = cams_file(tmp_path / "c.nc", step=0.25)
    ((_, fields),) = bio.read_chunk(path)
    src = fields["gpp"]
    out = bio.regrid_half_degree(src, lat, lon)
    assert out.shape == (360, 720)
    assert derived.global_mean(out) == pytest.approx(_area_mean_point_centred(src, lat), rel=2e-3)


def test_regridding_the_real_0_1_degree_grid_preserves_the_mean_too():
    lat = np.linspace(90, -90, 1801)  # the ADS grid: poles included
    lon = np.arange(3600) * 0.1  # 0 to 359.9
    src = _field(lat, lon, "gpp")
    out = bio.regrid_half_degree(src, lat, lon)
    assert out.shape == (360, 720) and np.isfinite(out).all()
    assert derived.global_mean(out) == pytest.approx(_area_mean_point_centred(src, lat), rel=2e-3)


def test_longitudes_are_rolled_so_a_blob_across_the_antimeridian_stays_whole():
    lat = np.arange(90, -90 - 1e-9, -0.5)
    lon = np.arange(0, 360, 0.5)
    src = np.zeros((lat.size, lon.size))
    src[np.ix_(np.abs(lat) < 10, (lon >= 170) & (lon <= 190))] = 1.0
    out = bio.regrid_half_degree(src, lat, lon)
    lon_out = -179.75 + 0.5 * np.arange(720)
    lat_out = 89.75 - 0.5 * np.arange(360)
    band = np.abs(lat_out) < 9
    assert out[np.ix_(band, lon_out > 171)].min() > 0.99  # east of 171 E, up to 180
    assert out[np.ix_(band, lon_out < -171)].min() > 0.99  # and the far side of the date line
    assert out[np.ix_(band, np.abs(lon_out) < 150)].max() == 0


def test_a_source_column_on_the_date_line_is_shared_between_both_sides():
    # The 180 E column of a 0.5 degree source straddles the seam: its cell runs 179.75 E to
    # 180.25 E, so each of the two target cells next to the date line gets a quarter degree.
    lat = np.arange(90, -90 - 1e-9, -0.5)
    lon = np.arange(0, 360, 0.5)
    src = np.zeros((lat.size, lon.size))
    src[:, lon == 180.0] = 1.0
    out = bio.regrid_half_degree(src, lat, lon)
    assert out[100, 719] == pytest.approx(0.5, abs=1e-9)  # 179.75 E
    assert out[100, 0] == pytest.approx(0.5, abs=1e-9)  # 179.75 W


def test_cells_with_no_source_flux_stay_zero_not_missing():
    lat = np.arange(90, -90 - 1e-9, -0.5)
    lon = np.arange(0, 360, 0.5)
    src = np.zeros((lat.size, lon.size))
    src[100:120, 100:120] = 3.0
    src[0:5] = np.nan  # a missing strip is read as no flux, as for the ocean
    out = bio.regrid_half_degree(src, lat, lon)
    assert np.isfinite(out).all() and out.max() == pytest.approx(3.0, rel=1e-6)


# ---- the saved day -----------------------------------------------------------------------


def test_a_saved_day_reads_back_as_it_was_written(tmp_path):
    rng = np.random.default_rng(1)
    fields = {k: rng.random((360, 720)).astype("float64") * 1e-8 for k in ("gpp", "reco")}
    bio.save_day(tmp_path / "2026-11-20.npz", fields)
    back = bio.load_saved(tmp_path / "2026-11-20.npz")
    assert set(back) == {"gpp", "reco"}
    for k in fields:
        np.testing.assert_allclose(back[k], fields[k], rtol=1e-6)  # float32 on disk


def test_a_saved_day_is_small_enough_to_keep_for_a_year(tmp_path):
    lat = np.arange(90, -90 - 1e-9, -0.5)
    lon = np.arange(0, 360, 0.5)
    land = (np.abs(lat)[:, None] < 60) & ((lon[None, :] % 90) < 40)
    src = np.where(land, 2e-8, 0.0)
    fields = {k: bio.regrid_half_degree(src, lat, lon) for k in ("gpp", "reco")}
    bio.save_day(tmp_path / "d.npz", fields)
    assert (tmp_path / "d.npz").stat().st_size < 1_500_000  # 365 of them: under about 0.5 GB


def test_a_saved_day_missing_a_field_is_an_error(tmp_path):
    bio.save_day(tmp_path / "d.npz", {"gpp": np.zeros((360, 720))})
    with pytest.raises(ValueError, match="reco"):
        bio.load_saved(tmp_path / "d.npz")
