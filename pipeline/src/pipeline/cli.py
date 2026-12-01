"""Command-line entry point: fetch, build, backfill, climatology, daily, ocean, bio, human-static,
human, upload."""

import argparse
import os
import sys
import time
from datetime import date
from pathlib import Path


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"not a valid YYYY-MM-DD date: {text!r}") from e


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="download the raw ERA5 archives for one date")
    fetch.add_argument("--date", required=True, type=_date, help="YYYY-MM-DD")
    fetch.add_argument("--raw", type=Path, default=Path("raw"))
    fetch.add_argument("--wait", action="store_true", help="poll until everything is downloaded")

    tidy = sub.add_parser("tidy", help="convert one date's raw archives to a tidy NetCDF")
    tidy.add_argument("--date", required=True, type=_date, help="YYYY-MM-DD")
    tidy.add_argument("--raw", type=Path, default=Path("raw"))
    tidy.add_argument("--work", type=Path, default=Path("work"))

    build = sub.add_parser("build", help="derive, encode and publish one date")
    build.add_argument("--date", required=True, type=_date, help="YYYY-MM-DD")
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--raw", type=Path, default=Path("raw"))
    build.add_argument("--work", type=Path, default=Path("work"))

    rebuild = sub.add_parser("rebuild", help="rebuild every published date from tidy files")
    rebuild.add_argument("--out", type=Path, required=True)
    rebuild.add_argument("--raw", type=Path, default=Path("raw"))
    rebuild.add_argument("--work", type=Path, default=Path("work"))

    series = sub.add_parser("series", help="rebuild the daily series chunks")
    series.add_argument("--out", type=Path, required=True)

    store_default = os.environ.get("STORE_URL")
    daily = sub.add_parser(
        "daily", help="collect and submit CDS requests, build new dates and publish them to a store"
    )
    daily.add_argument("--store", default=store_default, help="file:///dir or s3://bucket[/prefix]")
    daily.add_argument("--days", type=int, default=10, help="how many recent dates to attempt")
    daily.add_argument("--out", type=Path, default=Path("out"))
    daily.add_argument("--raw", type=Path, default=Path("raw"))
    daily.add_argument("--work", type=Path, default=Path("work"))

    ocean = sub.add_parser(
        "ocean",
        help="build the AMOC overlay (Copernicus Marine GLO12) for the published dates",
    )
    ocean.add_argument(
        "--store",
        default=None,
        help="the daily job: state from and publish to this store (file:///dir or "
        "s3://bucket[/prefix]); without it ./out is updated in place",
    )
    ocean.add_argument(
        "--max-fetch", type=int, default=None, help="days to download in this run (default 15)"
    )
    ocean.add_argument("--out", type=Path, default=Path("out"))
    ocean.add_argument("--work", type=Path, default=Path("work"))

    bio_p = sub.add_parser(
        "bio",
        help="the daily job's land-biosphere step: CAMS gross primary production and "
        "respiration for the published dates (needs ADSAPI_URL and ADSAPI_KEY)",
    )
    bio_p.add_argument(
        "--store", default=store_default, help="state from and publish to this store"
    )
    bio_p.add_argument(
        "--max-dates", type=int, default=None, help="dates to patch in this run (default 15)"
    )
    bio_p.add_argument(
        "--wait-minutes",
        type=float,
        default=25.0,
        help="minutes to wait for the ADS's requests, one at a time, before leaving what is "
        "still queued for the next run (default 25; 0 never waits)",
    )
    bio_p.add_argument(
        "--basis",
        choices=("co2", "carbon"),
        default=None,
        help="CO2 mass or carbon mass (default: BIO_MASS_BASIS in the environment, else co2)",
    )
    bio_p.add_argument(
        "--force", action="store_true", help="rebuild dates that already have the layers"
    )
    bio_p.add_argument(
        "--rebuild",
        action="store_true",
        help="no ADS: build from the days already saved in the store (after changing --basis)",
    )
    bio_p.add_argument("--out", type=Path, default=Path("out"))
    bio_p.add_argument("--work", type=Path, default=Path("work"))

    bioclim_p = sub.add_parser(
        "bio-climatology",
        help="one-off, resumable: typical months of the CAMS record for the five biosphere "
        "layers (needs ADSAPI_URL, ADSAPI_KEY and the CDS key)",
    )
    bioclim_p.add_argument(
        "--store", default=store_default, help="state from and publish to this store"
    )
    bioclim_p.add_argument(
        "--wait-minutes",
        type=float,
        default=60.0,
        help="minutes to wait for the ADS's requests, one month at a time (default 60; "
        "ERA5 is never waited for: run again later)",
    )
    bioclim_p.add_argument(
        "--span-months",
        type=int,
        default=None,
        help="months per CAMS request (default 6: about 1.6 GB; halved if the ADS rejects it)",
    )
    bioclim_p.add_argument(
        "--basis", choices=("co2", "carbon"), default=None, help="as for `bio`"
    )
    bioclim_p.add_argument(
        "--force", action="store_true", help="build the frames even if they are up to date"
    )
    bioclim_p.add_argument("--out", type=Path, default=Path("out"))
    bioclim_p.add_argument("--work", type=Path, default=Path("work"))

    upload = sub.add_parser("upload", help="publish a local data root to a store")
    upload.add_argument(
        "--store", default=store_default, help="file:///dir or s3://bucket[/prefix]"
    )
    upload.add_argument("--out", type=Path, required=True)

    compress = sub.add_parser(
        "compress-store",
        help="one-off: store the point and series chunks already published gzip-compressed",
    )
    compress.add_argument(
        "--store", default=store_default, help="file:///dir or s3://bucket[/prefix]"
    )

    checks = sub.add_parser(
        "check-sources", help="ask the public catalogues what proposal v3's datasets are called"
    )
    checks.add_argument("--out", type=Path, default=Path("work/source-checks.md"))
    checks.add_argument(
        "--probe-era5",
        action="store_true",
        help="also make one real ERA5 request for the new inputs (needs the CDS key)",
    )
    checks.add_argument(
        "--probe-cams",
        action="store_true",
        help="also make one real CAMS request for one forecast day (needs ADSAPI_URL, ADSAPI_KEY)",
    )
    checks.add_argument(
        "--inspect-cams",
        nargs="?",
        const="",
        default=None,
        metavar="REQUEST_IDS",
        help="read the ADS's side of the bio job's requests: comma-separated request IDs, or "
        "none for the account's newest jobs; their status, reason and the cost estimate of "
        "requests of 1, 2, 5 and 10 days (needs ADSAPI_URL, ADSAPI_KEY)",
    )
    checks.add_argument(
        "--probe-cams-wait",
        type=float,
        default=60.0,
        help="minutes to wait for the CAMS request before leaving it queued (default 60)",
    )

    clim = sub.add_parser("climatology", help="fetch and publish the 1991-2020 climatology")
    clim.add_argument("--out", type=Path, required=True)
    clim.add_argument("--raw", type=Path, default=Path("raw"))
    clim.add_argument("--work", type=Path, default=Path("work"))
    clim.add_argument("--wait", action="store_true", help="keep going until it is published")
    clim.add_argument(
        "--partial",
        action="store_true",
        help="don't wait for every request: publish from the parts that have arrived "
        "(still queues what is missing)",
    )

    lw = sub.add_parser("fetch-str", help="add surface net longwave (lw_up) to tidy files")
    lw.add_argument("--raw", type=Path, default=Path("raw"))
    lw.add_argument("--work", type=Path, default=Path("work"))
    lw.add_argument("--wait", action="store_true", help="keep going until every date has it")

    backfill = sub.add_parser("backfill", help="fetch and build the last N available days")
    backfill.add_argument("--days", type=int, default=90)
    backfill.add_argument("--out", type=Path, required=True)
    backfill.add_argument("--raw", type=Path, default=Path("raw"))
    backfill.add_argument("--work", type=Path, default=Path("work"))
    backfill.add_argument("--wait", action="store_true", help="keep going until nothing is pending")

    human = sub.add_parser(
        "human-static",
        help="build the technosphere's annual component grids (work/human/human_YEAR.nc)",
    )
    human.add_argument("--inputs", type=Path, default=Path("raw/human"), help="input folder")
    human.add_argument("--year", type=int, help="energy year (default: the latest complete one)")
    human.add_argument("--edgar", type=Path, help="EDGAR gridmaps (default: INPUTS/edgar)")
    human.add_argument("--work", type=Path, default=Path("work"))
    human.add_argument("--fetch", action="store_true", help="download missing inputs first")
    human.add_argument(
        "--no-edgar", action="store_true", help="with --fetch: skip EDGAR (smoke runs only)"
    )
    human.add_argument("--store", help="then put the grids in s3://BUCKET/state/human/")

    apply = sub.add_parser(
        "human",
        help="add the human layers to published dates and the climate frames of --out",
    )
    apply.add_argument("--out", type=Path, default=Path("out"))
    apply.add_argument("--work", type=Path, default=Path("work"))
    apply.add_argument("--start", default=None, help="first date (default 2026-07-28)")
    apply.add_argument("--force", action="store_true", help="redo dates that have them")
    apply.add_argument("--store", help="then put the grids and normals in state/human/")
    apply.add_argument(
        "--sync",
        action="store_true",
        help="with --store: first fetch what is needed from the published data root (no local "
        "--out required), and publish the result afterwards, manifest last",
    )
    return parser


