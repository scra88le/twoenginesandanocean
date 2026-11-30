"""The land biosphere from CAMS (milestone 28): the Atmosphere Data Store's global greenhouse
gas forecasts, gross primary production and ecosystem respiration (PROPOSALS-v3 F16).

So far this holds what the one-day probe (`sources.probe_cams`) and the loader share: the ADS
credentials, the dataset and variable names, and the request. The names are the catalogue's
long names (docs/DECISIONS.md, 2026-11-30); the GRIB short names are not confirmed.
"""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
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


@lru_cache(maxsize=2)
def _regridder(lat: tuple, lon: tuple):
    """The overlap weights for one source grid. Building them costs a few seconds on the ADS's
    0.1 degree grid, and a chunk has twenty fields on the same one."""
    from .ocean import regridder

    return regridder(np.array(lat), np.array(lon))


def regrid_half_degree(field, lat, lon) -> np.ndarray:
    """A (lat, lon) field on a regular grid (any step, longitudes 0 to 360, latitudes with or
    without the poles) -> the site's (360, 720) cell-centred 0.5 degree grid, as area-weighted
    averages (`ocean.regridder`, not `convert.regrid_half_degree`, which is hard-wired to
    ERA5's 0.25 degree grid). Missing values count as no flux, as for the ocean.

    Longitudes are rolled to -180...180, and one wrapped column goes on each side so that a
    source cell straddling the date line gives each side its share."""
    x = np.asarray(field, dtype="float64")
    lat = np.asarray(lat, dtype="float64")
    lon = np.asarray(lon, dtype="float64")
    wrapped = np.where(lon >= 180.0, lon - 360.0, lon)
    order = np.argsort(wrapped)
    wrapped, x = wrapped[order], x[:, order]
    lon_p = np.concatenate([[wrapped[-1] - 360.0], wrapped, [wrapped[0] + 360.0]])
    x_p = np.concatenate([x[:, -1:], x, x[:, :1]], axis=1)
    out = _regridder(tuple(lat.tolist()), tuple(lon_p.tolist())).mean(x_p)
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


# ---- a day's layers ----------------------------------------------------------------------

# Whether the source's fluxes are CO2 mass or carbon mass: CO2 (docs/DECISIONS.md, 2026-11-30)
MASS_BASIS = "co2"
BIO_LAYERS = ("bio_gpp", "bio_reco", "bio_nee")


class BioValidationError(ValueError):
    """A day's biosphere layers failed a check: they are left out of that date, never the date."""


def mass_basis(env: Mapping[str, str] | None = None) -> str:
    """The mass basis: `BIO_MASS_BASIS` in the environment, else `MASS_BASIS`. Changing it
    rebuilds the layers from the saved days with no download."""
    from .derived import BIO_MASS_BASES

    env = os.environ if env is None else env
    basis = env.get("BIO_MASS_BASIS") or MASS_BASIS
    if basis not in BIO_MASS_BASES:
        raise ValueError(f"basis must be one of {BIO_MASS_BASES}, not {basis!r}")
    return basis


def ocean_mask_from_png(data: bytes) -> np.ndarray:
    """True over the ocean, from a published land-only layer's PNG (`g_max.png`): its masked
    code is ERA5's land-sea mask (lsm < 0.5), the one every other land layer uses."""
    from .encode import MASKED, png_to_ints

    return np.asarray(png_to_ints(data)) == MASKED


@dataclass
class BioDay:
    codes: dict[str, np.ndarray]  # layer id -> (360, 720) uint16
    stats: dict


