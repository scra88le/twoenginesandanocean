"""A synthetic CAMS download, built to the structure the real ADS returned on 2026-11-30
(docs/DECISIONS.md): dims `forecast_period` (0 and 24 h), `forecast_reference_time`, `latitude`
(90 to -90, poles included) and `longitude` (0 to 359.9); `aco2gpp` and `aco2rec` in kg m-2
accumulated since the forecast start, GPP positive and respiration negative."""

from datetime import date

import numpy as np
import xarray as xr


def field(lat, lon, kind):
    """A smooth positive field standing in for a flux rate, kg m-2 s-1."""
    la, lo = np.meshgrid(np.deg2rad(lat), np.deg2rad(lon), indexing="ij")
    # `nee` is deliberately not gpp - reco (0.5e-8 here): 0.3e-8 on the same pattern, so a test
    # can tell which of the two a layer was built from, and the two agree in pattern
    base = {"gpp": 2.0e-8, "reco": 1.5e-8, "nee": 0.3e-8}[kind]
    return base * (1.2 + np.sin(2 * la) * np.cos(3 * lo)) * (np.abs(lat)[:, None] < 70)


def cams_file(path, days=(date(2026, 11, 20),), step=0.5, steps_h=(0, 24), units="kg m**-2",
              names=("aco2gpp", "aco2rec", "aco2nee"), squeeze=False, scale=1.0):  # fmt: skip
    """A CAMS-like file for `days`: day d has rate = field * (1 + k), k the day's index, so
    each day's total differs."""
    lat = np.arange(90, -90 - 1e-9, -step)
    lon = np.arange(0, 360, step)
    refs = np.array([np.datetime64(d.isoformat()) for d in days], dtype="datetime64[ns]")
    fp = np.array(steps_h, dtype="timedelta64[h]").astype("timedelta64[ns]")
    rates = {}
    data = {}
    for name, kind, sign in zip(names, ("gpp", "reco", "nee"), (+1.0, -1.0, +1.0), strict=False):
        acc = np.zeros((len(days), len(steps_h), lat.size, lon.size), dtype="float32")
        for k, _ in enumerate(days):
            rate = field(lat, lon, kind) * (1 + k) * scale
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