def _fetch(args: argparse.Namespace) -> int:
    from .fetch import client, fetch_date

    c = client()
    delay = 30.0
    while True:
        pending = fetch_date(c, args.date, args.raw)
        if not pending:
            print(f"{args.date}: all archives downloaded to {args.raw}")
            return 0
        print(f"{args.date}: waiting on {', '.join(pending)}")
        if not args.wait:
            return 0
        time.sleep(delay)
        delay = min(delay * 1.5, 300.0)  # exponential backoff, capped at 5 minutes


def _tidy(args: argparse.Namespace) -> int:
    from .tidy import build_tidy, write_tidy

    try:
        ds = build_tidy(args.date, args.raw)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"wrote {write_tidy(ds, args.work)}")
    return 0


def _build(args: argparse.Namespace) -> int:
    from .run import build_date

    try:
        problems = build_date(args.date, args.raw, args.work, args.out)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 1
    if problems:
        print(f"{args.date}: not published: {'; '.join(problems)}", file=sys.stderr)
        return 1
    from .points import build_series

    print(f"published {args.date} to {args.out}; series: rebuilt {build_series(args.out)} files")
    return 0


def _need_store(args: argparse.Namespace) -> str | None:
    if not args.store:
        print(
            "no store: pass --store or set STORE_URL (file:///dir or s3://bucket[/prefix])",
            file=sys.stderr,
        )
    return args.store


