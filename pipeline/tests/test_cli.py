import pytest

from pipeline.cli import build_parser


def test_build_requires_date_and_out():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["build"])


def test_backfill_defaults_to_90_days():
    args = build_parser().parse_args(["backfill", "--out", "./out"])
    assert args.days == 90


def test_fetch_and_tidy_parse_dates_and_dirs():
    p = build_parser()
    a = p.parse_args(["fetch", "--date", "2026-10-01"])
    assert str(a.date) == "2026-10-01" and str(a.raw) == "raw" and a.wait is False
    b = p.parse_args(["tidy", "--date", "2026-10-01", "--work", "w"])
    assert str(b.work) == "w" and str(b.raw) == "raw"


def test_bad_date_is_rejected():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["fetch", "--date", "2026-13-01"])


def test_tidy_reports_missing_archives(tmp_path, capsys):
    from pipeline.cli import main

    code = main(["tidy", "--date", "2026-10-01", "--raw", str(tmp_path), "--work", str(tmp_path)])
    assert code == 1
    assert "missing raw archives" in capsys.readouterr().err


def test_build_publishes_from_a_tidy_file(tmp_path, capsys):
    import json

    from _helpers import synthetic_tidy

    from pipeline.cli import main

    work, out = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    synthetic_tidy(tsr=240.0).to_netcdf(work / "tidy_2026-10-01.nc")  # passes validation
    code = main(["build", "--date", "2026-10-01", "--work", str(work), "--out", str(out),
                 "--raw", str(tmp_path / "raw")])  # fmt: skip
    assert code == 0
    assert json.loads((out / "manifest.json").read_text())["dates"] == ["2026-10-01"]
    assert (out / "fields" / "2026-10-01" / "jet250_uv.png").is_file()


def test_build_without_raw_or_tidy_fails_cleanly(tmp_path, capsys):
    from pipeline.cli import main

    code = main(["build", "--date", "2026-10-01", "--work", str(tmp_path), "--out",
                 str(tmp_path / "out"), "--raw", str(tmp_path)])  # fmt: skip
    assert code == 1
    assert "missing raw archives" in capsys.readouterr().err
    assert not (tmp_path / "out" / "manifest.json").exists()


def _fake_daily(monkeypatch, failed):
    """Run the CLI's `daily` against a stub job, so only its wiring and exit code are tested."""
    from datetime import date

    import pipeline.daily as daily_mod
    import pipeline.fetch as fetch_mod
    import pipeline.store as store_mod

    seen = {}

    def run_daily(store, c, raw, work, out, days, log):
        seen.update(store=store, days=days, raw=raw, work=work, out=out)
        return daily_mod.DailyResult(date(2026, 10, 3), failed=failed)

    monkeypatch.setattr(daily_mod, "run_daily", run_daily)
    monkeypatch.setattr(fetch_mod, "client", lambda: object())
    monkeypatch.setattr(store_mod, "open_store", lambda url: f"store:{url}")
    return seen


def test_daily_needs_a_store(capsys, monkeypatch):
    from pipeline.cli import main

    monkeypatch.delenv("STORE_URL", raising=False)
    assert main(["daily"]) == 2
    assert "STORE_URL" in capsys.readouterr().err


def test_daily_succeeds_with_a_store_from_the_flag_or_the_environment(monkeypatch, capsys):
    from pipeline.cli import main

    seen = _fake_daily(monkeypatch, failed={})
    assert main(["daily", "--store", "s3://b/p", "--days", "4"]) == 0
    assert seen["store"] == "store:s3://b/p" and seen["days"] == 4 and str(seen["out"]) == "out"
    assert "built 0, failed 0" in capsys.readouterr().out
    monkeypatch.setenv("STORE_URL", "file:///tmp/x")
    assert build_parser().parse_args(["daily"]).store == "file:///tmp/x"


def test_daily_fails_the_run_when_a_date_failed_validation(monkeypatch, capsys):
    from datetime import date

    from pipeline.cli import main

    _fake_daily(monkeypatch, failed={date(2026, 10, 2): ["global mean tsr 300.00 outside 220-260"]})
    assert main(["daily", "--store", "file:///x"]) == 1
    assert (
        "::error::2026-10-02 not published" in capsys.readouterr().err
    )  # shows in the Actions log


def test_upload_publishes_a_data_root(tmp_path, capsys):
    from _store_helpers import make_out

    from pipeline.cli import main

    out = make_out(tmp_path / "out", ["2026-10-01"])
    assert main(["upload", "--store", f"file://{tmp_path / 'bucket'}", "--out", str(out)]) == 0
    assert (tmp_path / "bucket" / "manifest.json").is_file()
    assert "uploaded" in capsys.readouterr().out


def test_ocean_runs_locally_or_against_a_store_and_fails_the_run_on_a_failed_fetch(
    monkeypatch, capsys
):
    from datetime import date

    from pipeline import ocean
    from pipeline.cli import main

    seen = {}

    def fake_local(out, work, n, log):
        seen["local"] = (str(out), n)
        return ocean.OceanResult(built=["2026-10-01"])

    def fake_daily(store, out, work, n, log):
        seen["daily"] = (store, n)
        return ocean.OceanResult(failed={date(2026, 10, 1): "ConnectionError: down"})

    monkeypatch.setattr(ocean, "run_ocean", fake_local)
    monkeypatch.setattr(ocean, "run_ocean_daily", fake_daily)
    monkeypatch.setattr("pipeline.store.open_store", lambda url: f"store:{url}")
    assert main(["ocean"]) == 0
    assert seen["local"] == ("out", ocean.MAX_FETCH)
    assert main(["ocean", "--store", "s3://b", "--max-fetch", "3"]) == 1
    assert seen["daily"] == ("store:s3://b", 3)
    assert "::error::ocean 2026-10-01 not fetched" in capsys.readouterr().err


