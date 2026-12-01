"""The biosphere's Climate frames (milestone 29, part B): typical months of the CAMS record.

The ADS and the CDS are not reachable from the sandbox this was written in, so both are fakes:
the ADS one enforces the real limits (the dataset form's keys, one queued request at a time),
and the files are small synthetic ones shaped like the real downloads.
"""

import json
import shutil
from datetime import date

import numpy as np
import pytest
from _cams import cams_file
from test_bio_job import LAND, OCEAN
from test_climatology import write_part

from pipeline import bio, bioclim, climatology, derived
from pipeline import points as pts
from pipeline.encode import MASKED, decode, quantise, scalar_png
from pipeline.layers import BIO_ALL, LAYERS
from pipeline.store import LocalStore

STEP = 2.0  # the synthetic CAMS files are coarse: a 31-day month at 0.5 degrees would be 120 MB


# ---- which months --------------------------------------------------------------------------


def test_a_month_counts_once_every_one_of_its_days_is_in_the_record():
    months = bioclim.complete_months(date(2026, 11, 24))
    assert months[0] == (2024, 3) and months[-1] == (2026, 10)  # November is not complete
    assert len(months) == 32
    assert bioclim.complete_months(date(2026, 10, 31))[-1] == (2026, 10)  # the last day counts
    assert bioclim.complete_months(date(2026, 10, 30))[-1] == (2026, 9)
    assert bioclim.complete_months(date(2024, 3, 30)) == []


def test_every_calendar_month_has_at_least_two_complete_months_by_now():
    months = bioclim.complete_months(date(2026, 11, 24))
    counts = {m: sum(1 for x in months if x[1] == m) for m in range(1, 13)}
    assert min(counts.values()) >= bioclim.MIN_YEARS  # nothing is left out in this record
    assert counts[3] == counts[10] == 3 and counts[1] == counts[11] == 2


def test_the_cams_request_is_a_span_of_whole_months_with_the_forms_keys_only():
    from test_bio_fetch import FORM_KEYS

    r = bioclim.cams_request([(2025, 2)])
    assert r["date"] == ["2025-02-01/2025-02-28"] and set(r) <= FORM_KEYS
    assert r == bio.build_request([date(2025, 2, 1), date(2025, 2, 28)])
    assert bioclim.cams_request([(2024, 2)])["date"] == ["2024-02-01/2024-02-29"]
    six = bioclim.cams_request([(2025, m) for m in range(3, 9)])
    assert six["date"] == ["2025-03-01/2025-08-31"] and len(six["variable"]) == 3


def test_missing_months_are_planned_as_runs_of_consecutive_months_newest_first():
    months = [(2024, 3), (2024, 4), (2024, 11), (2024, 12), (2025, 1), (2025, 2), (2025, 3)]
    spans = bioclim.plan_spans(months, span=3)
    assert spans == [[(2025, 1), (2025, 2), (2025, 3)], [(2024, 11), (2024, 12)],
                     [(2024, 3), (2024, 4)]]  # fmt: skip
    record = bioclim.complete_months(date(2026, 11, 24))
    six = bioclim.plan_spans(record)  # the default: 6 months
    assert [len(x) for x in six] == [6, 6, 6, 6, 6, 2] and six[0][-1] == (2026, 10)
    assert bioclim.SPAN_MONTHS == 6 and len(six) == 6  # 32 requests became 6
    assert bioclim.plan_spans([]) == []


def test_a_span_has_a_key_that_reads_back():
    months = [(2024, 11), (2024, 12), (2025, 1)]
    assert bioclim.span_key(months) == "2024-11..2025-01"
    assert bioclim.parse_span("2024-11..2025-01") == months
    assert bioclim.span_key([(2025, 3)]) == "2025-03"
    assert bioclim.parse_span("2025-03") == [(2025, 3)]


# ---- CAMS: a span of months a request, one at a time ---------------------------------------