def _daily(args: argparse.Namespace) -> int:
    from .daily import run_daily
    from .fetch import client
    from .store import open_store

    if not _need_store(args):
        return 2
    result = run_daily(
        open_store(args.store), client(), args.raw, args.work, args.out, days=args.days,
        log=lambda msg: print(msg, flush=True),
    )  # fmt: skip
    print(
        f"built {len(result.built)}, failed {len(result.failed)}, "
        f"{len(result.pending)} CDS request(s) still pending"
    )
    for day, problems in result.failed.items():
        print(f"::error::{day} not published: {'; '.join(problems)}", file=sys.stderr)
    return 1 if result.failed else 0


def _ocean(args: argparse.Namespace) -> int:
    from . import ocean
    from .store import open_store

    log = lambda msg: print(msg, flush=True)  # noqa: E731
    n = args.max_fetch if args.max_fetch is not None else ocean.MAX_FETCH
    if args.store:
        result = ocean.run_ocean_daily(open_store(args.store), args.out, args.work, n, log=log)
    else:
        result = ocean.run_ocean(args.out, args.work, n, log=log)
    print(f"ocean: fetched {len(result.fetched)} days, built {len(result.built)} dates")
    for day, problem in result.failed.items():
        print(f"::error::ocean {day} not fetched: {problem}", file=sys.stderr)
    return 1 if result.failed else 0


def _bio(args: argparse.Namespace) -> int:
    from . import bio
    from .store import open_store

    if not args.store:
        print("bio needs a store: pass --store or set STORE_URL", file=sys.stderr)
        return 2
    log = lambda msg: print(msg, flush=True)  # noqa: E731
    run = bio.run_bio_daily(
        open_store(args.store), args.out, args.work,
        None if args.rebuild else bio.client(),
        args.max_dates if args.max_dates is not None else bio.MAX_DATES,
        args.basis, args.force, log, wait_s=args.wait_minutes * 60,
    )  # fmt: skip
    print(f"bio: patched {len(run.patched)} dates, skipped {len(run.skipped)}")
    for day, why in run.skipped.items():
        print(f"::error::bio {day} left without biosphere layers: {why}", file=sys.stderr)
    failed = run.fetch.failed if run.fetch else {}
    for key, why in failed.items():
        print(f"::error::bio request {key}: {why}", file=sys.stderr)
    return 1 if run.skipped or failed else 0


