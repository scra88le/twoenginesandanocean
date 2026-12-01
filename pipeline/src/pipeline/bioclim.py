"""The biosphere's Climate frames (milestone 29, PROPOSALS-v3 F16 "Modes").

There is no 1991-2020 record of CAMS's land fluxes, so the five biosphere layers get typical
months of the record there is: every COMPLETE calendar month from March 2024, each calendar
month averaged over the years that have it. A month with fewer than `MIN_YEARS` is left out and
the legend says so. The Year frame is day-weighted like the other Year frames.

A one-off, resumable job (`bio-climatology`, never waits on a queue for long):

1. CAMS, a span of up to six calendar months a request, one request queued at a time (the ADS's
   limit, and its queue is what takes the time: see `SPAN_MONTHS`): each month in a download is
   reduced to its mean 0.5 degree fluxes (`state/bio/clim/cams_{YYYY-MM}.npz`) and the download
   deleted. A month that comes back short of days is not saved. The same pass saves the
   published dates' own days (`state/bio/v2/`), which is how the daily layers are backfilled.
2. ERA5 monthly means of `ssr` and `slhf` (`climatology.RECENT`, merged by key) for the same
   months, so the derived frames' numerator and denominator cover the same period; one request
   per year for the months still missing, reduced to `state/bio/clim/era5_{YYYY-MM}.npz`.
3. Once both cover every complete month and the counts match: the frames (`bio_gpp`, `bio_reco`,
   `bio_nee` from the mean fluxes; `bio_eff` and `bio_wue` by applying the formula to the
   frame's mean inputs, not by averaging derived maps), their climate point chunks and series,
   `clim/clim.json`'s `bio` block, the strip's numbers in `clim/zonal/{frame}.json`, and the
   manifest, last.

Everything is kept in the object store between runs; a failure changes nothing published.
"""

from __future__ import annotations

import calendar
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np

from . import bio
from .climatology import MONTH_DAYS, RECENT, chunk_request, monthly_sums
from .fetch import _FAILED, submit

Month = tuple[int, int]  # (year, month)
FIRST_MONTH: Month = (2024, 3)  # the CAMS archive starts on 2024-03-01
MIN_YEARS = 2  # a calendar month needs at least this many complete months
STATE_PREFIX = "state/bio/clim/"  # CAMS month sums, ERA5 month sums, pending and history files
CAMS_MAX_QUEUED = 1  # the ADS's limit (docs/DECISIONS.md, 2026-12-01)
ERA5_MAX_QUEUED = 2  # the CDS's
FRAMES = tuple(f"{m:02d}" for m in range(1, 13)) + ("year",)
BIO_LAYERS = bio.BIO_LAYERS  # the five


def key(month: Month) -> str:
    return f"{month[0]}-{month[1]:02d}"


def parse_key(text: str) -> Month:
    year, mon = text.split("-")
    return int(year), int(mon)


def month_days(month: Month) -> int:
    return calendar.monthrange(*month)[1]


def complete_months(newest: date, first: Month = FIRST_MONTH) -> list[Month]:
    """The calendar months from `first` that end on or before `newest` (the newest published
    date: a month is only used once every one of its days is in the record)."""
    out: list[Month] = []
    year, mon = first
    while date(year, mon, month_days((year, mon))) <= newest:
        out.append((year, mon))
        year, mon = (year + 1, 1) if mon == 12 else (year, mon + 1)
    return out


# ---- small state files -------------------------------------------------------------------


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.replace(tmp, path)


def _pending(path: Path) -> dict[str, str]:
    return {k: v for k, v in _read_json(path).items() if isinstance(v, str)}


@dataclass
class Advance:
    saved: list[str] = field(default_factory=list)  # months reduced and saved this pass
    days: list[str] = field(default_factory=list)  # window days saved this pass (CAMS only)
    submitted: list[str] = field(default_factory=list)  # request IDs
    pending: dict[str, str] = field(default_factory=dict)  # request ID -> its month(s)
    failed: dict[str, str] = field(default_factory=dict)  # why, per request or month