class MonthAds:
    """The ADS: one queued request at a time (the real limit), a request is `accepted` for
    `polls` polls and then done; a downloaded month is a synthetic file of its days."""

    def __init__(self, tmp, polls=1, scale=1.0, drop_days=0, outcome="successful", max_days=None):
        self.tmp, self.polls, self.scale, self.drop = tmp, polls, scale, drop_days
        self.outcome, self.max_days = outcome, max_days  # a request over `max_days` is rejected
        self.jobs: dict[str, dict] = {}
        self.submitted: list[dict] = []

    def check_authentication(self):
        return {"id": 1}

    def submit(self, collection, request):
        from test_bio_fetch import FORM_KEYS

        assert collection == "cams-global-greenhouse-gas-forecasts"
        unknown = set(request) - FORM_KEYS
        if unknown:
            raise ValueError(f"400: Invalid key name: {sorted(unknown)}")
        queued = [j for j in self.jobs.values() if not j["done"] and j["outcome"] == "successful"]
        rid = f"job-{len(self.jobs) + 1}"
        outcome, reason = self.outcome, "request too large"
        first, last = (date.fromisoformat(x) for x in request["date"][0].split("/"))
        if self.max_days is not None and (last - first).days + 1 > self.max_days:
            outcome, reason = "rejected", f"request too large: over {self.max_days} days"
        if queued:
            outcome = "rejected"
            reason = (
                "The job has been rejected Maximum number queued requests for this dataset "
                "has been reached. Please configure your scripts to request data sequentially"
            )
        self.jobs[rid] = {"request": request, "seen": 0, "done": False, "outcome": outcome,
                          "reason": reason}  # fmt: skip
        self.submitted.append(request)

        class R:
            request_id = rid

        return R()

    def get_remote(self, rid):
        job, ads = self.jobs[rid], self

        class Remote:
            @property
            def status(self):
                job["seen"] += 1
                if job["outcome"] == "successful":
                    return "successful" if job["seen"] > ads.polls else "accepted"
                return job["outcome"] if job["seen"] > ads.polls else "accepted"

            @property
            def results_ready(self):
                raise RuntimeError(job["reason"])

            json = property(lambda self: {"metadata": {}})

            def download(self, target):
                job["done"] = True
                first, last = (date.fromisoformat(x) for x in job["request"]["date"][0].split("/"))
                n = (last - first).days + 1 - ads.drop
                days = [date.fromordinal(first.toordinal() + k) for k in range(n)]
                path, _, _ = cams_file(ads.tmp / f"{rid}.nc", days, step=STEP, scale=ads.scale)
                shutil.copy(path, target)

        return Remote()


def jan_feb(ads, state, **kw):
    """Two passes: submit the span of January and February 2025, then collect it."""
    wanted = [(2025, 1), (2025, 2)]
    first = bioclim.advance_cams(ads, wanted, state, **kw)
    return first, bioclim.advance_cams(ads, wanted, state, **kw)


def test_a_span_is_one_request_and_every_month_in_it_is_saved_and_the_download_deleted(tmp_path):
    ads = MonthAds(tmp_path, polls=0)
    state = tmp_path / "state"
    first, second = jan_feb(ads, state)
    assert first.saved == [] and len(first.submitted) == 1 and len(ads.submitted) == 1
    assert ads.submitted[0]["date"] == ["2025-01-01/2025-02-28"]  # both months, one request
    assert sorted(second.saved) == ["2025-01", "2025-02"] and second.failed == {}
    for m in ("2025-01", "2025-02"):
        got = bioclim.load_month(state / f"cams_{m}.npz", ("gpp", "reco", "nee"))
        assert got["gpp"].shape == (360, 720) and got["gpp"].max() > 0 and got["reco"].min() >= 0
    assert not any((state / "raw").glob("*"))


def test_the_mean_of_each_month_in_a_span_is_the_mean_of_its_own_days(tmp_path):
    from _cams import field

    ads = MonthAds(tmp_path, polls=0)
    state = tmp_path / "state"
    jan_feb(ads, state)
    lat, lon = np.arange(90, -90 - 1e-9, -STEP), np.arange(0, 360, STEP)
    base = field(lat, lon, "gpp")
    # the file's day k (counted from 2025-01-01) is (1 + k) times the base rate
    for m, ks in (("2025-01", range(0, 31)), ("2025-02", range(31, 59))):
        got = bioclim.load_month(state / f"cams_{m}.npz", ("gpp",))["gpp"]
        want = bio.regrid_half_degree(base * np.mean([1 + k for k in ks]), lat, lon)
        np.testing.assert_allclose(got, want, rtol=2e-4, atol=1e-13)


def test_the_published_dates_days_come_out_of_the_same_download(tmp_path):
    from _cams import field

    ads = MonthAds(tmp_path, polls=0)
    state = tmp_path / "state"
    window = {date(2025, 1, 5), date(2025, 2, 10), date(2025, 2, 11)}
    have = {date(2025, 2, 11)}  # already in the store: not saved again
    first, second = jan_feb(ads, state, window_days=window, have_days=have)
    assert sorted(second.days) == ["2025-01-05", "2025-02-10"]
    assert sorted(p.name for p in (state / "days").glob("*.npz")) == [
        "2025-01-05.npz", "2025-02-10.npz"]  # fmt: skip
    lat, lon = np.arange(90, -90 - 1e-9, -STEP), np.arange(0, 360, STEP)
    day = bio.load_saved(state / "days" / "2025-02-10.npz")  # the file's day 40: 41 times the base
    want = bio.regrid_half_degree(field(lat, lon, "gpp") * 41, lat, lon)
    np.testing.assert_allclose(day["gpp"], want, rtol=2e-4, atol=1e-13)
    assert set(day) == {"gpp", "reco", "nee"}  # what the daily job reads, in its own layout