def test_bio_needs_a_store_uses_the_ads_unless_rebuilding_and_fails_on_a_skipped_date(
    monkeypatch, capsys
):
    from pipeline import bio
    from pipeline.cli import main

    seen = {}

    def fake_run(store, out, work, client, max_dates, basis, force, log, wait_s):
        seen.update(
            store=store, client=client, max_dates=max_dates, basis=basis, force=force,
            wait_s=wait_s,
        )  # fmt: skip
        return bio.BioRun(patched=["2026-10-01"], skipped=seen.get("skip", {}))

    monkeypatch.setattr(bio, "run_bio_daily", fake_run)
    monkeypatch.setattr(bio, "client", lambda: "ads-client")
    monkeypatch.setattr("pipeline.store.open_store", lambda url: f"store:{url}")
    assert main(["bio"]) == 2  # no store, no job
    assert "store" in capsys.readouterr().err.lower()
    assert main(["bio", "--store", "s3://b"]) == 0
    assert seen == {
        "store": "store:s3://b", "client": "ads-client", "max_dates": bio.MAX_DATES,
        "basis": None, "force": False, "wait_s": 25 * 60.0,  # the ADS: one request at a time
    }  # fmt: skip
    assert main(["bio", "--store", "s3://b", "--max-dates", "4", "--basis", "carbon",
                 "--force", "--rebuild"]) == 0  # fmt: skip
    assert seen["client"] is None and seen["max_dates"] == 4 and seen["basis"] == "carbon"
    assert seen["force"] is True
    main(["bio", "--store", "s3://b", "--wait-minutes", "0"])
    assert seen["wait_s"] == 0
    seen["skip"] = {"2026-10-02": "world GPP 20.0 TW is outside 60-300 TW"}
    assert main(["bio", "--store", "s3://b"]) == 1  # a date left without the layers: red run
    assert "::error::bio 2026-10-02" in capsys.readouterr().err


def test_compress_store_runs_against_a_store(tmp_path, capsys):
    from pipeline.cli import main

    bucket = tmp_path / "bucket"
    (bucket / "series" / "olr").mkdir(parents=True)
    (bucket / "series" / "olr" / "0_0.bin").write_bytes(b"x")
    assert main(["compress-store", "--store", f"file://{bucket}"]) == 0
    assert "0 uploaded" in capsys.readouterr().out  # a folder stores chunks as they are


def test_check_sources_writes_the_report_and_survives_dead_catalogues(
    tmp_path, capsys, monkeypatch
):
    from pipeline import sources
    from pipeline.cli import main

    def dead(url):
        raise OSError("HTTP 403")

    monkeypatch.setattr(sources, "get_json", dead)
    monkeypatch.setattr(sources, "http_probe", lambda url: (200, url))
    monkeypatch.setattr(sources, "marine_describe", lambda: None)
    monkeypatch.setattr(sources, "marine_search", lambda: None)
    out = tmp_path / "report.md"
    assert main(["check-sources", "--out", str(out)]) == 0
    report = out.read_text()
    assert report.startswith("# Source checks") and "HTTP 403" in report
    assert "not installed" in report and "HTTP 200" in report  # the other checks still ran
    assert report in capsys.readouterr().out


def test_bio_climatology_needs_a_store_checks_both_keys_and_is_red_only_on_a_failed_request(
    monkeypatch, capsys
):
    from pipeline import bio, bioclim
    from pipeline.cli import main

    seen = {}

    def fake_run(store, out, work, ads, cds, basis, force, wait_s, log, span):
        seen.update(store=store, ads=ads, cds=cds, basis=basis, force=force, wait_s=wait_s,
                    span=span)  # fmt: skip
        return bioclim.ClimRun(
            cams=bioclim.Advance(failed=seen.get("failed", {})),
            era5=bioclim.Advance(),
            waiting_for=seen.get("waiting", []),
        )

    monkeypatch.setattr(bioclim, "run_bio_climatology", fake_run)
    monkeypatch.setattr(bio, "client", lambda: "ads-client")
    monkeypatch.setattr("pipeline.fetch.client", lambda: "cds-client")
    monkeypatch.setattr("pipeline.store.open_store", lambda url: f"store:{url}")
    assert main(["bio-climatology"]) == 2 and "store" in capsys.readouterr().err.lower()
    assert main(["bio-climatology", "--store", "s3://b"]) == 0
    assert seen == {"store": "store:s3://b", "ads": "ads-client", "cds": "cds-client",
                    "basis": None, "force": False, "wait_s": 3600.0,
                    "span": bioclim.SPAN_MONTHS}  # fmt: skip
    assert "frames are up to date" in capsys.readouterr().out
    seen["waiting"] = ["ERA5 2025-01"]
    assert main(["bio-climatology", "--store", "s3://b", "--force", "--wait-minutes", "5"]) == 0
    assert seen["force"] is True and seen["wait_s"] == 300.0  # unfinished is not a failure
    main(["bio-climatology", "--store", "s3://b", "--span-months", "3"])
    assert seen["span"] == 3
    assert "run it again" in capsys.readouterr().out
    seen["failed"] = {"2025-02": "2025-02 rejected: request too large"}
    assert main(["bio-climatology", "--store", "s3://b"]) == 1
    assert "::error::bio-climatology 2025-02" in capsys.readouterr().err
