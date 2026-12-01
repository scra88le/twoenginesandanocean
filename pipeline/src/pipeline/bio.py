"""The land biosphere from CAMS (milestone 28): the Atmosphere Data Store's global greenhouse
gas forecasts, gross primary production and ecosystem respiration (PROPOSALS-v3 F16).

So far this holds what the one-day probe (`sources.probe_cams`) and the loader share: the ADS
credentials, the dataset and variable names, and the request. The names are the catalogue's
long names (docs/DECISIONS.md, 2026-11-30); the GRIB short names are not confirmed.
"""

from __future__ import annotations

import calendar
import json
import os
import re
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np

ADS_COLLECTION = "cams-global-greenhouse-gas-forecasts"
# The three land fluxes the layers are built from. Accumulated since the start of the forecast,
# so a day's total is the accumulation at step 24 minus step 0. `nee` is CAMS's own net
# ecosystem exchange: `bio_nee` is that, not GPP minus respiration, because the first real runs
# (2026-12-01) gave a net of about -40 TW (-40 % of GPP) from the difference of the published
# production and respiration, which cannot be the land's net (docs/DECISIONS.md).
ACCUMULATED = {
    "gpp": "accumulated_carbon_dioxide_gross_primary_production",
    "reco": "accumulated_carbon_dioxide_ecosystem_respiration",
    "nee": "accumulated_carbon_dioxide_net_ecosystem_exchange",
}
# Asked for by the probe only. CAMS adjusts its land fluxes against atmospheric CO2 (the
# biogenic flux adjustment system); this is the coefficient, asked for to test whether it
# explains why NEE is not GPP + Reco (docs/DECISIONS.md, 2026-11-30)
PROBE_EXTRA = ("gpp_coefficient_from_biogenic_flux_adjustment_system",)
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
    """The ADS request for the 00 UTC forecasts of consecutive `days`, steps 0 and 24 h.

    There is no `time` key: the dataset's form does not have one (the 00 UTC run is the only
    run), and a request that carries it is refused with "Invalid key name: 'time'". The keys
    are exactly those the live probe's `estimate_costs` accepted (docs/DECISIONS.md)."""
    first, last = min(days), max(days)
    return {
        "variable": list(variables if variables is not None else ACCUMULATED.values()),
        "date": [f"{first.isoformat()}/{last.isoformat()}"],
        "leadtime_hour": list(STEPS_H),
        "data_format": "netcdf",
    }


# ---- reading a CAMS file ----------------------------------------------------------------

# The ADS gives its fluxes positive downward (into the surface): production positive,
# respiration negative (docs/DECISIONS.md, 2026-11-30). Multiplying by this, once, here, makes
# every biosphere flux positive in the direction its title names; nothing downstream negates.
# `nee` is positive downward like `gpp`: positive where the land takes up more than it gives
# off, which is what `bio_nee` ("charging the chemical battery") means. The probe of
# 2026-11-20 had it negative on a day the land was a net source, as it should be.
SOURCE_SIGN = {"gpp": +1.0, "reco": -1.0, "nee": +1.0}
# GRIB short names as the ADS wrote them
NETCDF_NAMES = {"gpp": "aco2gpp", "reco": "aco2rec", "nee": "aco2nee"}
_LONG_NAME_NEEDLES = {
    "gpp": "gross primary production",
    "reco": "ecosystem respiration",
    "nee": "net ecosystem exchange",
}
_STEP_DIMS = ("forecast_period", "step", "leadtime")
_REF_DIMS = ("forecast_reference_time", "time")
SECONDS_PER_DAY = 86_400.0


def _step_dim(da) -> str:
    for name in _STEP_DIMS:
        if name in da.dims:
            return name
    raise ValueError(f"no step dimension ({'/'.join(_STEP_DIMS)}) in {tuple(da.dims)}")