def saved_months(state: Path, prefix: str) -> set[Month]:
    return {parse_key(p.stem.removeprefix(prefix)) for p in state.glob(f"{prefix}*.npz")}


# ---- CAMS: a span of months a request -----------------------------------------------------

# Months per request. A CAMS request runs for under a minute but waits in the ADS's shared queue
# for 5 minutes to nearly 4 hours, and only one may be queued (docs/DECISIONS.md, 2026-12-02),
# so the time to fetch the record is the number of requests: 6 months is 6 fields a day, about 9
# MB a day, so about 1.6 GB and about 1 100 of the limit of 10 000 fields, and the record of 32
# months is 6 requests instead of 32. A rejection for a reason other than the queue limit halves it.
SPAN_MONTHS = 6


def next_month(month: Month) -> Month:
    return (month[0] + 1, 1) if month[1] == 12 else (month[0], month[1] + 1)


def span_key(months: list[Month]) -> str:
    """"2025-03..2025-08" for six months, "2025-03" for one."""
    return key(months[0]) if len(months) == 1 else f"{key(months[0])}..{key(months[-1])}"


def parse_span(text: str) -> list[Month]:
    first, _, last = text.partition("..")
    out = [parse_key(first)]
    while out[-1] != parse_key(last or first):
        out.append(next_month(out[-1]))
    return out


def plan_spans(missing: list[Month], span: int = SPAN_MONTHS) -> list[list[Month]]:
    """Missing months -> requests: runs of consecutive months, at most `span` each, newest
    first (the recent days are the ones the daily layers wait for), each in date order."""
    spans: list[list[Month]] = []
    for month in sorted(set(missing), reverse=True):
        last = spans[-1] if spans else None
        if last is not None and next_month(month) == last[0] and len(last) < span:
            last.insert(0, month)
        else:
            spans.append([month])
    return spans


def cams_request(months: list[Month]) -> dict:
    """The request for whole `months`, which must be consecutive."""
    first = date(*months[0], 1)
    return bio.build_request([first, date(*months[-1], month_days(months[-1]))])


@dataclass
class Reduced:
    months: list[Month] = field(default_factory=list)  # whole months saved
    days: list[date] = field(default_factory=list)  # window days saved
    problems: dict[str, str] = field(default_factory=dict)  # month -> why it was not saved


def reduce_cams_span(
    path: Path,
    months: list[Month],
    state: Path,
    window_days: frozenset[date] | set[date] = frozenset(),
    have_days: frozenset[date] | set[date] = frozenset(),
    days_dir: Path | None = None,
) -> Reduced:
    """A downloaded span in one pass over its days. Each of `months` whose every day is in the
    file becomes `cams_{YYYY-MM}.npz`: its mean 0.5 degree fluxes `{"gpp", "reco", "nee"}`
    (kg m-2 s-1, the source's mass basis, positive: `bio.SOURCE_SIGN` is applied by the reader).
    A month with missing days is not saved, since it would be a biased "typical month", and is
    reported in `problems`. The same pass saves each day of `window_days` that is not in
    `have_days` as a 0.5 degree day in `days_dir` (what `bio.save_day` writes), so the daily
    layers' backfill comes out of the same download and costs no request of its own."""
    lat, lon = bio.chunk_grid(path)
    wanted = set(months)
    out = Reduced()
    done: set[Month] = set()
    current: Month | None = None
    total: dict[str, np.ndarray] = {}
    count = 0

    def finish() -> None:
        nonlocal current, total, count
        if current is None:
            return
        if count == month_days(current):
            # the regrid is linear: averaging first and regridding once is the same and much faster
            fields = {k: bio.regrid_half_degree(v / count, lat, lon) for k, v in total.items()}
            save_month(state / f"cams_{key(current)}.npz", fields, count)
            out.months.append(current)
        else:
            out.problems[key(current)] = f"{count} of {month_days(current)} days in the file"
        done.add(current)
        current, total, count = None, {}, 0

    for day, fields in bio.read_chunk(path):
        month = (day.year, day.month)
        if month not in wanted:
            continue  # a day that was not asked for
        if month != current:
            finish()
            if month in done:
                raise ValueError(f"the days of {key(month)} are not together in the file")
            current = month
        count += 1
        for k, v in fields.items():
            total[k] = total.get(k, 0.0) + v
        if days_dir is not None and day in window_days and day not in have_days:
            bio.save_day(
                days_dir / f"{day.isoformat()}.npz",
                {k: bio.regrid_half_degree(v, lat, lon) for k, v in fields.items()},
            )
            out.days.append(day)
    finish()
    for month in months:
        if month not in done:
            out.problems[key(month)] = "no days in the file"
    return out