def test_only_one_request_is_queued_and_a_slow_one_blocks_the_next(tmp_path):
    ads = MonthAds(tmp_path, polls=5)
    state = tmp_path / "state"
    wanted = [(2025, 1), (2025, 2), (2025, 3)]
    for _ in range(3):
        result = bioclim.advance_cams(ads, wanted, state, span=1)
    assert len(ads.submitted) == 1 and result.failed == {}
    assert list(result.pending.values()) == ["2025-03"]  # the newest first


def test_a_month_short_of_days_is_not_saved_but_the_others_in_the_span_are(tmp_path):
    # the last day of the span missing: February has 27 of its 28 days, January is whole
    ads = MonthAds(tmp_path, polls=0, drop_days=1)
    state = tmp_path / "state"
    first, second = jan_feb(ads, state)
    assert second.saved == ["2025-01"]
    assert any("2025-02 not saved: 27 of 28 days" in why for why in second.failed.values())
    assert not (state / "cams_2025-02.npz").exists()
    # February alone is asked for again (the second pass already did), and when that comes back
    # short too it is given up, not asked for for ever
    assert len(ads.submitted) == 2 and ads.submitted[1]["date"] == ["2025-02-01/2025-02-28"]
    third = bioclim.advance_cams(ads, [(2025, 1), (2025, 2)], state)
    assert third.submitted == [] and len(ads.submitted) == 2
    assert any("2025-02 not saved" in why for why in third.failed.values())
    fourth = bioclim.advance_cams(ads, [(2025, 1), (2025, 2)], state)
    assert any("given up" in why for why in fourth.failed.values()) and not fourth.submitted


def test_a_rejection_halves_the_months_per_request_and_the_reason_is_logged(tmp_path):
    ads = MonthAds(tmp_path, polls=0, max_days=40)  # a span of 6 months is too large for it
    state = tmp_path / "state"
    wanted = [(2025, m) for m in range(1, 7)]
    logged: list[str] = []
    sizes = []
    for _ in range(12):
        bioclim.advance_cams(ads, wanted, state, log=logged.append)
        if ads.submitted:
            first, last = ads.submitted[-1]["date"][0].split("/")
            sizes.append((date.fromisoformat(last) - date.fromisoformat(first)).days + 1)
    # 6 months, rejected; then the newest 3 (Apr-Jun), rejected too
    assert sizes[0] == 181 and sizes[1] == 91
    assert max(sizes[2:]) <= 40  # then single months, which fit
    assert json.loads((state / "history.json").read_text())["span_months"] == 1
    assert any("request too large" in m for m in logged)
    assert len(list(state.glob("cams_*.npz"))) == 6  # and all six months arrived


def test_a_span_rejected_twice_is_left_alone_until_the_history_is_deleted(tmp_path):
    ads = MonthAds(tmp_path, polls=0, outcome="rejected")
    state = tmp_path / "state"
    for _ in range(6):
        result = bioclim.advance_cams(ads, [(2025, 1)], state)
    assert len(ads.submitted) == bio.REJECTION_LIMIT
    assert any("given up" in why for why in result.failed.values())
    (state / "history.json").unlink()
    bioclim.advance_cams(ads, [(2025, 1)], state)
    assert len(ads.submitted) == bio.REJECTION_LIMIT + 1


def test_a_queue_limit_rejection_is_asked_again_and_not_counted(tmp_path):
    ads = MonthAds(tmp_path, polls=0)
    state = tmp_path / "state"
    ads.jobs["other"] = {"request": {}, "seen": 0, "done": False, "outcome": "successful",
                         "reason": ""}  # fmt: skip
    bioclim.advance_cams(ads, [(2025, 1)], state)  # rejected: another request is queued
    ads.jobs["other"]["done"] = True
    result = bioclim.advance_cams(ads, [(2025, 1)], state)
    assert result.failed == {} and len(ads.submitted) == 2
    assert not (state / "history.json").exists() or not json.loads(
        (state / "history.json").read_text()
    ).get("rejected")


# ---- ERA5: the same months -----------------------------------------------------------------