def _find_variable(datasets, key: str):
    """The DataArray for 'gpp', 'reco' or 'nee': by its GRIB short name, else by its long name."""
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
    """The days in a CAMS download, as (date, {"gpp": ..., "reco": ..., "nee": ...}): each
    flux as the day's mean rate in kg m-2 s-1 on the source grid, the accumulation at step 24
    minus step 0 divided by 86 400 s, with `SOURCE_SIGN` applied (so each is positive in the
    direction its layer's title names). The mass is CO2 or carbon as the source has it: the
    basis is applied when the layers are built. The file is a NetCDF or a zip of them; the days
    are the forecasts' reference times (the UTC day)."""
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
CAMS_LAYERS = ("bio_gpp", "bio_reco", "bio_nee")  # from the saved CAMS fluxes alone
# plus the two ratios, built when the day's published `asr_sfc` and `lh` are there (milestone 29)
OCEAN_SHAPE = (360, 720)
BIO_LAYERS = (*CAMS_LAYERS, "bio_eff", "bio_wue")
RATIO_INPUTS = ("asr_sfc", "lh")  # published layers `bio_eff` and `bio_wue` are divided by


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
    asr_sfc: np.ndarray | None = None,
    le: np.ndarray | None = None,
) -> BioDay:
    """A day's `bio_gpp`, `bio_reco` and `bio_nee` codes from its saved fluxes (kg m-2 s-1,
    positive in the direction each title names, on the 0.5 degree grid), the ocean mask (True =
    ocean) and the mass basis. `bio_nee` is CAMS's own net ecosystem exchange, not GPP minus
    respiration (stats keep that difference as `world_balance_tw`, for the log).

    With the day's absorbed sunlight `asr_sfc` and latent heat flux `le` (W m-2, NaN where the
    published map has no value) it also builds `bio_eff` and `bio_wue`: the same GPP over each.

    World GPP must be within `derived.BIO_RANGE_TW`, else `BioValidationError` says why: a
    non-positive total points at `SOURCE_SIGN`, and a total that would be in range under the
    other mass basis points at that; and the net exchange must agree in pattern with production
    minus respiration (a positive correlation over land), else its sign is wrong.
    `check=False` still builds the layers and the stats."""
    from . import derived
    from .encode import quantise
    from .layers import LAYERS

    if (asr_sfc is None) != (le is None):
        raise ValueError("asr_sfc and le go together: pass both or neither")
    if asr_sfc is not None and (np.shape(asr_sfc) != np.shape(le) or np.shape(le) != OCEAN_SHAPE):
        raise ValueError(f"asr_sfc and le must have shape {OCEAN_SHAPE}")
    basis = basis or mass_basis()
    gpp = derived.carbon_power_from_mass_flux(fields["gpp"], basis)
    reco = derived.carbon_power_from_mass_flux(fields["reco"], basis)
    nee = derived.carbon_power_from_mass_flux(fields["nee"], basis)
    balance = derived.net_ecosystem_exchange(gpp, reco)  # not a layer: a check and a log line
    ocean = np.asarray(ocean, dtype=bool)

    def tw(x: np.ndarray) -> float:
        return derived.world_power_tw(np.where(ocean, np.nan, x))

    stats: dict = {"basis": basis, "world_gpp_tw": tw(gpp), "world_reco_tw": tw(reco)}
    stats["world_nee_tw"] = tw(nee)
    stats["world_balance_tw"] = tw(balance)  # GPP - Reco: compare with the net above
    land_ok = ~ocean & np.isfinite(nee) & np.isfinite(balance)
    stats["nee_balance_correlation"] = (
        float(np.corrcoef(nee[land_ok], balance[land_ok])[0, 1])
        if land_ok.sum() > 2 and nee[land_ok].std() > 0 and balance[land_ok].std() > 0
        else None
    )
    if check:
        lo, hi = derived.BIO_RANGE_TW
        total = stats["world_gpp_tw"]
        if total <= 0 or stats["world_reco_tw"] <= 0:
            raise BioValidationError(
                f"world GPP {total:.1f} TW and respiration {stats['world_reco_tw']:.1f} TW: "
                "not both positive; check SOURCE_SIGN (the source's flux signs)"
            )
        corr = stats["nee_balance_correlation"]
        if corr is not None and corr <= 0:
            raise BioValidationError(
                f"net ecosystem exchange and GPP minus respiration are anti-correlated over "
                f"land (r = {corr:.2f}): check the sign of nee in SOURCE_SIGN"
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

    built = dict(zip(CAMS_LAYERS, (gpp, reco, nee), strict=True))
    masks = {lid: ocean for lid in built}
    if asr_sfc is not None:
        for lid, given, ratio in (
            ("bio_eff", np.asarray(asr_sfc, dtype="float64"), derived.photosynthetic_efficiency),
            ("bio_wue", np.asarray(le, dtype="float64"), derived.free_energy_per_evaporation),
        ):
            values, masked = ratio(gpp, given)
            built[lid] = values
            # too little sunlight or latent heat is masked; a value the map lacks is no data
            masks[lid] = ocean | (masked & np.isfinite(given))
    codes = {}
    for lid, values in built.items():
        spec = LAYERS[lid]
        codes[lid], clipped = quantise(values, masks[lid], *spec.encode, step=spec.resolution)
        land = values[~masks[lid] & np.isfinite(values)]
        stats[lid] = {
            "min": float(land.min()) if land.size else None,
            "max": float(land.max()) if land.size else None,
            "p99": float(np.percentile(land, 99)) if land.size else None,
            "clipped": clipped,
            # land cells below zero: for the layers that cannot be negative these are clipped to
            # the floor of the range, and the alternating clip counts of the first real run
            # (2026-12-01) need telling apart from real extremes
            "negative_share": float((land < 0).mean()) if land.size else None,
        }
    land_nee = nee[~ocean & np.isfinite(nee)]
    stats["negative_nee_share"] = float((land_nee < 0).mean()) if land_nee.size else None
    return BioDay(codes, stats)


# ---- asking the ADS without waiting ------------------------------------------------------

CAMS_START = date(2024, 3, 1)  # the forecast archive's first day (docs/DECISIONS.md, 2026-11-30)
# Days per request. A request is cheap to run (37 to 40 s for 10 days) but can wait in the ADS's
# shared queue from 5 minutes to nearly 4 hours, and only one may be queued at a time
# (docs/DECISIONS.md, 2026-12-01 and 2026-12-02), so what costs time is the NUMBER of requests,
# not their size: 30 days is 6 fields a day = 180 of the limit of 10 000, and about 9 MB a day
# (the probe: 8.8 MB for one day of the three fluxes), so about 270 MB. If the ADS rejects that
# size for a reason other than its queue limit, `advance` halves it (state/bio/history.json).
CHUNK_DAYS = 30
# The job waits for the request it submitted, up to `wait_s` in all (25 minutes on the schedule,
# `bio_wait` by hand), and keeps what is still queued for the next run: a wait is a gamble on
# the queue, so the scheduled runs, which collect whatever has finished, do the real work.
POLL_S = 30.0
# Requests waiting at the ADS at once. ONE: with two submitted together, both were rejected with
# "Maximum number queued requests for this dataset has been reached. Please configure your
# scripts to request data sequentially" (run 46614446034, read with `inspect_cams`,
# docs/DECISIONS.md 2026-12-01). The CDS takes two (`fetch.MAX_QUEUED`); the ADS does not.
MAX_QUEUED = 1
_FAILED = {"failed", "rejected", "dismissed"}
# An identical request the ADS has rejected is not submitted a third time: its days are left
# alone until someone deletes `state/bio/history.json` (docs/DECISIONS.md, 2026-12-01).
REJECTION_LIMIT = 2
_QUEUE_LIMIT = re.compile(r"queued requests|sequentially", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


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


def failure_reason(remote, max_chars: int = 600) -> str:
    """Why the ADS failed or rejected a request, in its own words, for the run's log.

    The client raises the job's error (title, traceback, detail) when the results of a failed
    job are asked for; the job's own log lines are added. Each part is optional: a reason that
    cannot be read says so instead of raising. The log is public, so anything that looks like an
    e-mail address is removed."""
    parts: list[str] = []
    try:
        _ = remote.results_ready  # a property: raises the job's error when it failed
    except Exception as e:  # noqa: BLE001 - the server's explanation is the whole point
        parts.append(str(e).strip() or type(e).__name__)
    try:
        logs = (remote.json.get("metadata") or {}).get("log") or []
        lines = [str(m[-1]).strip() for m in sorted(logs)[-4:] if m]
        parts.extend(line for line in lines if line and line not in parts)
    except Exception:  # noqa: BLE001 - informative only
        pass
    text = " | ".join(" ".join(p.split()) for p in parts) or "no reason given by the ADS"
    return _EMAIL.sub("<email>", text)[:max_chars]


def _load_history(state: Path) -> dict:
    path = state / "history.json"
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except ValueError:
        data = {}
    data.setdefault("rejected", {})
    return data


def _save_history(state: Path, history: dict) -> None:
    tmp = state / "history.json.tmp"
    tmp.write_text(json.dumps(history, indent=1, sort_keys=True))
    os.replace(tmp, state / "history.json")


def _chunk_key(days: list[date] | list[str]) -> str:
    ordered = sorted(str(d) for d in days)
    return f"{ordered[0]}..{ordered[-1]}"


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

    A failed or rejected request records the ADS's reason in the result and in
    `state/history.json`, and halves the number of days per request from then on (down to
    one); an identical request rejected `REJECTION_LIMIT` times is not submitted again.
    """
    state.mkdir(parents=True, exist_ok=True)
    raw = state / "raw"
    raw.mkdir(exist_ok=True)
    pending = _load_pending(state)
    history = _load_history(state)
    result = FetchResult()

    for rid in list(pending):
        try:
            remote = client.get_remote(rid)
            status = remote.status
        except Exception as e:  # noqa: BLE001 - a transient error: look again next run
            log(f"bio {rid}: status not read: {type(e).__name__}: {e}")
            continue
        if status == "successful":
            path = raw / f"{rid}.nc"
            try:
                remote.download(str(path))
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
            asked = pending[rid]["days"]
            reason = failure_reason(remote)
            log(f"bio {rid}: {status}: {reason}")
            if _QUEUE_LIMIT.search(reason):
                # another request of ours (or the account's) was still queued: not the request's
                # fault, so it is asked for again unchanged, and the run is not red for it
                log(f"bio {rid}: the ADS's queue limit; asking for the same days again")
            else:
                result.failed[rid] = (
                    f"request {status} ({_chunk_key(asked)}, {len(asked)} days): {reason}"
                )
                # the cause is probably the size: ask for half as many days next time
                entry = history["rejected"].setdefault(_chunk_key(asked), {"n": 0})
                entry.update(n=entry["n"] + 1, status=status, reason=reason[:300])
                if len(asked) > 1:
                    history["chunk_days"] = min(
                        history.get("chunk_days", chunk_days), len(asked) // 2
                    )
                _save_history(state, history)
            del pending[rid]
            _save_pending(state, pending)

    saved_days = {date.fromisoformat(p.stem) for p in state.glob("*.npz")} | (have or set())
    covered = {date.fromisoformat(d) for job in pending.values() for d in job["days"]}
    missing = [d for d in wanted if d >= CAMS_START and d not in saved_days | covered]
    size = max(1, min(chunk_days, history.get("chunk_days", chunk_days)))
    for chunk in plan_chunks(missing, size):
        if len(pending) >= max_queued:
            break
        key = _chunk_key(chunk)
        tried = history["rejected"].get(key, {})
        if tried.get("n", 0) >= REJECTION_LIMIT:
            result.failed[key] = (
                f"given up: the ADS rejected this request {tried['n']} times "
                f"({tried.get('status', 'rejected')}: {tried.get('reason', 'no reason')}); "
                "delete state/bio/history.json in the store to try again"
            )
            log(f"bio {key}: {result.failed[key]}")
            continue
        try:
            remote = client.submit(ADS_COLLECTION, build_request(chunk))
        except Exception as e:  # noqa: BLE001 - the cause is probably shared: stop for this run
            result.failed[key] = f"{type(e).__name__}: {e}"
            log(f"bio {key}: not submitted: {result.failed[key]}")
            break
        pending[remote.request_id] = {"days": [d.isoformat() for d in chunk]}
        _save_pending(state, pending)
        result.submitted.append(remote.request_id)
        log(f"bio {remote.request_id}: submitted {chunk[0]}..{chunk[-1]} ({len(chunk)} days)")
    _save_pending(state, pending)
    result.pending = {rid: job["days"] for rid, job in pending.items()}
    return result


# ---- adding the layers to published dates ------------------------------------------------

STATE_PREFIX = "state/bio/"  # pending.json, history.json, patched.json (pipeline-only)
# The saved 0.5 degree days, in a folder of their own since milestone 29 (2026-12-02): the old
# ones, `state/bio/{date}.npz`, have only `gpp` and `reco`, and `bio_nee` now needs `nee`, so they
# are not read (they are deleted) and the days are asked for again. A folder of its own also
# keeps `run_bio_daily` from listing `state/bio/clim/`, where `bioclim` keeps its month sums.
DAYS_PREFIX = STATE_PREFIX + "v2/"
_LEGACY_DAY = re.compile(re.escape(STATE_PREFIX) + r"\d{4}-\d{2}-\d{2}\.npz")
PATCHED_KEY = STATE_PREFIX + "patched.json"
# Which definition of the layers the dates in `patched.json` were built with: 2 = `bio_nee` is
# CAMS's aco2nee. A date patched under an older one is patched again once its day is saved.
PATCH_VERSION = 2
MAX_DATES = 15  # dates patched per run: each rewrites its 648 point chunks


def climate_owns_before(newest: date) -> date:
    """The first day the daily job requests. The days of every complete calendar month come out
    of the climate job's downloads (`bioclim`, which saves the published dates' days as it
    reduces its spans), so asking for them here would queue a second request for the ADS's one
    slot and fetch the same days twice: the daily job asks only for the days of the month that
    is still going. `newest` is the newest published date, and a month whose last day it is
    counts as complete (`bioclim.complete_months`)."""
    last = calendar.monthrange(newest.year, newest.month)[1]
    if newest.day == last:
        return date(newest.year + (newest.month == 12), newest.month % 12 + 1, 1)
    return newest.replace(day=1)


def _put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def ratio_inputs(out: Path, day: str) -> tuple[np.ndarray, np.ndarray] | None:
    """The day's published `asr_sfc` and `lh` decoded to W m-2 (NaN where the map has no value
    or is masked), or None if either PNG is not in the data root. The decoding error is far
    below the 10 W m-2 thresholds the ratios are masked at."""
    from .encode import decode, png_to_ints
    from .layers import LAYERS

    arrays = []
    for lid in RATIO_INPUTS:
        path = out / "fields" / day / f"{lid}.png"
        if not path.is_file():
            return None
        spec = LAYERS[lid]
        codes = png_to_ints(path.read_bytes())
        arrays.append(decode(codes, *spec.encode, spec.log, spec.resolution))
    return arrays[0], arrays[1]


def human_world_tw(png: Path) -> float | None:
    """World human primary power in TW from a published `human_q` map (a log-packed layer: a
    cell at the floor, which is how "below 0.001 W m-2, including none" is stored, counts as
    none), or None if the map is not there."""
    from .encode import FIRST_VALID, decode, png_to_ints
    from .layers import LAYERS

    if not png.is_file():
        return None
    spec = LAYERS["human_q"]
    codes = png_to_ints(png.read_bytes())
    watts = decode(codes, *spec.encode, spec.log, spec.resolution)
    return float(_derived().world_power_tw(np.where(codes == FIRST_VALID, 0.0, watts)))


def _derived():
    from . import derived

    return derived


def patch_zonal(
    path: Path, gpp_tw: float, human_tw: float | None, period: str | None = None
) -> bool:
    """Add the biosphere's numbers to a frame's or date's zonal JSON (`zonal/{date}.json`,
    `clim/zonal/{frame}.json`), under `global`: `bio_gpp_tw` (world GPP, TW), `bio_gpp` (the
    same as a mean over the whole Earth, W m-2) and, if human power is known, `human_tw` and
    `human_share_pct` (human primary power as a per cent of GPP). A Climate frame also gets
    `bio_period` ("CAMS 2025–2026"): its other global means are 1991-2020 ERA5, and the strip
    must not suggest the biosphere's are. The strip only displays all of this.
    False if the file is not there; the rest of the file is kept as it is."""
    from . import derived

    if not path.is_file():
        return False
    z = json.loads(path.read_text())
    g = z.setdefault("global", {})
    g["bio_gpp_tw"] = round(float(gpp_tw), 3)
    g["bio_gpp"] = round(derived.earth_mean_from_tw(gpp_tw), 4)
    for k in ("human_tw", "human_share_pct", "bio_period"):
        g.pop(k, None)  # a stale share must not outlive the numbers it came from
    if period:
        g["bio_period"] = period
    share = None if human_tw is None else derived.share_pct(human_tw, gpp_tw)
    if share is not None:
        g["human_tw"] = round(float(human_tw), 3)
        g["human_share_pct"] = round(share, 2)
    _put(path, json.dumps(z, separators=(",", ":")).encode())
    return True


def _prepare(
    out: Path, work: Path, day: str, basis: str | None, ratios: bool = True
) -> BioDay:
    """The day's layers from its saved fluxes, the published land-sea mask (g_max.png) and,
    if they are in the data root and `ratios` is set, its published sunlight and latent heat;
    `BioValidationError` if the day fails its checks."""
    g_max = out / "fields" / day / "g_max.png"
    if not g_max.is_file():
        raise BioValidationError("no g_max.png (the land-sea mask) for the date")
    saved = work / "bio" / f"{day}.npz"
    given = ratio_inputs(out, day) if ratios else None
    asr_sfc, le = given if given is not None else (None, None)
    return day_layers(
        load_saved(saved), ocean_mask_from_png(g_max.read_bytes()), basis,
        asr_sfc=asr_sfc, le=le,
    )  # fmt: skip


def _fmt(x, spec: str) -> str:
    return "n/a" if x is None else format(x, spec)


def _clips(s: dict, layers) -> str:
    """Clipped values per layer, only where there are any: which layer a clip count is from."""
    parts = [f"{lid} {s[lid]['clipped']}" for lid in layers if s[lid]["clipped"]]
    return ", ".join(parts) or "none"


def _extremes(s: dict, layers) -> str:
    return "; ".join(
        f"{lid.removeprefix('bio_')} {_fmt(s[lid]['min'], '.3g')} to {_fmt(s[lid]['max'], '.3g')}"
        for lid in layers
    )


def _negatives(s: dict, layers) -> str:
    """The share of land cells below zero, per layer that has any."""
    parts = [
        f"{lid.removeprefix('bio_')} {100 * s[lid]['negative_share']:.1f} %"
        for lid in layers
        if s[lid]["negative_share"]
    ]
    return ", ".join(parts) or "none"


def apply_to_out(
    out: Path,
    work: Path,
    dates: list[str],
    basis: str | None = None,
    log: Callable[[str], None] = print,
) -> tuple[list[str], dict[str, str], dict[str, dict]]:
    """Add the biosphere layers to the published dates `dates` in a data root: each gets
    `fields/{date}/bio_*.png` and its point chunks the three fields (upgraded to the current
    layout). Then the biosphere series, from every date's PNG, and the manifest, last.
    A date whose day fails a check is left as it was. Returns (patched, skipped with the
    reason, stats per patched date). Needs `work/bio/{date}.npz`, `fields/{date}/g_max.png`
    and `points/{date}/` for each date."""
    from .encode import scalar_png
    from .points import build_series, patch_point_fields
    from .publish import refresh_manifest

    patched: list[str] = []
    skipped: dict[str, str] = {}
    stats: dict[str, dict] = {}
    for day in dates:
        points = out / "points" / day
        if not points.is_dir():
            skipped[day] = "no point chunks for the date"
            log(f"::warning::bio {day}: {skipped[day]}")
            continue
        try:
            built = _prepare(out, work, day, basis)
        except BioValidationError as e:
            skipped[day] = str(e)
            log(f"::warning::bio {day}: left without biosphere layers: {e}")
            continue
        for lid, codes in built.codes.items():
            _put(out / "fields" / day / f"{lid}.png", scalar_png(codes))
        patch_point_fields(points, built.codes)
        if not patch_zonal(
            out / "zonal" / f"{day}.json",
            built.stats["world_gpp_tw"],
            human_world_tw(out / "fields" / day / "human_q.png"),
        ):
            log(f"::warning::bio {day}: no zonal/{day}.json: the strip shows no biosphere power")
        patched.append(day)
        stats[day] = built.stats
        s = built.stats
        ratios = (
            f"; bio_eff up to {s['bio_eff']['max']:.2f} % (p99 {s['bio_eff']['p99']:.2f}), "
            f"bio_wue up to {s['bio_wue']['max']:.3f} (p99 {s['bio_wue']['p99']:.3f})"
            if "bio_eff" in s
            else "; no bio_eff or bio_wue (the date has no published asr_sfc and lh)"
        )
        log(
            f"bio {day}: world GPP {s['world_gpp_tw']:.1f} TW, respiration "
            f"{s['world_reco_tw']:.1f} TW, net (CAMS aco2nee) {s['world_nee_tw']:+.1f} TW "
            f"against GPP - respiration {s['world_balance_tw']:+.1f} TW (pattern correlation "
            f"{_fmt(s['nee_balance_correlation'], '.2f')}); "
            f"{100 * (s['negative_nee_share'] or 0):.0f} % of land cells release more than they "
            f"store; clipped {sum(s[lid]['clipped'] for lid in built.codes)} values "
            f"({_clips(s, built.codes)}); lowest and highest "
            f"{_extremes(s, built.codes)}; below zero {_negatives(s, built.codes)}{ratios}"
        )
    if patched:
        have = [
            lid for lid in BIO_LAYERS if any((out / "fields").glob(f"*/{lid}.png"))
        ]  # every layer some date has: a layer no date could build is not added
        build_series(out, layers=have)
        refresh_manifest(out, add_layers=have)  # last: the front end reads it first
    return patched, skipped, stats


@dataclass
class BioRun:
    fetch: FetchResult | None = None
    patched: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    stats: dict[str, dict] = field(default_factory=dict)
    measured: dict = field(default_factory=dict)
    uploaded: object | None = None


def _measure(out: Path, patched: list[str]) -> dict:
    """What the run wrote, for the storage and write budget (docs/DECISIONS.md)."""
    pngs = [out / "fields" / d / f"{lid}.png" for d in patched for lid in BIO_LAYERS]
    series = [p for lid in BIO_LAYERS for p in (out / "series" / lid).glob("*.bin")]
    sizes = [p.stat().st_size for p in pngs if p.is_file()]
    return {
        "png_files": len(sizes),
        "png_total_bytes": sum(sizes),
        "png_largest_bytes": max(sizes, default=0),
        "series_files": len(series),
        "series_bytes": sum(p.stat().st_size for p in series),
        "points_patched": len(patched) * 648,
    }


def _load_patched(store, state: Path) -> set[str]:
    """The dates already built with this definition of the layers (`PATCH_VERSION`)."""
    path = state / "patched.json"
    store.get(PATCHED_KEY, path)
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except ValueError:
        data = {}
    return set(data.get("dates", [])) if data.get("version") == PATCH_VERSION else set()


def _save_patched(store, state: Path, dates: set[str]) -> None:
    path = state / "patched.json"
    _put(path, json.dumps({"version": PATCH_VERSION, "dates": sorted(dates)}).encode())
    store.put(PATCHED_KEY, path)


def run_bio_daily(
    store,
    out: Path,
    work: Path,
    client,
    max_dates: int = MAX_DATES,
    basis: str | None = None,
    force: bool = False,
    log: Callable[[str], None] = lambda _m: None,
    wait_s: float = 0.0,
    poll_s: float = POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
    chunk_days: int = CHUNK_DAYS,
) -> BioRun:
    """The daily job's biosphere step, on a runner that is gone afterwards.

    1. Check the ADS key (nothing changes if it is bad). `client=None` skips the ADS: the layers
       are rebuilt from the days already saved in the store.
    2. Bring back the manifest and `state/bio/pending.json`; advance the ADS requests one step
       (`advance`): collect what finished, submit more. New saved days go to the store, then
       pending.json, before anything is patched, so a later failure loses no download.
    3. Pick up to `max_dates` published dates, newest first, that have a saved day and no
       biosphere layers yet (all with `force`), checking each day first so a date that fails its
       checks costs one small download, not its 648 point chunks.
    4. Download what the patch reads (those dates' point chunks, every existing biosphere PNG
       for the series, `clim/clim.json` for the manifest), patch, and upload, manifest last.
    5. Delete saved days older than the window.
    """
    from concurrent.futures import ThreadPoolExecutor

    from .deploy import MANIFEST, upload

    if client is not None:
        client.check_authentication()
    run = BioRun()
    if not store.get(MANIFEST, out / MANIFEST):
        log("bio: the store has no manifest yet: nothing to do")
        return run
    manifest = json.loads((out / MANIFEST).read_text())
    dates: list[str] = manifest.get("dates", [])
    if not dates:
        return run
    state = work / "bio"
    state.mkdir(parents=True, exist_ok=True)
    store.get(STATE_PREFIX + "pending.json", state / "pending.json")
    store.get(STATE_PREFIX + "history.json", state / "history.json")
    stored = {
        k.removeprefix(DAYS_PREFIX): v for k, v in store.list(DAYS_PREFIX).items()
        if k.endswith(".npz")
    }  # fmt: skip
    have = {date.fromisoformat(n.removesuffix(".npz")) for n in stored}
    patched_before = _load_patched(store, state)

    if client is not None:
        first = climate_owns_before(date.fromisoformat(max(dates)))
        wanted = [date.fromisoformat(d) for d in dates if date.fromisoformat(d) >= first]
        left = len(dates) - len(wanted)
        if left:
            log(f"bio: the {left} dates before {first} are for bio-climatology's downloads")
        deadline = now() + wait_s
        run.fetch = FetchResult()
        while True:
            step = advance(client, wanted, state, log, chunk_days=chunk_days, have=have)
            run.fetch.saved += step.saved
            run.fetch.submitted += step.submitted
            run.fetch.failed.update(step.failed)
            run.fetch.pending = step.pending
            for day in step.saved:  # the days first, then the requests that produced them
                store.put(f"{DAYS_PREFIX}{day}.npz", state / f"{day}.npz")
            for name in ("history.json", "pending.json"):  # what was learned, then what is queued
                if (state / name).is_file():
                    store.put(STATE_PREFIX + name, state / name)
            have |= set(step.saved)
            if not step.pending or now() >= deadline:
                break
            sleep(poll_s)
        log(
            f"bio: {len(run.fetch.saved)} days collected, {len(run.fetch.submitted)} requests "
            f"submitted, {len(run.fetch.pending)} waiting at the ADS"
        )

    published = store.list("fields/")

    def layers_wanted(d: str) -> tuple[str, ...]:
        """What the date should have: the ratios only if its sunlight and latent heat exist."""
        has = all(f"fields/{d}/{lid}.png" in published for lid in RATIO_INPUTS)
        return BIO_LAYERS if has else CAMS_LAYERS

    candidates = [
        d for d in sorted(dates, reverse=True)
        if date.fromisoformat(d) in have
        and (
            force
            or d not in patched_before  # not yet built with this definition of the layers
            or not all(f"fields/{d}/{lid}.png" in published for lid in layers_wanted(d))
        )
    ]  # fmt: skip
    todo: list[str] = []
    for day in candidates:
        if len(todo) >= max_dates:
            break
        if not (state / f"{day}.npz").is_file():
            store.get(f"{DAYS_PREFIX}{day}.npz", state / f"{day}.npz")
        mask_key = f"fields/{day}/g_max.png"
        if mask_key not in published:
            run.skipped[day] = "no g_max.png (the land-sea mask) for the date"
            log(f"::warning::bio {day}: {run.skipped[day]}")
            continue
        store.get(mask_key, out / mask_key)
        try:
            _prepare(out, work, day, basis, ratios=False)  # the CAMS checks only: cheap
        except BioValidationError as e:
            run.skipped[day] = str(e)
            log(f"::warning::bio {day}: left without biosphere layers: {e}")
            continue
        todo.append(day)

    if todo:
        keys = [k for d in todo for k in store.list(f"points/{d}/")]
        keys += [k for k in published if re.fullmatch(r"fields/[\d-]+/bio_\w+\.png", k)]
        keys += [  # the ratios' inputs: the day's published sunlight and latent heat
            f"fields/{d}/{lid}.png" for d in todo for lid in RATIO_INPUTS
            if f"fields/{d}/{lid}.png" in published
        ]
        keys += [  # the strip's numbers: the human layers' map, and the zonal file it goes in
            k for d in todo for k in (f"fields/{d}/human_q.png", f"zonal/{d}.json")
            if k in published or k.startswith("zonal/")
        ]
        keys += ["clim/clim.json"]
        with ThreadPoolExecutor(16) as pool:
            got = sum(pool.map(lambda k: store.get(k, out / k), keys))
        log(f"bio: downloaded {got} of {len(keys)} files for {len(todo)} dates")
        patched, skipped, stats = apply_to_out(out, work, todo, basis, log)
        run.patched, run.stats = patched, stats
        run.skipped.update(skipped)
        run.measured = _measure(out, patched)
        if patched:
            run.uploaded = upload(store, out, log)
            _save_patched(store, state, patched_before | set(patched))
            log(f"bio: wrote {run.measured}; {run.uploaded}")

    oldest = date.fromisoformat(min(dates))
    expired = [
        DAYS_PREFIX + name for name in stored
        if date.fromisoformat(name.removesuffix(".npz")) < oldest
    ]  # fmt: skip
    legacy = [k for k in store.list(STATE_PREFIX) if _LEGACY_DAY.fullmatch(k)]
    if expired or legacy:
        store.delete(expired + legacy)
    if expired:
        log(f"bio: {len(expired)} saved days older than the window deleted")
    if legacy:  # they have no `nee`: the days they stood for are asked for again
        log(f"bio: {len(legacy)} saved days of the old layout (no nee) deleted")
    return run
