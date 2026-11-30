"""The land biosphere from CAMS (milestone 28): the Atmosphere Data Store's global greenhouse
gas forecasts, gross primary production and ecosystem respiration (PROPOSALS-v3 F16).

So far this holds what the one-day probe (`sources.probe_cams`) and the loader share: the ADS
credentials, the dataset and variable names, and the request. The names are the catalogue's
long names (docs/DECISIONS.md, 2026-11-30); the GRIB short names are not confirmed.
"""

from __future__ import annotations

import os
import tempfile
import zipfile
from collections.abc import Iterator, Mapping
from datetime import date
from pathlib import Path

import numpy as np

ADS_COLLECTION = "cams-global-greenhouse-gas-forecasts"
# The two land fluxes the layers are built from. Accumulated since the start of the forecast,
# so a day's total is the accumulation at step 24 minus step 0.
ACCUMULATED = {
    "gpp": "accumulated_carbon_dioxide_gross_primary_production",
    "reco": "accumulated_carbon_dioxide_ecosystem_respiration",
}
# Asked for by the probe only: ECMWF documents NEE as GPP + Reco in the source's own signs, so
# its sign and size show which way the other two are signed, and whether it is really their sum.
PROBE_EXTRA = (
    "accumulated_carbon_dioxide_net_ecosystem_exchange",
    # CAMS adjusts its land fluxes against atmospheric CO2 (the biogenic flux adjustment
    # system); this is the coefficient, asked for to test whether it explains why NEE is not
    # GPP + Reco (docs/DECISIONS.md, 2026-11-30)
    "gpp_coefficient_from_biogenic_flux_adjustment_system",
)
RUN_TIME = "00:00"  # UTC; the day's forecast is the 00 UTC run
STEPS_H = ("0", "24")