class FakeCds:
    def __init__(self, tmp):
        self.tmp, self.requests, self.done = tmp, {}, set()

    def check_authentication(self):
        return {"id": 2}

    def submit(self, collection_id, request):
        rid = f"c{len(self.requests) + 1}"
        self.requests[rid] = (collection_id, request)

        class R:
            request_id = rid

        return R()

    def finish(self):
        self.done |= set(self.requests)

    def get_remote(self, rid):
        fake = self

        class Remote:
            status = "successful" if rid in fake.done else "accepted"

            def download(self, target):
                _, request = fake.requests[rid]
                year = int(request["year"][0])
                months = [f"{year}-{int(m):02d}-01" for m in request["month"]]
                write_part(
                    fake.tmp / "made.zip", climatology.RECENT, fake.tmp, months=months,
                    values={"ssr": 160.0 * 86400, "slhf": -80.0 * 86400},
                )  # fmt: skip
                (fake.tmp / "made.zip").replace(target)

        return Remote()


def test_the_era5_requests_are_one_per_year_for_the_months_wanted_only():
    months = [(2024, 11), (2024, 12), (2025, 1), (2025, 2), (2026, 1)]
    assert bioclim.era5_requests(months) == [(2024, [11, 12]), (2025, [1, 2]), (2026, [1])]
    spec = climatology.chunk_request(2024, 2024, climatology.RECENT, months=(11, 12))
    assert spec.request["month"] == ["11", "12"] and spec.request["year"] == ["2024"]
    assert spec.request["variable"] == ["surface_net_solar_radiation",
                                        "surface_latent_heat_flux"]  # fmt: skip
    assert climatology.chunk_request(2024, 2024).request["month"][0] == "01"  # as before


def test_recent_is_not_one_of_the_1991_2020_parts():
    assert climatology.RECENT not in climatology.PARTS  # the anomalies must not wait for it
    assert climatology.RECENT.keys == ("ssr", "slhf")


def test_an_era5_year_is_collected_into_one_file_per_month_in_watts(tmp_path):
    cds, state = FakeCds(tmp_path), tmp_path / "state"
    wanted = [(2024, 11), (2024, 12), (2025, 1)]
    first = bioclim.advance_era5(cds, wanted, state)
    assert len(first.submitted) == 2 and first.saved == []  # a request per year
    cds.finish()
    second = bioclim.advance_era5(cds, wanted, state)
    assert sorted(second.saved) == ["2024-11", "2024-12", "2025-01"]
    got = bioclim.load_month(state / "era5_2024-12.npz", bioclim.ERA5_NAMES)
    assert got["ssr"].mean() == pytest.approx(160.0, rel=1e-4)  # J m-2 per day -> W m-2
    assert got["le"].mean() == pytest.approx(80.0, rel=1e-4)  # flipped: upward positive
    assert bioclim.saved_months(state, "era5_") == set(wanted)


def test_era5_queues_at_most_two_and_never_waits(tmp_path):
    cds, state = FakeCds(tmp_path), tmp_path / "state"
    wanted = [(2024, 11), (2025, 1), (2026, 1)]  # three years
    result = bioclim.advance_era5(cds, wanted, state)
    assert len(result.submitted) == 2 and len(result.pending) == 2
    again = bioclim.advance_era5(cds, wanted, state)
    assert again.submitted == []  # still waiting, nothing new
    assert len(json.loads((state / "pending_era5.json").read_text())) == 2


# ---- typical months and the frames ---------------------------------------------------------


def tiny(v):
    return np.full((2, 3), float(v))


def test_a_typical_month_averages_the_complete_months_both_sources_have():
    cams = {
        (2024, 3): {"gpp": tiny(2), "reco": tiny(1), "nee": tiny(1)},
        (2025, 3): {"gpp": tiny(4), "reco": tiny(3), "nee": tiny(1)},
        (2025, 1): {"gpp": tiny(9), "reco": tiny(9), "nee": tiny(1)},
    }
    era5 = {
        (2024, 3): {"ssr": tiny(100), "le": tiny(50)},
        (2025, 3): {"ssr": tiny(200), "le": tiny(70)},
        (2025, 1): {"ssr": tiny(1), "le": tiny(1)},
    }
    typ = bioclim.typical_months(cams, era5)
    assert typ.years[3] == [2024, 2025] and typ.fields[3]["gpp"][0, 0] == 3.0
    assert typ.fields[3]["ssr"][0, 0] == 150.0 and typ.fields[3]["le"][0, 0] == 60.0
    assert 1 in typ.left_out and 1 not in typ.fields  # one year only: left out
    assert typ.left_out == [m for m in range(1, 13) if m != 3]


def test_a_month_one_source_lacks_is_not_used_by_the_other():
    cams = {
        (2024, 3): {"gpp": tiny(2), "reco": tiny(1), "nee": tiny(1)},
        (2025, 3): {"gpp": tiny(4), "reco": tiny(3), "nee": tiny(1)},
    }
    era5 = {(2024, 3): {"ssr": tiny(100), "le": tiny(50)}}  # 2025 missing
    assert 3 in bioclim.typical_months(cams, era5).left_out  # so numerator and denominator agree