def save_month(path: Path, fields: dict[str, np.ndarray], days: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp.npz")
    np.savez_compressed(
        tmp, days=np.int64(days), **{k: np.asarray(v, dtype="float32") for k, v in fields.items()}
    )
    tmp.replace(path)


def load_month(path: Path, names: tuple[str, ...]) -> dict[str, np.ndarray]:
    with np.load(path, allow_pickle=False) as z:
        missing = [k for k in names if k not in z.files]
        if missing:
            raise ValueError(f"{path.name}: no {missing}")
        return {k: z[k].astype("float64") for k in names}


def advance_cams(
    client,
    wanted: list[Month],
    state: Path,
    log: Callable[[str], None] = lambda _m: None,
    max_queued: int = CAMS_MAX_QUEUED,
    span: int = SPAN_MONTHS,
    window_days: frozenset[date] | set[date] = frozenset(),
    have_days: frozenset[date] | set[date] = frozenset(),
) -> Advance:
    """One step for the CAMS months: collect a finished request (reduce, save, delete the
    download), forget a failed one with the ADS's reason in the log, and submit the newest span
    of months still missing while fewer than `max_queued` are queued. Like `bio.advance`, never
    waits. A request rejected for any reason but the queue limit halves the months per request
    from then on (`history.json`, down to one), and the same span rejected
    `bio.REJECTION_LIMIT` times is left alone (delete `history.json` in the store to try
    again). Window days in the downloads are saved in `state/days/` (see `reduce_cams_span`)."""
    state.mkdir(parents=True, exist_ok=True)
    (state / "raw").mkdir(exist_ok=True)
    pending_path, history_path = state / "pending.json", state / "history.json"
    pending = _pending(pending_path)
    history = _read_json(history_path)
    rejected: dict = history.setdefault("rejected", {})
    result = Advance()

    for rid in list(pending):
        months = parse_span(pending[rid])
        label = span_key(months)
        try:
            remote = client.get_remote(rid)
            status = remote.status
        except Exception as e:  # noqa: BLE001 - transient: look again next run
            log(f"bio-clim {rid}: status not read: {type(e).__name__}: {e}")
            continue
        if status == "successful":
            path = state / "raw" / f"{rid}.nc"
            try:
                remote.download(str(path))
                got = reduce_cams_span(
                    path, months, state, window_days, have_days, state / "days"
                )
                result.saved += [key(m) for m in got.months]
                result.days += [d.isoformat() for d in got.days]
                for month, why in got.problems.items():
                    result.failed[f"{rid}:{month}"] = f"{month} not saved: {why}"
                    # a month that comes back short is asked for again, as a request of its own,
                    # but not for ever: it counts like a rejection (the ADS may truly lack a day)
                    entry = rejected.setdefault(month, {"n": 0})
                    entry.update(n=entry["n"] + 1, status="short", reason=why)
                    _write_json(history_path, history)
                log(
                    f"bio-clim {rid}: collected {label}: {len(got.months)} months, "
                    f"{len(got.days)} window days"
                )
            except Exception as e:  # noqa: BLE001 - expired or unreadable: ask again
                result.failed[rid] = f"{label} not collected: {type(e).__name__}: {e}"
                log(f"bio-clim {rid}: {result.failed[rid]}")
            finally:
                path.unlink(missing_ok=True)
        elif status in bio._FAILED:
            reason = bio.failure_reason(remote)
            log(f"bio-clim {rid}: {status} ({label}): {reason}")
            if bio._QUEUE_LIMIT.search(reason):
                log(f"bio-clim {rid}: the ADS's queue limit; asking for {label} again")
            else:
                entry = rejected.setdefault(label, {"n": 0})
                entry.update(n=entry["n"] + 1, status=status, reason=reason[:300])
                if len(months) > 1:  # the size is the likeliest cause: half as many months
                    history["span_months"] = min(
                        history.get("span_months", span), len(months) // 2
                    )
                result.failed[rid] = f"{label} {status}: {reason}"
                _write_json(history_path, history)
        else:
            continue
        del pending[rid]
        _write_json(pending_path, pending)

    have = saved_months(state, "cams_")
    queued = {m for text in pending.values() for m in parse_span(text)}
    size = max(1, min(span, history.get("span_months", span)))
    for months in plan_spans([m for m in wanted if m not in have | queued], size):
        if len(pending) >= max_queued:
            break
        label = span_key(months)
        tried = rejected.get(label, {})
        if tried.get("n", 0) >= bio.REJECTION_LIMIT:
            result.failed[label] = (
                f"given up: the ADS rejected {label} {tried['n']} times "
                f"({tried.get('reason', 'no reason')}); delete state/bio/clim/history.json "
                "in the store to try again"
            )
            log(f"bio-clim {label}: {result.failed[label]}")
            continue
        try:
            remote = client.submit(bio.ADS_COLLECTION, cams_request(months))
        except Exception as e:  # noqa: BLE001 - probably shared: stop for this run
            result.failed[label] = f"not submitted: {type(e).__name__}: {e}"
            log(f"bio-clim {label}: {result.failed[label]}")
            break
        pending[remote.request_id] = label
        _write_json(pending_path, pending)
        result.submitted.append(remote.request_id)
        log(f"bio-clim {remote.request_id}: submitted {label} ({len(months)} months)")
    _write_json(pending_path, pending)
    result.pending = dict(pending)
    return result


# ---- ERA5: the same months, by year -------------------------------------------------------

ERA5_NAMES = ("ssr", "le")  # `tidy_dataset` turns slhf into le (upward positive)


def era5_requests(months: list[Month]) -> list[tuple[int, list[int]]]:
    """(year, its months) of the requests that cover `months`, one per year: a request lists
    only the months wanted, because the CDS refuses combinations that do not exist."""
    by_year: dict[int, list[int]] = {}
    for year, mon in sorted(months):
        by_year.setdefault(year, []).append(mon)
    return sorted(by_year.items())


def reduce_era5(path: Path, state: Path, year: int, wanted: list[int]) -> list[Month]:
    """A downloaded year -> `era5_{YYYY-MM}.npz` per month: the month's mean `ssr` (W m-2) and
    `le` (W m-2), converted and regridded as the daily data are (`climatology.monthly_sums`:
    each calendar month appears once in a one-year request, so its sum is the month)."""
    sums = monthly_sums(path, RECENT)
    got: list[Month] = []
    for mon in wanted:
        n = int(sums["count"].sel(month=mon))
        if n != 1:
            raise ValueError(f"{year}-{mon:02d}: {n} fields in the download, expected 1")
        fields = {k: sums[k].sel(month=mon).values for k in ERA5_NAMES}
        save_month(state / f"era5_{key((year, mon))}.npz", fields, month_days((year, mon)))
        got.append((year, mon))
    return got


def advance_era5(
    client,
    wanted: list[Month],
    state: Path,
    log: Callable[[str], None] = lambda _m: None,
    max_queued: int = ERA5_MAX_QUEUED,
) -> Advance:
    """The same step for ERA5, which can queue for hours, so it never waits: requests are
    remembered in `pending_era5.json` ({request ID: "YYYY: 3,4,5"}) and collected on a later run."""
    state.mkdir(parents=True, exist_ok=True)
    pending_path = state / "pending_era5.json"
    pending = _pending(pending_path)
    result = Advance()

    def parse(text: str) -> tuple[int, list[int]]:
        year, mons = text.split(":")
        return int(year), [int(x) for x in mons.split(",")]

    for rid in list(pending):
        year, mons = parse(pending[rid])
        try:
            status = client.get_remote(rid).status
        except Exception as e:  # noqa: BLE001
            log(f"bio-clim ERA5 {rid}: status not read: {type(e).__name__}: {e}")
            continue
        if status == "successful":
            path = state / "raw" / f"era5_{rid}.zip"
            path.parent.mkdir(exist_ok=True)
            try:
                client.get_remote(rid).download(str(path))
                result.saved += [key(m) for m in reduce_era5(path, state, year, mons)]
                log(f"bio-clim ERA5 {rid}: collected {year} months {mons}")
            except Exception as e:  # noqa: BLE001
                result.failed[rid] = f"{year} {mons} not collected: {type(e).__name__}: {e}"
                log(f"bio-clim ERA5 {rid}: {result.failed[rid]}")
            finally:
                path.unlink(missing_ok=True)
        elif status in _FAILED:
            result.failed[rid] = f"{year} {mons}: request {status}"
            log(f"bio-clim ERA5 {rid}: {status} ({year} {mons})")
        else:
            continue
        del pending[rid]
        _write_json(pending_path, pending)

    have = saved_months(state, "era5_")
    asked = {(y, m) for text in pending.values() for y, ms in [parse(text)] for m in ms}
    missing = [m for m in wanted if m not in have | asked]
    for year, mons in era5_requests(missing):
        if len(pending) >= max_queued:
            break
        spec = chunk_request(year, year, RECENT, months=tuple(mons))
        try:
            rid = submit(client, spec)
        except Exception as e:  # noqa: BLE001
            result.failed[f"{year}"] = f"not submitted: {type(e).__name__}: {e}"
            log(f"bio-clim ERA5 {year}: {result.failed[str(year)]}")
            break
        pending[rid] = f"{year}: " + ",".join(str(m) for m in mons)
        _write_json(pending_path, pending)
        result.submitted.append(rid)
        log(f"bio-clim ERA5 {rid}: submitted {year} months {mons}")
    _write_json(pending_path, pending)
    result.pending = dict(pending)
    return result


# ---- typical months and frames ------------------------------------------------------------


@dataclass
class Typical:
    """The inputs of each calendar month that has enough years, and what was left out."""

    fields: dict[int, dict[str, np.ndarray]]  # calendar month -> mean input fields
    years: dict[int, list[int]]  # calendar month -> the years averaged
    left_out: list[int]  # calendar months with fewer than MIN_YEARS


def typical_months(
    cams: dict[Month, dict[str, np.ndarray]], era5: dict[Month, dict[str, np.ndarray]]
) -> Typical:
    """Average each calendar month over the complete months that CAMS and ERA5 BOTH have, so
    the numerator and denominator of `bio_eff` and `bio_wue` cover the same months."""
    both = sorted(set(cams) & set(era5))
    fields: dict[int, dict[str, np.ndarray]] = {}
    years: dict[int, list[int]] = {}
    left_out: list[int] = []
    for mon in range(1, 13):
        ms = [m for m in both if m[1] == mon]
        if len(ms) < MIN_YEARS:
            left_out.append(mon)
            continue
        years[mon] = [m[0] for m in ms]
        fields[mon] = {
            k: np.mean([(cams[m] | era5[m])[k] for m in ms], axis=0)
            for k in (*bio.SOURCE_SIGN, *ERA5_NAMES)
        }
    return Typical(fields, years, left_out)


def annual_inputs(fields: dict[int, dict[str, np.ndarray]]) -> dict[str, np.ndarray] | None:
    """The Year frame's inputs: the day-weighted mean of the twelve months' mean inputs, as for
    the other Year frames (`climatology.annual_mean`). None if a month is missing."""
    if any(m not in fields for m in range(1, 13)):
        return None
    w = MONTH_DAYS / MONTH_DAYS.sum()
    names = fields[1].keys()
    return {k: sum(w[m - 1] * fields[m][k] for m in range(1, 13)) for k in names}


@dataclass
class Frame:
    codes: dict[str, np.ndarray]  # layer id -> (360, 720) uint16
    stats: dict


def frame_codes(
    inputs: dict[str, np.ndarray], ocean: np.ndarray, basis: str | None = None
) -> Frame:
    """One frame's five layers from its mean inputs: the CAMS fluxes (kg m-2 s-1) and ERA5's
    `ssr` and `le` (W m-2). The same function as a day's (`bio.day_layers`), so the daily and
    climate layers cannot drift apart; its world-GPP check applies to every frame."""
    day = bio.day_layers(
        {k: inputs[k] for k in bio.SOURCE_SIGN},
        ocean,
        basis,
        asr_sfc=inputs["ssr"],
        le=inputs["le"],
    )
    return Frame(day.codes, day.stats)


def bio_block(typ: Typical, newest: Month, basis: str) -> dict:
    """What `clim/clim.json` says about the frames: the label the legend puts before "typical
    July", the years each month averaged, and the months left out."""
    ys = sorted({y for v in typ.years.values() for y in v})
    span = f"{ys[0]}–{ys[-1]}" if len(ys) > 1 else str(ys[0])
    return {
        "label": f"CAMS {span}",
        "period": f"{FIRST_MONTH[0]}-{FIRST_MONTH[1]:02d} to {key(newest)}",
        "months": {f"{m:02d}": len(typ.years[m]) for m in sorted(typ.years)},
        "left_out": [f"{m:02d}" for m in typ.left_out],
        "through": key(newest),
        "basis": basis,
    }


# ---- publishing the frames ----------------------------------------------------------------


def _put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def frame_ocean(out: Path, frame: str) -> np.ndarray:
    """The ocean mask of a frame: where its published `g_max` (a land-only layer, masked by
    ERA5's land-sea mask) is masked, as for the daily layers."""
    path = out / "clim" / frame / "g_max.png"
    if not path.is_file():
        raise FileNotFoundError(f"no clim/{frame}/g_max.png (the land-sea mask) in the data root")
    return bio.ocean_mask_from_png(path.read_bytes())


def apply_to_out(
    out: Path,
    typ: Typical,
    newest: Month,
    basis: str | None = None,
    log: Callable[[str], None] = print,
) -> dict:
    """Write the frames into a data root that holds the published climate files they patch:
    `clim/{frame}/bio_*.png`; the climate point chunks (`clim/points/{frame}/`, upgraded to the
    current layout); `clim/series` and `clim/year/series` for each layer; the strip's numbers
    in `clim/zonal/{frame}.json`; `clim/clim.json` (its layers and a `bio` block); and, last,
    the manifest. Every frame is built and checked first and nothing is written if one fails.
    Returns counts and the stats per frame."""
    from .encode import NODATA, scalar_png
    from .points import _tiles, patch_point_fields
    from .publish import refresh_manifest

    basis = basis or bio.mass_basis()
    index_path = out / "clim" / "clim.json"
    if not index_path.is_file():
        raise FileNotFoundError("no clim/clim.json: the climatology is not published")
    inputs = {f"{m:02d}": typ.fields[m] for m in sorted(typ.fields)}
    year = annual_inputs(typ.fields)
    if year is not None:
        inputs["year"] = year
    built: dict[str, Frame] = {}
    for frame, fields in inputs.items():  # all of them first: a failure writes nothing
        try:
            built[frame] = frame_codes(fields, frame_ocean(out, frame), basis)
        except bio.BioValidationError as e:
            raise bio.BioValidationError(f"frame {frame}: {e}") from e

    counts = {"frames": len(built), "files": 0, "left_out": list(typ.left_out), "stats": {}}
    for frame, fr in built.items():
        for lid, codes in fr.codes.items():
            _put(out / "clim" / frame / f"{lid}.png", scalar_png(codes))
        folder = out / "clim" / "points" / frame
        counts["files"] += len(fr.codes) + (
            patch_point_fields(folder, fr.codes) if folder.is_dir() else 0
        )
        human = bio.human_world_tw(out / "clim" / frame / "human_q.png")
        if not bio.patch_zonal(
            out / "clim" / "zonal" / f"{frame}.json", fr.stats["world_gpp_tw"], human,
            bio_block(typ, newest, basis)["label"],
        ):  # fmt: skip
            log(f"::warning::bio-clim {frame}: no clim/zonal/{frame}.json for the strip's numbers")
        counts["stats"][frame] = fr.stats
        s = fr.stats
        log(
            f"bio-clim {frame}: world GPP {s['world_gpp_tw']:.1f} TW, respiration "
            f"{s['world_reco_tw']:.1f} TW, net {s['world_nee_tw']:+.1f} TW; clipped "
            f"{sum(s[lid]['clipped'] for lid in fr.codes)}"
        )
    for lid in BIO_LAYERS:
        months = np.stack(
            [
                built[f"{m:02d}"].codes[lid] if f"{m:02d}" in built
                else np.full((360, 720), NODATA, dtype="<u2")  # a month left out: no data
                for m in range(1, 13)
            ]
        )
        for (tx, ty), tile in _tiles(months):
            _put(out / "clim" / "series" / lid / f"{tx}_{ty}.bin", tile.tobytes())
        if "year" in built:
            for (tx, ty), tile in _tiles(built["year"].codes[lid][None]):
                _put(out / "clim" / "year" / "series" / lid / f"{tx}_{ty}.bin", tile.tobytes())
        counts["files"] += 648 * (2 if "year" in built else 1)

    index = json.loads(index_path.read_text())
    index["layers"] = [*index["layers"], *(lid for lid in BIO_LAYERS if lid not in index["layers"])]
    index["bio"] = bio_block(typ, newest, basis)
    _put(index_path, json.dumps(index, indent=1).encode())
    refresh_manifest(out, add_layers=list(BIO_LAYERS))  # last: the front end reads it first
    if "year" in built:
        s = built["year"].stats
        ratio = abs(s["world_nee_tw"]) / s["world_gpp_tw"]
        log(
            f"bio-clim year: |<bio_nee>| is {100 * ratio:.1f} % of <bio_gpp> "
            "(the acceptance test says under 5 %)"
        )
        counts["year_nee_over_gpp_pct"] = 100 * ratio
    return counts


# ---- the job -------------------------------------------------------------------------------


@dataclass
class ClimRun:
    cams: Advance | None = None
    era5: Advance | None = None
    waiting_for: list[str] = field(default_factory=list)  # what the frames still need
    built: dict | None = None
    uploaded: object | None = None


def _sync_up(store, state: Path, log) -> None:
    """Put the state files (sums, pending, history) and the window days the downloads gave
    (`state/days/`, to the daily layers' `bio.DAYS_PREFIX`) in the store: before anything is
    built, so a later failure loses no download."""
    for path in sorted(state.glob("*")):
        if path.is_file() and path.suffix in (".npz", ".json"):
            store.put(STATE_PREFIX + path.name, path)
    for path in sorted((state / "days").glob("*.npz")):
        store.put(bio.DAYS_PREFIX + path.name, path)
        path.unlink()  # the runner is gone afterwards: the store has it


def run_bio_climatology(
    store,
    out: Path,
    work: Path,
    ads,
    cds,
    basis: str | None = None,
    force: bool = False,
    wait_s: float = 0.0,
    poll_s: float = bio.POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
    log: Callable[[str], None] = lambda _m: None,
    span: int = SPAN_MONTHS,
) -> ClimRun:
    """One resumable pass of the one-off job; run it until `waiting_for` is empty.

    1. Check both keys (nothing changes if either is bad). `ads` or `cds` None skips that side.
    2. Download the manifest and the state; work out the complete months from the newest date.
    3. Advance CAMS, one month at a time, waiting up to `wait_s` for each in turn; advance ERA5
       without waiting. New state goes to the store at once.
    4. When both cover every complete month: build the frames (needs the published climate
       files, downloaded here), upload, manifest last. Skipped if the frames already cover the
       newest complete month (`force` builds anyway).
    """
    from concurrent.futures import ThreadPoolExecutor

    from .deploy import MANIFEST, upload

    for c in (ads, cds):
        if c is not None:
            c.check_authentication()
    run = ClimRun()
    if not store.get(MANIFEST, out / MANIFEST):
        log("bio-clim: the store has no manifest yet: nothing to do")
        return run
    dates = json.loads((out / MANIFEST).read_text()).get("dates", [])
    if not dates:
        return run
    newest = date.fromisoformat(max(dates))
    wanted = complete_months(newest)
    log(f"bio-clim: {len(wanted)} complete months, {key(wanted[0])} to {key(wanted[-1])}")
    state = work / "bio_clim"
    state.mkdir(parents=True, exist_ok=True)
    for k in store.list(STATE_PREFIX):
        store.get(k, state / k.removeprefix(STATE_PREFIX))
    # The published dates' days come out of the same downloads: the daily job leaves the days of
    # complete months to this job (`bio.climate_owns_before`), so it needs no request of its own.
    window = {date.fromisoformat(d) for d in dates}
    stored_days = {
        date.fromisoformat(k.removeprefix(bio.DAYS_PREFIX).removesuffix(".npz"))
        for k in store.list(bio.DAYS_PREFIX) if k.endswith(".npz")
    }  # fmt: skip

    if ads is not None:
        deadline = now() + wait_s
        run.cams = Advance()
        while True:
            step = advance_cams(
                ads, wanted, state, log, span=span, window_days=window, have_days=stored_days
            )
            stored_days |= {date.fromisoformat(d) for d in step.days}
            run.cams.days += step.days
            run.cams.saved += step.saved
            run.cams.submitted += step.submitted
            run.cams.failed.update(step.failed)
            run.cams.pending = step.pending
            _sync_up(store, state, log)
            if not step.pending or now() >= deadline:
                break
            sleep(poll_s)
    if cds is not None:
        run.era5 = advance_era5(cds, wanted, state, log)
        _sync_up(store, state, log)

    have_cams = saved_months(state, "cams_")
    have_era5 = saved_months(state, "era5_")
    run.waiting_for = (
        [f"CAMS {key(m)}" for m in wanted if m not in have_cams]
        + [f"ERA5 {key(m)}" for m in wanted if m not in have_era5]
    )
    if run.waiting_for:
        few = ", ".join(run.waiting_for[:6])
        log(f"bio-clim: waiting for {len(run.waiting_for)} month(s): {few} ...")
        return run

    store.get("clim/clim.json", out / "clim" / "clim.json")
    index = _read_json(out / "clim" / "clim.json")
    if not index:
        log("::warning::bio-clim: the store has no clim/clim.json: publish the climatology first")
        return run
    if not force and (index.get("bio") or {}).get("through") == key(wanted[-1]):
        log(f"bio-clim: the frames already run through {key(wanted[-1])}; nothing to build")
        return run

    cams = {m: load_month(state / f"cams_{key(m)}.npz", tuple(bio.SOURCE_SIGN)) for m in wanted}
    era5 = {m: load_month(state / f"era5_{key(m)}.npz", ERA5_NAMES) for m in wanted}
    typ = typical_months(cams, era5)

    keys = ["clim/clim.json"]
    for frame in FRAMES:
        keys += [f"clim/{frame}/g_max.png", f"clim/{frame}/human_q.png", f"clim/zonal/{frame}.json"]
        keys += store.list(f"clim/points/{frame}/")
    with ThreadPoolExecutor(16) as pool:
        got = sum(pool.map(lambda k: store.get(k, out / k), keys))
    log(f"bio-clim: downloaded {got} of {len(keys)} published climate files")
    run.built = apply_to_out(out, typ, wanted[-1], basis, log)
    run.uploaded = upload(store, out, log)  # the manifest last
    log(f"bio-clim: built {run.built['frames']} frames; {run.uploaded}")
    return run