def _bio_climatology(args: argparse.Namespace) -> int:
    from . import bio, bioclim
    from .fetch import client as cds_client
    from .store import open_store

    if not args.store:
        print("bio-climatology needs a store: pass --store or set STORE_URL", file=sys.stderr)
        return 2
    log = lambda msg: print(msg, flush=True)  # noqa: E731
    run = bioclim.run_bio_climatology(
        open_store(args.store), args.out, args.work, bio.client(), cds_client(),
        args.basis, args.force, args.wait_minutes * 60, log=log,
        span=args.span_months or bioclim.SPAN_MONTHS,
    )  # fmt: skip
    failed = {**(run.cams.failed if run.cams else {}), **(run.era5.failed if run.era5 else {})}
    for key, why in failed.items():
        print(f"::error::bio-climatology {key}: {why}", file=sys.stderr)
    if run.waiting_for:
        print(f"bio-climatology: not finished, {len(run.waiting_for)} month(s) still to come: "
              "run it again", flush=True)  # fmt: skip
    else:
        print("bio-climatology: frames are up to date", flush=True)
    return 1 if failed else 0


def _upload(args: argparse.Namespace) -> int:
    from .deploy import upload
    from .store import open_store

    if not _need_store(args):
        return 2
    result = upload(open_store(args.store), args.out, log=lambda msg: print(msg, flush=True))
    print(f"{result.uploaded} uploaded, {result.skipped} unchanged, {result.deleted} deleted")
    return 0


def _compress_store(args: argparse.Namespace) -> int:
    from .deploy import compress_store
    from .store import open_store

    if not _need_store(args):
        return 2
    result = compress_store(open_store(args.store), log=lambda msg: print(msg, flush=True))
    print(f"{result.uploaded} uploaded, {result.skipped} unchanged")
    return 0


def _check_sources(args: argparse.Namespace) -> int:
    from . import sources

    era5 = None
    if args.probe_era5:
        from .fetch import client

        def era5() -> list[str]:
            return sources.probe_era5(client(), args.out.parent / "probe")

    cams = None
    if args.probe_cams:
        from . import bio

        def cams() -> list[str]:
            try:
                form = sources.describe_form(
                    sources.get_json(f"{sources.ADS}{bio.ADS_COLLECTION}/form.json")
                )
            except Exception as e:  # noqa: BLE001 - the probe is worth running without it
                form = [f"- ERROR reading the form: {type(e).__name__}: {e}"]
            return [
                "- the dataset's form (the keys a request may carry):",
                *form,
                *sources.probe_cams(
                    bio.client(), args.out.parent / "probe", wait_s=args.probe_cams_wait * 60
                ),
            ]

    inspect = None
    if args.inspect_cams is not None:
        from . import bio

        def inspect() -> list[str]:
            ids = [x.strip() for x in args.inspect_cams.split(",") if x.strip()]
            return sources.inspect_cams(bio.client(), ids)

    checks = sources.default_checks(
        sources.marine_describe(), sources.http_probe, era5, sources.marine_search(), cams,
        inspect,
    )  # fmt: skip
    report = sources.run_checks(sources.get_json, checks)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report)
    print(report)
    return 0


def _climatology(args: argparse.Namespace) -> int:
    from .climatology import build_climatology, chunks_done, fetch_chunks
    from .fetch import client
    from .publish import refresh_manifest

    c = None
    delay = 60.0
    while not chunks_done(args.work):
        c = c or client()
        pending = fetch_chunks(c, args.raw, args.work)
        if chunks_done(args.work) or args.partial:
            break
        print(
            f"waiting on {len(pending)} climatology request(s); next check in {delay:.0f} s",
            flush=True,
        )
        if not args.wait:
            return 0
        time.sleep(delay)
        delay = min(delay * 1.5, 300.0)
    print(f"climatology: wrote {build_climatology(args.work, args.out)} files", flush=True)
    refresh_manifest(args.out)
    print("manifest refreshed; run `rebuild` to add anomalies to the published dates")
    return 0