def test_the_year_is_the_day_weighted_mean_and_needs_all_twelve_months():
    fields = {m: {"gpp": tiny(m)} for m in range(1, 13)}
    year = bioclim.annual_inputs(fields)
    w = climatology.MONTH_DAYS / climatology.MONTH_DAYS.sum()
    assert year["gpp"][0, 0] == pytest.approx(sum(w[m - 1] * m for m in range(1, 13)))
    assert year["gpp"][0, 0] != pytest.approx(6.5)  # not the plain mean of the months
    del fields[7]
    assert bioclim.annual_inputs(fields) is None  # no honest Year frame without July


def flux_for(tw):
    """The uniform land flux (kg m-2 s-1 as CO2) that makes world GPP `tw` TW over LAND."""
    per = derived.world_power_tw(
        np.where(LAND, derived.carbon_power_from_mass_flux(1.0, "co2"), np.nan)
    )
    return tw / per


def month_inputs(gpp_tw, ssr, le, reco_tw=None, nee_tw=None):
    """Mean inputs of one calendar month. The net exchange is CAMS's own, 5 % of production by
    default: not production minus respiration (which is 2 % here), so the tests can tell."""
    f = np.where(LAND, flux_for(gpp_tw), 0.0)
    r = np.where(LAND, flux_for(reco_tw if reco_tw is not None else gpp_tw * 0.98), 0.0)
    n = np.where(LAND, flux_for(nee_tw if nee_tw is not None else gpp_tw * 0.05), 0.0)
    return {"gpp": f, "reco": r, "nee": n, "ssr": np.full(LAND.shape, float(ssr)),
            "le": np.full(LAND.shape, float(le))}  # fmt: skip


def values(frame, lid):
    s = LAYERS[lid]
    return decode(frame.codes[lid], *s.encode, log=s.log, step=s.resolution)


def test_a_derived_frame_applies_the_formula_to_the_mean_inputs_not_to_each_month():
    a, b = month_inputs(60.0, 100.0, 50.0), month_inputs(150.0, 300.0, 60.0)
    pick = lambda x, names: {k: x[k] for k in names}  # noqa: E731
    typ = bioclim.typical_months(
        {(2024, 3): pick(a, ("gpp", "reco", "nee")), (2025, 3): pick(b, ("gpp", "reco", "nee"))},
        {(2024, 3): pick(a, ("ssr", "le")), (2025, 3): pick(b, ("ssr", "le"))},
    )
    frame = bioclim.frame_codes(typ.fields[3], OCEAN)
    gpp_mean = derived.carbon_power_from_mass_flux((a["gpp"] + b["gpp"]) / 2, "co2")
    want = 100 * gpp_mean / 200.0  # eff of the means: gpp 105 TW-ish over ssr (100+300)/2
    np.testing.assert_allclose(values(frame, "bio_eff")[LAND], want[LAND], atol=0.002)
    mean_of_effs = 100 * (
        derived.carbon_power_from_mass_flux(a["gpp"], "co2") / 100.0
        + derived.carbon_power_from_mass_flux(b["gpp"], "co2") / 300.0
    ) / 2
    assert abs(float((want - mean_of_effs)[LAND].mean())) > 0.01  # 5 steps: they differ
    assert set(frame.codes) == set(BIO_ALL)
    assert (frame.codes["bio_eff"][OCEAN] == MASKED).all()


def test_a_frame_outside_the_world_gpp_range_is_refused_like_a_day():
    with pytest.raises(bio.BioValidationError, match="world GPP"):
        bioclim.frame_codes(month_inputs(20.0, 200.0, 100.0), OCEAN)


def test_the_bio_block_names_the_years_and_what_was_left_out():
    typ = bioclim.Typical({3: {}, 4: {}}, {3: [2024, 2025, 2026], 4: [2024, 2025]}, [1, 2])
    block = bioclim.bio_block(typ, (2026, 10), "co2")
    assert block["label"] == "CAMS 2024–2026" and block["through"] == "2026-10"
    assert block["months"] == {"03": 3, "04": 2} and block["left_out"] == ["01", "02"]


# ---- publishing the frames -----------------------------------------------------------------

DATES = ["2026-11-01", "2026-11-02"]