def day_layers(
    fields: dict[str, np.ndarray],
    ocean: np.ndarray,
    basis: str | None = None,
    check: bool = True,
) -> BioDay:
    """A day's `bio_gpp`, `bio_reco` and `bio_nee` codes from its saved fluxes (kg m-2 s-1,
    positive, on the 0.5 degree grid), the ocean mask (True = ocean) and the mass basis.

    World GPP must be within `derived.BIO_RANGE_TW`, else `BioValidationError` says why: a
    non-positive total points at `SOURCE_SIGN`, and a total that would be in range under the
    other mass basis points at that. `check=False` still builds the layers and the stats."""
    from . import derived
    from .encode import quantise
    from .layers import LAYERS

    basis = basis or mass_basis()
    gpp = derived.carbon_power_from_mass_flux(fields["gpp"], basis)
    reco = derived.carbon_power_from_mass_flux(fields["reco"], basis)
    nee = derived.net_ecosystem_exchange(gpp, reco)
    ocean = np.asarray(ocean, dtype=bool)

    def tw(x: np.ndarray) -> float:
        return derived.world_power_tw(np.where(ocean, np.nan, x))

    stats: dict = {"basis": basis, "world_gpp_tw": tw(gpp), "world_reco_tw": tw(reco)}
    stats["world_nee_tw"] = tw(nee)
    if check:
        lo, hi = derived.BIO_RANGE_TW
        total = stats["world_gpp_tw"]
        if total <= 0 or stats["world_reco_tw"] <= 0:
            raise BioValidationError(
                f"world GPP {total:.1f} TW and respiration {stats['world_reco_tw']:.1f} TW: "
                "not both positive; check SOURCE_SIGN (the source's flux signs)"
            )
        if not lo <= total <= hi:
            scale = derived.CO2_TO_CARBON
            other = "carbon" if basis == "co2" else "co2"
            would_be = total / scale if basis == "co2" else total * scale
            hint = (
                f"; read as {other} mass it would be {would_be:.1f} TW, in range: check the "
                "mass basis (BIO_MASS_BASIS)"
                if lo <= would_be <= hi
                else ""
            )
            raise BioValidationError(
                f"world GPP {total:.1f} TW is outside {lo:.0f}-{hi:.0f} TW{hint}"
            )

    codes = {}
    for lid, values in zip(BIO_LAYERS, (gpp, reco, nee), strict=True):
        spec = LAYERS[lid]
        codes[lid], clipped = quantise(values, ocean, *spec.encode, step=spec.resolution)
        land = values[~ocean & np.isfinite(values)]
        stats[lid] = {
            "min": float(land.min()) if land.size else None,
            "max": float(land.max()) if land.size else None,
            "p99": float(np.percentile(land, 99)) if land.size else None,
            "clipped": clipped,
        }
    land_nee = nee[~ocean & np.isfinite(nee)]
    stats["negative_nee_share"] = float((land_nee < 0).mean()) if land_nee.size else None
    return BioDay(codes, stats)


# ---- asking the ADS without waiting ------------------------------------------------------

CAMS_START = date(2024, 3, 1)  # the forecast archive's first day (docs/DECISIONS.md, 2026-11-30)
CHUNK_DAYS = 10  # days per request: about 60 MB; cost is counted in fields (limit 10 000)
MAX_QUEUED = 2  # requests waiting at the ADS at once, as for the CDS (`fetch.MAX_QUEUED`)
_FAILED = {"failed", "rejected", "dismissed"}


def plan_chunks(missing: list[date], chunk_days: int = CHUNK_DAYS) -> list[list[date]]:
    """Missing days -> requests: runs of consecutive days, at most `chunk_days` each, newest
    first (the newest published dates matter most), each chunk in date order."""
    chunks: list[list[date]] = []
    for day in sorted(set(missing), reverse=True):
        if (
            chunks
            and (chunks[-1][0] - day).days == 1
            and len(chunks[-1]) < chunk_days
        ):
            chunks[-1].insert(0, day)
        else:
            chunks.append([day])
    return chunks


@dataclass
class FetchResult:
    saved: list[date] = field(default_factory=list)  # days reduced and saved this pass
    submitted: list[str] = field(default_factory=list)  # request IDs submitted this pass
    pending: dict[str, list[str]] = field(default_factory=dict)  # request ID -> its days
    failed: dict[str, str] = field(default_factory=dict)  # request ID (or chunk) -> why