def read_credentials(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    """ADS (url, key) from ADSAPI_URL and ADSAPI_KEY. Not the CDS pair and not ~/.cdsapirc: the
    ADS is a different site with its own account, key and licences."""
    env = os.environ if env is None else env
    if env.get("ADSAPI_URL") and env.get("ADSAPI_KEY"):
        return env["ADSAPI_URL"], env["ADSAPI_KEY"]
    raise RuntimeError(
        "No ADS credentials: set ADSAPI_URL and ADSAPI_KEY "
        "(https://ads.atmosphere.copernicus.eu, your profile page; docs/DEPLOY.md)"
    )


def client():
    """An authenticated ADS client (the same library as the CDS client in `fetch`)."""
    from ecmwf.datastores import Client

    url, key = read_credentials()
    return Client(url=url, key=key, progress=False)


def build_request(days: list[date], variables: list[str] | None = None) -> dict:
    """The ADS request for the 00 UTC forecasts of consecutive `days`, steps 0 and 24 h."""
    first, last = min(days), max(days)
    return {
        "variable": list(variables if variables is not None else ACCUMULATED.values()),
        "date": [f"{first.isoformat()}/{last.isoformat()}"],
        "time": [RUN_TIME],
        "leadtime_hour": list(STEPS_H),
        "data_format": "netcdf",
    }


# ---- reading a CAMS file ----------------------------------------------------------------

# The ADS gives its fluxes positive downward (into the surface): production positive,
# respiration negative (docs/DECISIONS.md, 2026-11-30). Multiplying by this, once, here, makes
# every biosphere flux positive in the direction its title names; nothing downstream negates.
SOURCE_SIGN = {"gpp": +1.0, "reco": -1.0}
NETCDF_NAMES = {"gpp": "aco2gpp", "reco": "aco2rec"}  # GRIB short names as the ADS wrote them
_LONG_NAME_NEEDLES = {"gpp": "gross primary production", "reco": "ecosystem respiration"}
_STEP_DIMS = ("forecast_period", "step", "leadtime")
_REF_DIMS = ("forecast_reference_time", "time")
SECONDS_PER_DAY = 86_400.0


def _step_dim(da) -> str:
    for name in _STEP_DIMS:
        if name in da.dims:
            return name
    raise ValueError(f"no step dimension ({'/'.join(_STEP_DIMS)}) in {tuple(da.dims)}")


def _find_variable(datasets, key: str):
    """The DataArray for 'gpp' or 'reco': by its GRIB short name, else by its long name."""
    wanted = NETCDF_NAMES[key]
    seen = []
    for ds in datasets:
        if wanted in ds.data_vars:
            return ds[wanted]
        for name, da in ds.data_vars.items():
            seen.append(str(name))
            long_name = str(da.attrs.get("long_name", "")).lower()
            if _LONG_NAME_NEEDLES[key] in long_name and "accumulated" in long_name:
                return da
    raise ValueError(f"no variable `{wanted}` for {key} in the file; it has: {sorted(set(seen))}")


def _check_accumulation(da, key: str) -> None:
    units = str(da.attrs.get("units", "")).replace(" ", "")
    if units not in ("kgm**-2", "kgm-2", "kgm^-2"):
        raise ValueError(
            f"{key}: units {da.attrs.get('units')!r} are not an accumulated mass (kg m**-2): "
            "step 24 minus step 0 would not be a day's total"
        )
    step = da[_step_dim(da)]
    hours = (step.values.astype("timedelta64[s]").astype("int64") / 3600).tolist()
    if hours != [0.0, 24.0]:
        raise ValueError(f"{key}: steps are {hours} h; expected exactly 0 and 24")


def read_chunk(path: Path) -> Iterator[tuple[date, dict[str, np.ndarray]]]:
    """The days in a CAMS download, as (date, {"gpp": ..., "reco": ...}): each flux as the
    day's mean rate in kg m-2 s-1 on the source grid, the accumulation at step 24 minus step 0
    divided by 86 400 s, with `SOURCE_SIGN` applied (so both are positive). The mass is CO2 or
    carbon as the source has it: the basis is applied when the layers are built. The file is a
    NetCDF or a zip of them; the days are the forecasts' reference times (the UTC day)."""
    import xarray as xr

    with tempfile.TemporaryDirectory() as tmp:
        paths = [Path(path)]
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                names = [n for n in zf.namelist() if n.endswith(".nc") and "/" not in n]
                paths = [Path(zf.extract(n, tmp)) for n in names]
        datasets = [xr.open_dataset(p) for p in paths]
        try:
            arrays = {key: _find_variable(datasets, key) for key in SOURCE_SIGN}
            for key, da in arrays.items():
                _check_accumulation(da, key)
            ref = next(
                (d for d in _REF_DIMS if d in arrays["gpp"].dims),
                None,
            )
            if ref is not None:
                days = [_to_date(t) for t in arrays["gpp"][ref].values]
            else:
                scalar = next(d for d in _REF_DIMS if d in arrays["gpp"].coords)
                days = [_to_date(arrays["gpp"][scalar].values)]
            for k, day in enumerate(days):
                fields = {}
                for key, da in arrays.items():
                    one = da.isel({ref: k}) if ref is not None else da
                    step = _step_dim(one)
                    total = one.isel({step: -1}) - one.isel({step: 0})
                    total = total.transpose("latitude", "longitude").values.astype("float64")
                    fields[key] = SOURCE_SIGN[key] * total / SECONDS_PER_DAY
                yield day, fields
        finally:
            for ds in datasets:
                ds.close()


def _to_date(t) -> date:
    return date.fromisoformat(str(np.datetime_as_string(np.datetime64(t), unit="D")))


def chunk_grid(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """(latitude, longitude) of a CAMS download's grid."""
    import xarray as xr

    with tempfile.TemporaryDirectory() as tmp:
        p = Path(path)
        if zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as zf:
                name = next(n for n in zf.namelist() if n.endswith(".nc"))
                p = Path(zf.extract(name, tmp))
        with xr.open_dataset(p) as ds:
            return ds["latitude"].values.astype("float64"), ds["longitude"].values.astype("float64")


# ---- onto the 0.5 degree grid ------------------------------------------------------------


def regrid_half_degree(field, lat, lon) -> np.ndarray:
    """A (lat, lon) field on a regular grid (any step, longitudes 0 to 360, latitudes with or
    without the poles) -> the site's (360, 720) cell-centred 0.5 degree grid, as area-weighted
    averages (`ocean.regridder`, not `convert.regrid_half_degree`, which is hard-wired to
    ERA5's 0.25 degree grid). Missing values count as no flux, as for the ocean.

    Longitudes are rolled to -180...180, and one wrapped column goes on each side so that a
    source cell straddling the date line gives each side its share."""
    from .ocean import regridder

    x = np.asarray(field, dtype="float64")
    lon = np.asarray(lon, dtype="float64")
    wrapped = np.where(lon >= 180.0, lon - 360.0, lon)
    order = np.argsort(wrapped)
    wrapped, x = wrapped[order], x[:, order]
    lon_p = np.concatenate([[wrapped[-1] - 360.0], wrapped, [wrapped[0] + 360.0]])
    x_p = np.concatenate([x[:, -1:], x, x[:, :1]], axis=1)
    out = regridder(lat, lon_p).mean(x_p)
    return np.nan_to_num(out, nan=0.0)


# ---- the saved day -----------------------------------------------------------------------


def save_day(path: Path, fields: dict[str, np.ndarray]) -> None:
    """Keep a day's 0.5 degree fluxes (kg m-2 s-1, positive) in the store's state, as float32.
    The mass basis is not applied: a wrong guess is fixed by a constant, not a re-download."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp.npz")
    np.savez_compressed(tmp, **{k: np.asarray(v, dtype="float32") for k, v in fields.items()})
    tmp.replace(path)


def load_saved(path: Path) -> dict[str, np.ndarray]:
    with np.load(path, allow_pickle=False) as z:
        missing = [k for k in SOURCE_SIGN if k not in z.files]
        if missing:
            raise ValueError(f"{Path(path).name}: no {missing} in the saved day")
        return {k: z[k].astype("float64") for k in SOURCE_SIGN}