def make_clim_root(root, human_tw=18.7):
    """A data root as the climatology job and the human layers leave it: clim.json, a land-sea
    mask and a zonal file per frame, climate point chunks in the 29-field layout (two tiles a
    frame, enough to see them upgraded), and a human_q map."""
    from pipeline.publish import build_manifest

    out = root / "published"
    g = LAYERS["g_max"]
    mask, _ = quantise(np.where(OCEAN, np.nan, 5.0), OCEAN, *g.encode, step=g.resolution)
    spec = LAYERS["human_q"]
    watts = human_tw * 1e12 / (4 * np.pi * derived.EARTH_RADIUS**2)
    human, _ = quantise(np.full(OCEAN.shape, watts), OCEAN & False, *spec.encode, log=True,
                        step=spec.resolution)  # fmt: skip
    n = len(pts.POINT_LAYOUTS[1])
    for frame in bioclim.FRAMES:
        folder = out / "clim" / frame
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "g_max.png").write_bytes(scalar_png(mask))
        (folder / "human_q.png").write_bytes(scalar_png(human))
        (out / "clim" / "zonal").mkdir(parents=True, exist_ok=True)
        (out / "clim" / "zonal" / f"{frame}.json").write_text(
            json.dumps({"lat": [0.0], "global": {"asr_toa": 242.0}})
        )
        points = out / "clim" / "points" / frame
        points.mkdir(parents=True, exist_ok=True)
        for tx, ty in ((0, 0), (18, 5)):
            a = np.full((n, pts.TILE, pts.TILE), 9, dtype="<u2")
            (points / pts.tile_name(tx, ty)).write_bytes(a.tobytes())
    (out / "clim" / "clim.json").write_text(json.dumps({
        "period": "1991-2020", "layers": ["olr"], "frames": list(bioclim.FRAMES),
        "human": {"label": "2024 energy use"},
    }))  # fmt: skip
    manifest = build_manifest(
        DATES, "2026-11-09T00:00:00Z", ["olr", "g_max"],
        json.loads((out / "clim" / "clim.json").read_text()), {}, None,
    )  # fmt: skip
    (out / "manifest.json").write_text(json.dumps(manifest))
    return out


def full_typical(gpp_tw=100.0, left_out=()):
    inputs = month_inputs(gpp_tw, 200.0, 100.0)
    fields = {m: inputs for m in range(1, 13) if m not in left_out}
    return bioclim.Typical(fields, {m: [2025, 2026] for m in fields}, list(left_out))


def test_every_frame_gets_five_layers_and_the_published_files_are_patched(tmp_path):
    out = make_clim_root(tmp_path)
    counts = bioclim.apply_to_out(out, full_typical(), (2026, 10), "co2", log=lambda _m: None)
    assert counts["frames"] == 13 and counts["left_out"] == []
    for frame in bioclim.FRAMES:
        for lid in BIO_ALL:
            assert (out / "clim" / frame / f"{lid}.png").is_file()
        tile = pts.read_tile((out / "clim" / "points" / frame / "0_0.bin").read_bytes())
        assert len(tile) == 34  # upgraded to the current layout
        assert (tile["bio_gpp"] >= 1).all()  # a code: masked ocean or a value, never no data
        assert (tile["human_work"] == 9).all()  # the old fields as they were
    for lid in BIO_ALL:
        assert (out / "clim" / "series" / lid / "35_17.bin").stat().st_size == 12 * 400 * 2
        assert (out / "clim" / "year" / "series" / lid / "0_0.bin").stat().st_size == 400 * 2


def test_the_index_the_manifest_and_the_strip_are_updated_and_the_manifest_comes_last(tmp_path):
    out = make_clim_root(tmp_path)
    bioclim.apply_to_out(out, full_typical(100.0), (2026, 10), "co2", log=lambda _m: None)
    index = json.loads((out / "clim" / "clim.json").read_text())
    assert set(BIO_ALL) <= set(index["layers"]) and index["layers"][0] == "olr"
    assert index["human"] == {"label": "2024 energy use"}  # untouched
    assert index["bio"]["label"] == "CAMS 2025–2026" and index["bio"]["through"] == "2026-10"
    manifest = json.loads((out / "manifest.json").read_text())
    for lid in BIO_ALL:
        meta = manifest["layers"][lid]
        assert meta["climate_label"] == "CAMS 2025–2026"
        assert meta["modes"] == ["climate", "today"] and meta["default_mode"] == "today"
        assert lid in manifest["built_layers"]
    assert manifest["layers"]["olr"]["climate_label"] is None  # a natural layer: none
    assert manifest["layers"]["human_q"]["climate_label"] == "2024 energy use"
    z = json.loads((out / "clim" / "zonal" / "07.json").read_text())["global"]
    assert z["bio_gpp_tw"] == pytest.approx(100.0, abs=0.01)
    assert z["human_share_pct"] == pytest.approx(18.7, rel=0.03)  # of 100 TW
    assert z["bio_period"] == "CAMS 2025–2026"  # the strip's other means are 1991-2020
    assert z["asr_toa"] == 242.0