def _load_pending(state: Path) -> dict[str, dict]:
    path = state / "pending.json"
    data = json.loads(path.read_text()) if path.is_file() else {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and "days" in v}


def _save_pending(state: Path, pending: dict[str, dict]) -> None:
    tmp = state / "pending.json.tmp"
    tmp.write_text(json.dumps(pending, indent=1, sort_keys=True))
    os.replace(tmp, state / "pending.json")


def reduce_chunk(path: Path, state: Path) -> list[date]:
    """A downloaded chunk -> one saved 0.5 degree day (`state/{date}.npz`) per day in it."""
    lat, lon = chunk_grid(path)
    saved = []
    for day, fields in read_chunk(path):
        save_day(
            state / f"{day.isoformat()}.npz",
            {k: regrid_half_degree(v, lat, lon) for k, v in fields.items()},
        )
        saved.append(day)
    return saved


def advance(
    client,
    wanted: list[date],
    state: Path,
    log: Callable[[str], None] = lambda _m: None,
    max_queued: int = MAX_QUEUED,
    chunk_days: int = CHUNK_DAYS,
    have: set[date] | None = None,
) -> FetchResult:
    """Advance the downloads for `wanted` days by one step, without waiting on the queue.

    First every pending request is looked at: a finished one is downloaded, reduced to saved
    days and deleted; a failed one, or one whose result cannot be read, is forgotten, so its
    days are asked for again below. Then the days that are not saved (locally or in `have`,
    the days the store has) and not covered by a pending request go out as new requests,
    newest first, while fewer than `max_queued` are waiting. The pending requests are in
    `state/pending.json`, rewritten after every change, so a run that is killed after
    submitting still leaves their IDs. A request that is still waiting is left for a later run.
    """
    state.mkdir(parents=True, exist_ok=True)
    raw = state / "raw"
    raw.mkdir(exist_ok=True)
    pending = _load_pending(state)
    result = FetchResult()

    for rid in list(pending):
        try:
            status = client.get_remote(rid).status
        except Exception as e:  # noqa: BLE001 - a transient error: look again next run
            log(f"bio {rid}: status not read: {type(e).__name__}: {e}")
            continue
        if status == "successful":
            path = raw / f"{rid}.nc"
            try:
                client.get_remote(rid).download(str(path))
                result.saved += reduce_chunk(path, state)
            except Exception as e:  # noqa: BLE001 - expired or unreadable: ask for it again
                result.failed[rid] = f"{type(e).__name__}: {e}"
                log(f"bio {rid}: not collected: {result.failed[rid]}")
            else:
                log(f"bio {rid}: collected {len(pending[rid]['days'])} days")
            finally:
                path.unlink(missing_ok=True)
            del pending[rid]
            _save_pending(state, pending)
        elif status in _FAILED:
            result.failed[rid] = f"request {status}"
            log(f"bio {rid}: {status}")
            del pending[rid]
            _save_pending(state, pending)

    saved_days = {date.fromisoformat(p.stem) for p in state.glob("*.npz")} | (have or set())
    covered = {date.fromisoformat(d) for job in pending.values() for d in job["days"]}
    missing = [d for d in wanted if d >= CAMS_START and d not in saved_days | covered]
    for chunk in plan_chunks(missing, chunk_days):
        if len(pending) >= max_queued:
            break
        try:
            remote = client.submit(ADS_COLLECTION, build_request(chunk))
        except Exception as e:  # noqa: BLE001 - the cause is probably shared: stop for this run
            key = f"{chunk[0]}..{chunk[-1]}"
            result.failed[key] = f"{type(e).__name__}: {e}"
            log(f"bio {key}: not submitted: {result.failed[key]}")
            break
        pending[remote.request_id] = {"days": [d.isoformat() for d in chunk]}
        _save_pending(state, pending)
        result.submitted.append(remote.request_id)
        log(f"bio {remote.request_id}: submitted {chunk[0]}..{chunk[-1]}")
    _save_pending(state, pending)
    result.pending = {rid: job["days"] for rid, job in pending.items()}
    return result