def _rebuild(args: argparse.Namespace) -> int:
    from .run import rebuild

    failed = rebuild(args.raw, args.work, args.out, log=lambda msg: print(msg, flush=True))
    return 1 if failed else 0


def _series(args: argparse.Namespace) -> int:
    from .points import build_series

    print(f"series: rebuilt {build_series(args.out)} files")
    return 0


def _backfill(args: argparse.Namespace) -> int:
    from .fetch import client
    from .run import backfill, latest_available

    c = client()
    latest = latest_available(c)
    print(f"latest ERA5 daily date: {latest}; making sure the last {args.days} days are built")
    result = backfill(
        c, latest, args.days, args.raw, args.work, args.out, wait=args.wait,
        log=lambda msg: print(msg, flush=True),
    )  # fmt: skip
    print(
        f"built {len(result.built)}, failed {len(result.failed)}, "
        f"{len(result.pending)} CDS request(s) still pending"
    )
    return 1 if result.failed else 0


def _fetch_str(args: argparse.Namespace) -> int:
    from .fetch import client
    from .lw_backfill import backfill_lw_up

    updated, left = backfill_lw_up(
        client(), args.work, args.raw, wait=args.wait, log=lambda msg: print(msg, flush=True)
    )
    print(f"lw_up added to {updated} tidy file(s); {left} still without")
    return 0 if left == 0 else 1


def _human_static(args: argparse.Namespace) -> int:
    from . import human

    if args.fetch:
        human.fetch_inputs(args.inputs, edgar=not args.no_edgar)
    ds, summary = human.build_static(args.inputs, args.year, args.edgar)
    path = human.write_static(ds, summary, args.work)
    print(
        f"human-static {summary['year']}: P {summary['primary_tw']:.2f} TW, useful work "
        f"{summary['useful_work_tw']:.2f} TW ({summary['useful_fraction']:.0%}), waste heat "
        f"{summary['waste_heat_tw']:.2f} TW, unplaced {summary['unplaced_tw']:.3f} TW -> {path}"
    )
    if summary["edgar_year"] is None:
        print("::warning::no EDGAR gridmaps: sector shares and placement used fallbacks")
    if not summary["factor_years"]:
        print("::warning::no complete EDGAR months: the monthly frames are flat")
    if args.store:
        from .store import open_store

        human.upload_static(open_store(args.store), args.work)
    return 0


def _human(args: argparse.Namespace) -> int:
    from datetime import date

    from . import human

    if args.sync and not args.store:
        print("::error::--sync needs --store", file=sys.stderr)
        return 2
    start = date.fromisoformat(args.start) if args.start else human.HUMAN_START
    store = None
    if args.store:  # grids built elsewhere (the Technosphere grids workflow): fetch them first
        from .store import open_store

        store = open_store(args.store)
        human.download_static(store, args.work)
    if args.sync:
        human.download_published(store, args.out, start, log=lambda m: print(m, flush=True))
    counts = human.apply_to_out(
        args.out, args.work, start, force=args.force, log=lambda m: print(m, flush=True)
    )
    if args.sync:
        from .deploy import upload

        result = upload(store, args.out, log=lambda m: print(m, flush=True))
        print(f"{result.uploaded} uploaded, {result.skipped} unchanged, {result.deleted} deleted")
    if store:
        human.upload_static(store, args.work)
    return 1 if counts["skipped"] else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "fetch":
        return _fetch(args)
    if args.command == "tidy":
        return _tidy(args)
    if args.command == "build":
        return _build(args)
    if args.command == "backfill":
        return _backfill(args)
    if args.command == "fetch-str":
        return _fetch_str(args)
    if args.command == "rebuild":
        return _rebuild(args)
    if args.command == "series":
        return _series(args)
    if args.command == "daily":
        return _daily(args)
    if args.command == "upload":
        return _upload(args)
    if args.command == "compress-store":
        return _compress_store(args)
    if args.command == "check-sources":
        return _check_sources(args)
    if args.command == "ocean":
        return _ocean(args)
    if args.command == "bio":
        return _bio(args)
    if args.command == "bio-climatology":
        return _bio_climatology(args)
    if args.command == "climatology":
        return _climatology(args)
    if args.command == "human-static":
        return _human_static(args)
    if args.command == "human":
        return _human(args)
    print(f"{args.command}: not implemented yet", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