def test_the_year_frame_reports_how_closely_production_and_respiration_balance(tmp_path):
    out = make_clim_root(tmp_path)
    log: list[str] = []
    counts = bioclim.apply_to_out(out, full_typical(100.0), (2026, 10), "co2", log=log.append)
    # CAMS's own net exchange is 5 % of production in the fixture (gpp - reco would be 2 %)
    assert counts["year_nee_over_gpp_pct"] == pytest.approx(5.0, abs=0.1)
    assert any("|<bio_nee>|" in m and "5.0 %" in m for m in log)


def test_a_month_left_out_has_no_frame_no_year_and_is_named(tmp_path):
    out = make_clim_root(tmp_path)
    counts = bioclim.apply_to_out(
        out, full_typical(left_out=(1,)), (2026, 10), "co2", log=lambda _m: None
    )
    assert counts["frames"] == 11  # no January, and so no Year frame
    assert not (out / "clim" / "01" / "bio_gpp.png").exists()
    assert not (out / "clim" / "year" / "bio_gpp.png").exists()
    index = json.loads((out / "clim" / "clim.json").read_text())
    assert index["bio"]["left_out"] == ["01"]
    # January's series codes are no data, not zero
    tile = np.frombuffer((out / "clim" / "series" / "bio_gpp" / "0_0.bin").read_bytes(), "<u2")
    assert (tile.reshape(12, 400)[0] == 0).all()  # no data, which is code 0
    assert (tile.reshape(12, 400)[6] >= 1).all()  # July: masked or a value
    assert not (out / "clim" / "year" / "series" / "bio_gpp" / "0_0.bin").exists()


def test_a_frame_that_fails_its_check_writes_nothing(tmp_path):
    out = make_clim_root(tmp_path)
    typ = full_typical(100.0)
    typ.fields[5] = month_inputs(20.0, 200.0, 100.0)  # May's world GPP is 20 TW
    before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    with pytest.raises(bio.BioValidationError, match="frame 05"):
        bioclim.apply_to_out(out, typ, (2026, 10), "co2", log=lambda _m: None)
    assert {p: p.read_bytes() for p in out.rglob("*") if p.is_file()} == before


def test_a_missing_climatology_is_an_error_not_a_blank_one(tmp_path):
    out = make_clim_root(tmp_path)
    (out / "clim" / "clim.json").unlink()
    with pytest.raises(FileNotFoundError, match="clim.json"):
        bioclim.apply_to_out(out, full_typical(), (2026, 10), "co2", log=lambda _m: None)


# ---- the job -------------------------------------------------------------------------------


def scale_step() -> float:
    """The `MonthAds(scale=)` that gives a month of the synthetic CAMS file 100 TW over LAND."""
    from _cams import field

    lat, lon = np.arange(90, -90 - 1e-9, -STEP), np.arange(0, 360, STEP)
    rate = bio.regrid_half_degree(field(lat, lon, "gpp"), lat, lon) * 14.5  # mean of 1+k, 28 days
    w = derived.carbon_power_from_mass_flux(rate, "co2")
    return 100.0 / derived.world_power_tw(np.where(OCEAN, np.nan, w))


@pytest.fixture
def small_record(monkeypatch):
    """A record of 13 months, 2025-01 to 2026-01, and every month 28 days long in the fake,
    so January is the one calendar month with two years: two frames, and the rest left out."""
    monkeypatch.setattr(bioclim, "FIRST_MONTH", (2025, 1))
    monkeypatch.setattr(bioclim, "month_days", lambda m: 28)
    monkeypatch.setattr(bioclim, "complete_months", lambda newest, first=(2025, 1): [
        (2025, m) for m in range(1, 13)] + [(2026, 1)])  # fmt: skip
    monkeypatch.setattr(bioclim, "cams_request", lambda ms: bio.build_request(
        [date(*ms[0], 1), date(*ms[-1], 28)]))  # fmt: skip


def published_store(tmp_path):
    out = make_clim_root(tmp_path)
    store = LocalStore(tmp_path / "bucket")
    from pipeline import deploy

    deploy.upload(store, out)
    return store


def run_job(store, tmp_path, ads, cds, tag="r", **kw):
    kw.setdefault("log", lambda _m: None)
    kw.setdefault("span", 1)  # the fixture's months are 28 days long: only a month at a time fits
    return bioclim.run_bio_climatology(
        store, tmp_path / tag / "out", tmp_path / tag / "work", ads, cds, **kw
    )


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_the_job_waits_for_cams_a_month_at_a_time_and_for_era5_it_does_not(tmp_path, small_record):
    store = published_store(tmp_path)
    ads = MonthAds(tmp_path / "ads", polls=1, scale=scale_step())
    ads.tmp.mkdir()
    cds = FakeCds(tmp_path / "cds")
    cds.tmp.mkdir()
    clock = Clock()
    run = run_job(store, tmp_path, ads, cds, wait_s=3600.0, poll_s=30.0,
                  sleep=clock.sleep, now=clock.now)  # fmt: skip
    assert len(run.cams.saved) == 13 and run.cams.failed == {}  # one request at a time, all in
    assert len(ads.submitted) == 13
    assert run.built is None and any(w.startswith("ERA5") for w in run.waiting_for)
    assert not any(w.startswith("CAMS") for w in run.waiting_for)
    stored = store.list("state/bio/clim/")
    assert sum(1 for k in stored if k.endswith(".npz")) == 13  # kept for the next run
    assert "state/bio/clim/pending_era5.json" in stored
    assert "clim/01/bio_gpp.png" not in store.list("clim/")  # nothing published yet


def test_once_era5_arrives_the_frames_are_built_and_published_manifest_last(tmp_path, small_record):
    store = published_store(tmp_path)
    ads = MonthAds(tmp_path / "ads", polls=0, scale=scale_step())
    ads.tmp.mkdir()
    cds = FakeCds(tmp_path / "cds")
    cds.tmp.mkdir()
    run_job(store, tmp_path, ads, cds, tag="a", wait_s=3600.0, sleep=lambda _s: None)
    cds.finish()
    run = run_job(store, tmp_path, ads, cds, tag="b")
    assert run.waiting_for == [] and run.built is not None
    assert run.built["frames"] == 1  # only January has two years
    assert sorted(run.built["left_out"]) == list(range(2, 13))
    after = store.list("")
    assert "clim/01/bio_gpp.png" in after and "clim/01/bio_wue.png" in after
    assert "clim/02/bio_gpp.png" not in after and "clim/year/bio_gpp.png" not in after
    index = json.loads((tmp_path / "bucket" / "clim" / "clim.json").read_text())
    assert index["bio"]["months"] == {"01": 2} and index["bio"]["through"] == "2026-01"
    manifest = json.loads((tmp_path / "bucket" / "manifest.json").read_text())
    assert manifest["layers"]["bio_gpp"]["climate_label"] == "CAMS 2025–2026"
    # nothing published before is gone
    assert "clim/zonal/07.json" in after and "clim/07/g_max.png" in after
    again = run_job(store, tmp_path, ads, cds, tag="c")
    assert again.built is None  # already through the newest complete month: nothing to rebuild


def test_the_job_checks_both_keys_before_changing_anything(tmp_path, small_record):
    store = published_store(tmp_path)
    before = store.list("")

    class Bad(MonthAds):
        def check_authentication(self):
            raise RuntimeError("401")

    with pytest.raises(RuntimeError, match="401"):
        run_job(store, tmp_path, Bad(tmp_path / "ads"), None)
    assert store.list("") == before


def test_a_store_without_the_climatology_is_left_alone(tmp_path, small_record):
    store = published_store(tmp_path)
    (tmp_path / "bucket" / "clim" / "clim.json").unlink()
    ads = MonthAds(tmp_path / "ads", polls=0, scale=scale_step())
    ads.tmp.mkdir()
    cds = FakeCds(tmp_path / "cds")
    cds.tmp.mkdir()
    run_job(store, tmp_path, ads, cds, tag="a", wait_s=3600.0, sleep=lambda _s: None)
    cds.finish()
    run = run_job(store, tmp_path, ads, cds, tag="b")
    assert run.built is None  # warned, nothing built
    assert "clim/01/bio_gpp.png" not in store.list("clim/")


def test_the_job_saves_the_published_dates_days_for_the_daily_layers(tmp_path, small_record):
    store = published_store(tmp_path)
    # publish two January 2026 dates instead: they are in a month the record asks for
    manifest_path = tmp_path / "bucket" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["dates"] = ["2026-01-05", "2026-01-06"]
    manifest_path.write_text(json.dumps(manifest))
    ads = MonthAds(tmp_path / "ads", polls=0, scale=scale_step())
    ads.tmp.mkdir()
    run = run_job(store, tmp_path, ads, None, wait_s=3600.0, sleep=lambda _s: None)
    assert sorted(run.cams.days) == ["2026-01-05", "2026-01-06"]
    kept = store.list(bio.DAYS_PREFIX)
    assert f"{bio.DAYS_PREFIX}2026-01-05.npz" in kept and f"{bio.DAYS_PREFIX}2026-01-06.npz" in kept
    # nothing else is in the daily job's folder, and it reads back as a saved day
    assert len(kept) == 2
    got = bio.load_saved(tmp_path / "bucket" / bio.DAYS_PREFIX / "2026-01-06.npz")
    assert set(got) == {"gpp", "reco", "nee"} and got["gpp"].max() > got["nee"].max() >= 0
    # a second run, with those days in the store, does not save them again
    again = run_job(store, tmp_path, ads, None, tag="again", wait_s=3600.0, sleep=lambda _s: None)
    assert again.cams.days == []
