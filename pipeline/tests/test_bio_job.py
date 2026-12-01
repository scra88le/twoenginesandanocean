"""The biosphere job: add `bio_*` to the dates that are already published (milestone 28).

It runs on a runner that is gone afterwards, so everything comes from the object store and goes
back to it, as for the human layers and the ocean overlay. These tests use a real `LocalStore`
bucket holding a published-style data root, and a fake ADS with a queue.
"""

import json
from datetime import date

import numpy as np
import pytest
from test_bio_fetch import FakeQueue

from pipeline import bio, deploy, derived
from pipeline import points as pts
from pipeline.encode import MASKED, NODATA, png_to_ints, quantise, scalar_png
from pipeline.layers import BIO, BIO_ALL, LAYERS
from pipeline.store import LocalStore

LAT = 89.75 - 0.5 * np.arange(360)
LON = -179.75 + 0.5 * np.arange(720)
LAT2, LON2 = np.meshgrid(LAT, LON, indexing="ij")
LAND = (np.sin(np.deg2rad(LON2) * 2) + np.cos(np.deg2rad(LAT2) * 3) > 0.9) & (np.abs(LAT2) < 70)
OCEAN = ~LAND
DATES = ["2026-11-01", "2026-11-02", "2026-11-03"]
CLIM = {"period": "1991-2020", "layers": ["olr"], "human": {"label": "2024 energy use"}}
RADIATIVE = {"2026-11-01": {"asr": 242.0, "t_r": 255.7}}
OCEAN_BLOCK = {"dates": {"2026-11-01": {"daily": {"psi_max_sv": 15.0}}}}


def scale_for(tw: float) -> float:
    """The `cams_file(scale=)` that gives day 1 a world GPP of `tw` TW over the land mask."""
    from _cams import field

    lat = np.arange(90, -90 - 1e-9, -0.5)
    lon = np.arange(0, 360, 0.5)
    rate = bio.regrid_half_degree(field(lat, lon, "gpp"), lat, lon)
    w = derived.carbon_power_from_mass_flux(rate, "co2")
    return tw / derived.world_power_tw(np.where(OCEAN, np.nan, w))


ZONAL = {"lat": [0.0], "global": {"asr_toa": 242.0, "olr": 240.0, "j_conv": 101.0}}


def make_published(
    root, dates=DATES, with_g_max=True, layout=1, with_inputs=True, with_zonal=True,
    human_tw=None,
) -> LocalStore:
    """A bucket as the daily build leaves it: no biosphere layers, point chunks in an older
    layout (`POINT_LAYOUTS[layout]`), a manifest with clim, radiative and ocean blocks."""
    out = root / "published"
    g = LAYERS["g_max"]
    codes, _ = quantise(np.where(OCEAN, np.nan, 5.0), OCEAN, *g.encode, step=g.resolution)
    n = len(pts.POINT_LAYOUTS[layout])
    for d in dates:
        if with_g_max:
            (out / "fields" / d).mkdir(parents=True, exist_ok=True)
            (out / "fields" / d / "g_max.png").write_bytes(scalar_png(codes))
        (out / "fields" / d).mkdir(parents=True, exist_ok=True)
        (out / "fields" / d / "olr.png").write_bytes(f"olr-{d}".encode())
        if with_zonal:  # the file the ERA5 build wrote
            (out / "zonal").mkdir(parents=True, exist_ok=True)
            (out / "zonal" / f"{d}.json").write_text(json.dumps(ZONAL))
        if human_tw is not None:  # the human layers' published map, uniform over the Earth
            spec = LAYERS["human_q"]
            watts = human_tw * 1e12 / (4 * np.pi * derived.EARTH_RADIUS**2)
            ints, _ = quantise(np.full(OCEAN.shape, watts), OCEAN & False, *spec.encode,
                               log=True, step=spec.resolution)  # fmt: skip
            (out / "fields" / d / "human_q.png").write_bytes(scalar_png(ints))
        if with_inputs:  # the day's sunlight and latent heat, as the ERA5 build publishes them
            for lid, value in (("asr_sfc", 200.0), ("lh", 100.0)):
                spec = LAYERS[lid]
                ints, _ = quantise(np.full(OCEAN.shape, value), OCEAN & False, *spec.encode,
                                   step=spec.resolution)  # fmt: skip
                (out / "fields" / d / f"{lid}.png").write_bytes(scalar_png(ints))
        folder = out / "points" / d
        folder.mkdir(parents=True, exist_ok=True)
        for ty in range(pts.NTY):
            for tx in range(pts.NTX):
                a = np.full((n, pts.TILE, pts.TILE), 7 + len(d), dtype="<u2")  # old fields marked
                (folder / pts.tile_name(tx, ty)).write_bytes(a.tobytes())
    (out / "clim").mkdir(parents=True, exist_ok=True)
    (out / "clim" / "clim.json").write_text(json.dumps(CLIM))
    (out / "series" / "olr").mkdir(parents=True, exist_ok=True)
    (out / "series" / "olr" / "0_0.bin").write_bytes(b"olr-series")
    from pipeline.publish import build_manifest

    built = ["g_max", "olr", *(["asr_sfc", "lh"] if with_inputs else [])]
    stamp = "2026-11-09T00:00:00Z"
    manifest = build_manifest(list(dates), stamp, built, CLIM, RADIATIVE, OCEAN_BLOCK)
    (out / "manifest.json").write_text(json.dumps(manifest))
    store = LocalStore(root / "bucket")
    deploy.upload(store, out)
    return store


def save_state(store: LocalStore, root, day: str, scale: float, basis_world_tw=None) -> None:
    """Put a saved day (`state/bio/v2/{day}.npz`) in the store: a land flux of `scale` times a
    base. The net exchange is CAMS's own, 0.1 of production: not production minus respiration
    (0.2), so a layer built from the wrong one shows."""
    base = np.where(LAND, 1.0, 0.0)
    per = scale / derived.world_power_tw(
        np.where(OCEAN, np.nan, derived.carbon_power_from_mass_flux(base, "co2"))
    )
    fields = {"gpp": base * per * 1.0, "reco": base * per * 0.8, "nee": base * per * 0.1}
    path = root / "tmp" / f"{day}.npz"
    bio.save_day(path, fields)
    store.put(f"{bio.DAYS_PREFIX}{day}.npz", path)


class Ads(FakeQueue):
    def __init__(self, tmp_path, *args, **kw):
        super().__init__(tmp_path, *args, **kw)
        tmp_path.mkdir(parents=True, exist_ok=True)  # where its downloads are written

    def check_authentication(self):
        return {"id": 1}


def run(store, tmp_path, ads=None, tag="run", **kw):
    work = tmp_path / tag / "work"
    out = tmp_path / tag / "out"
    kw.setdefault("log", lambda m: None)
    return bio.run_bio_daily(store, out, work, ads, **kw), out, work


# ---- adding the layers to published dates ------------------------------------------------


def test_published_dates_with_a_saved_day_get_the_three_layers_and_the_rest_is_untouched(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    save_state(store, tmp_path, "2026-11-02", 150.0)
    before = store.list("")
    result, out, _ = run(store, tmp_path)
    assert sorted(result.patched) == ["2026-11-01", "2026-11-02"]
    after = store.list("")
    for lid in BIO:
        for d in ("2026-11-01", "2026-11-02"):
            assert f"fields/{d}/{lid}.png" in after
        assert f"series/{lid}/0_0.bin" in after and f"series/{lid}/35_17.bin" in after
        assert f"fields/2026-11-03/{lid}.png" not in after  # no saved day yet
    for key, info in before.items():  # nothing that was published has changed or gone
        assert key in after
        patched_zonal = key in ("zonal/2026-11-01.json", "zonal/2026-11-02.json")
        if key != "manifest.json" and not key.startswith("points/") and not patched_zonal:
            assert after[key].size == info.size and after[key].md5 == info.md5, key
    for day in ("2026-11-01", "2026-11-02"):  # the strip's numbers go into the patched dates'
        assert after[f"zonal/{day}.json"].size > before[f"zonal/{day}.json"].size
    # a runner that started empty downloaded only what it needed
    assert not (out / "fields" / "2026-11-01" / "olr.png").exists()
    assert not (out / "points" / "2026-11-03").exists()


def test_the_manifest_keeps_everything_but_gains_the_built_layers(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    old = json.loads((tmp_path / "bucket" / "manifest.json").read_text())
    run(store, tmp_path)
    new = json.loads((tmp_path / "bucket" / "manifest.json").read_text())
    assert new["dates"] == old["dates"]
    assert set(new["built_layers"]) == set(old["built_layers"]) | set(BIO_ALL)
    # the blocks the job did not make must come through unchanged: a partial data root must
    # not blank Climate mode (clim), the strip's radiative values or the ocean overlay
    assert new["clim"] == old["clim"] and new["clim"] is not None
    assert new["radiative"] == old["radiative"] and new["radiative"]
    assert new["ocean"] == old["ocean"] and new["ocean"]
    assert "6" in new["groups"] and new["layers"]["bio_gpp"]["group"] == 6


def test_point_chunks_are_upgraded_and_keep_their_old_fields(tmp_path):
    store = make_published(tmp_path, layout=1)  # the 29-field layout of milestone 25
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path)
    tile = pts.read_tile((tmp_path / "bucket" / "points" / "2026-11-01" / "10_5.bin").read_bytes())
    assert len(tile) == len(pts.POINT_FIELDS) == 34
    assert (tile["olr"] == 7 + len("2026-11-01")).all()  # the old fields as they were
    assert (tile["human_heat"] == 7 + len("2026-11-01")).all()
    for lid in BIO_ALL:
        assert (tile[lid] >= NODATA).all()
    # a date not patched keeps its old chunks, 29 fields
    other = (tmp_path / "bucket" / "points" / "2026-11-02" / "10_5.bin").read_bytes()
    assert len(other) == 29 * 20 * 20 * 2


def test_the_layers_are_land_only_free_energy_and_nee_is_camss_own(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path)
    folder = tmp_path / "bucket" / "fields" / "2026-11-01"
    px = {lid: png_to_ints((folder / f"{lid}.png").read_bytes()) for lid in BIO}
    for codes in px.values():
        assert (codes[OCEAN] == MASKED).all() and (codes[LAND] > MASKED).all()
    from pipeline.encode import decode

    v = {k: decode(px[k], *LAYERS[k].encode, step=LAYERS[k].resolution) for k in BIO}
    # CAMS's own net exchange (0.1 of production here), not production minus respiration (0.2)
    np.testing.assert_allclose(v["bio_nee"][LAND], 0.1 * v["bio_gpp"][LAND], atol=0.011)
    assert not np.allclose(v["bio_nee"][LAND], (v["bio_gpp"] - v["bio_reco"])[LAND], atol=0.05)
    world = derived.world_power_tw(np.where(OCEAN, np.nan, v["bio_gpp"]))
    assert world == pytest.approx(100, rel=0.01)
    # a point chunk's field holds the same codes as the PNG
    tx, ty = _land_tile()
    chunk = tmp_path / "bucket" / "points" / "2026-11-01" / pts.tile_name(tx, ty)
    tile = pts.read_tile(chunk.read_bytes())
    sl = (slice(ty * 20, (ty + 1) * 20), slice(tx * 20, (tx + 1) * 20))
    np.testing.assert_array_equal(tile["bio_gpp"], px["bio_gpp"][sl])


def _land_tile():
    """(tx, ty) of a 10 degree tile that holds land in the synthetic mask."""
    for ty in range(pts.NTY):
        for tx in range(pts.NTX):
            if LAND[ty * 20 : (ty + 1) * 20, tx * 20 : (tx + 1) * 20].sum() > 100:
                return tx, ty
    raise AssertionError("no land tile")


def test_the_series_has_a_date_per_published_date_and_no_data_where_there_is_no_layer(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-02", 100.0)
    run(store, tmp_path)
    tx, ty = _land_tile()
    data = (tmp_path / "bucket" / "series" / "bio_gpp" / f"{tx}_{ty}.bin").read_bytes()
    dates, codes = pts.read_series(data)
    assert dates == DATES and codes.shape == (3, 20, 20)
    assert (codes[0] == NODATA).all() and (codes[2] == NODATA).all()
    assert (codes[1] >= NODATA).all() and codes[1].max() > MASKED


def test_a_second_run_finds_nothing_to_do_and_writes_nothing(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path, tag="one")
    before = store.list("")
    result, _, _ = run(store, tmp_path, tag="two")
    assert result.patched == []
    after = store.list("")
    assert {k: v.md5 for k, v in before.items()} == {k: v.md5 for k, v in after.items()}


def test_at_most_max_dates_are_patched_per_run_newest_first(tmp_path):
    store = make_published(tmp_path)
    for d, s in zip(DATES, (90.0, 100.0, 110.0), strict=True):
        save_state(store, tmp_path, d, s)
    result, _, _ = run(store, tmp_path, max_dates=2, tag="a")
    assert sorted(result.patched) == ["2026-11-02", "2026-11-03"]
    result, _, _ = run(store, tmp_path, max_dates=2, tag="b")
    assert result.patched == ["2026-11-01"]  # the rest on the next run


def test_a_day_whose_world_gpp_is_out_of_range_leaves_the_date_without_the_layers(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 20.0)  # far below 60 TW
    save_state(store, tmp_path, "2026-11-02", 100.0)
    result, _, _ = run(store, tmp_path)
    assert result.patched == ["2026-11-02"]
    assert "2026-11-01" in result.skipped and "world GPP" in result.skipped["2026-11-01"]
    keys = store.list("fields/2026-11-01/")
    assert not any("bio_" in k for k in keys)  # the date itself stays published
    assert "fields/2026-11-01/g_max.png" in keys


def test_a_date_without_a_land_sea_mask_or_point_chunks_is_skipped_not_fatal(tmp_path):
    store = make_published(tmp_path, with_g_max=False)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    result, _, _ = run(store, tmp_path)
    assert result.patched == [] and "2026-11-01" in result.skipped


def test_force_rebuilds_from_the_saved_days_with_another_mass_basis(tmp_path):
    store = make_published(tmp_path)
    # a field that is carbon mass: 160 TW read as carbon, 3.67 times too much read as CO2
    base = np.where(LAND, 1.0, 0.0)
    per = 160.0 / derived.world_power_tw(
        np.where(OCEAN, np.nan, derived.carbon_power_from_mass_flux(base, "carbon"))
    )
    path = tmp_path / "tmp" / "2026-11-01.npz"
    bio.save_day(path, {"gpp": base * per, "reco": base * per * 0.9, "nee": base * per * 0.05})
    store.put(f"{bio.DAYS_PREFIX}2026-11-01.npz", path)
    result, _, _ = run(store, tmp_path, tag="co2")
    assert result.patched == [] and "mass basis" in result.skipped["2026-11-01"]
    result, _, _ = run(store, tmp_path, tag="carbon", basis="carbon")
    assert result.patched == ["2026-11-01"]
    first = (tmp_path / "bucket" / "fields" / "2026-11-01" / "bio_gpp.png").read_bytes()
    result, _, _ = run(store, tmp_path, tag="force", basis="carbon", force=True)
    assert result.patched == ["2026-11-01"]  # rebuilt, not skipped
    assert (tmp_path / "bucket" / "fields" / "2026-11-01" / "bio_gpp.png").read_bytes() == first


def test_saved_days_older_than_the_window_are_deleted_from_the_store(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    save_state(store, tmp_path, "2026-09-15", 100.0)  # before the oldest published date
    run(store, tmp_path)
    keys = store.list(bio.DAYS_PREFIX)
    assert f"{bio.DAYS_PREFIX}2026-11-01.npz" in keys
    assert f"{bio.DAYS_PREFIX}2026-09-15.npz" not in keys


# ---- asking the ADS across runs ----------------------------------------------------------


def test_the_first_run_only_submits_and_remembers_the_requests(tmp_path):
    store = make_published(tmp_path)
    ads = Ads(tmp_path / "ads", polls_until_done=0)
    result, _, _ = run(store, tmp_path, ads)
    assert result.fetch.submitted and result.patched == []
    pending = json.loads((tmp_path / "bucket" / "state" / "bio" / "pending.json").read_text())
    assert sorted(d for job in pending.values() for d in job["days"]) == DATES
    assert not [k for k in store.list("fields/") if "bio_" in k]


def test_the_second_run_collects_saves_the_days_and_publishes_the_layers(tmp_path):
    store = make_published(tmp_path)
    ads = Ads(tmp_path / "ads", polls_until_done=0)
    ads.scale = scale_for(70.0)  # day 1 is 70 TW, day 2 140, day 3 210: all within 60-300
    run(store, tmp_path, ads, tag="one")
    result, _, _ = run(store, tmp_path, ads, tag="two")
    assert sorted(result.fetch.saved) == [date.fromisoformat(d) for d in DATES]
    assert sorted(result.patched) == DATES
    keys = store.list(bio.DAYS_PREFIX)
    for d in DATES:
        assert f"{bio.DAYS_PREFIX}{d}.npz" in keys
    assert json.loads((tmp_path / "bucket" / "state" / "bio" / "pending.json").read_text()) == {}


def test_saved_days_and_pending_requests_reach_the_store_before_any_layer_and_the_manifest_last(
    tmp_path,
):
    from _store_helpers import RecordingStore

    store = make_published(tmp_path)
    recording = RecordingStore(tmp_path / "bucket")
    save_state(store, tmp_path, "2026-11-01", 100.0)
    ads = Ads(tmp_path / "ads", polls_until_done=0)
    run(recording, tmp_path, ads)
    puts = recording.puts
    first_layer = next(i for i, k in enumerate(puts) if k.startswith("fields/"))
    assert puts.index("state/bio/pending.json") < first_layer
    assert puts.count("manifest.json") == 1
    published = [k for k in puts if not k.startswith("state/")]
    assert published[-1] == "manifest.json"  # the manifest is the last of the published data
    assert puts[-1] == "state/bio/patched.json"  # and only then is the date marked as done


def test_bad_credentials_change_nothing(tmp_path):
    store = make_published(tmp_path)
    before = {k: v.md5 for k, v in store.list("").items()}
    ads = Ads(tmp_path / "ads")
    ads.check_authentication = lambda: (_ for _ in ()).throw(PermissionError("401"))
    with pytest.raises(PermissionError):
        run(store, tmp_path, ads)
    assert {k: v.md5 for k, v in store.list("").items()} == before


def test_an_ads_that_rejects_requests_does_not_stop_the_dates_it_already_has(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    ads = Ads(tmp_path / "ads")
    ads.submit_error = ValueError("400: invalid")
    result, _, _ = run(store, tmp_path, ads)
    assert result.patched == ["2026-11-01"] and result.fetch.failed


def test_without_a_client_it_rebuilds_from_the_saved_days_alone(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    result, _, _ = run(store, tmp_path, None)
    assert result.patched == ["2026-11-01"] and result.fetch is None


def test_an_empty_store_is_not_an_error(tmp_path):
    result, _, _ = run(LocalStore(tmp_path / "empty"), tmp_path, Ads(tmp_path / "ads"))
    assert result.patched == []


def test_it_reports_the_sizes_the_storage_budget_needs(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    result, _, _ = run(store, tmp_path)
    m = result.measured
    assert m["png_files"] == 5 and 0 < m["png_largest_bytes"] < 400_000  # milestone 29: five
    assert m["series_files"] == 5 * 648 and m["points_patched"] == 648
    assert result.uploaded.uploaded > 3 * 648  # PNGs, chunks, series and the manifest


# ---- a rejection survives the runner ------------------------------------------------------


def test_what_a_rejection_taught_is_stored_and_used_by_the_next_run(tmp_path):
    store = make_published(tmp_path)
    ads = Ads(tmp_path / "ads1", polls_until_done=0, max_days=1)
    run(store, tmp_path, ads, tag="r1")  # submits the three days in one request
    first, _, _ = run(store, tmp_path, ads, tag="r2")  # sees it rejected: records, asks for less
    assert any("request too large" in why for why in first.fetch.failed.values())
    stored = json.loads((tmp_path / "bucket" / "state" / "bio" / "history.json").read_text())
    assert stored["chunk_days"] == 1 and stored["rejected"]
    # run 2 itself already asked for less: single days, after the first request of three
    spans = [r["date"][0].split("/") for r in ads.submitted]
    assert spans[0][0] != spans[0][1]
    assert len(spans) > 1 and all(first == last for first, last in spans[1:])


# ---- waiting for the ADS, a bounded time --------------------------------------------------


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_with_a_wait_the_requests_go_one_after_another_inside_one_run(tmp_path):
    store = make_published(tmp_path)  # three dates; saved days are chunked, one request at a time
    ads = Ads(tmp_path / "ads", polls_until_done=2, max_queued=1, outcome="successful")
    ads.scale = scale_for(100.0)
    clock = Clock()
    result, _, _ = run(
        store, tmp_path, ads, wait_s=600.0, poll_s=30.0, sleep=clock.sleep, now=clock.now,
        chunk_days=1,
    )  # fmt: skip
    assert len(ads.submitted) == 3  # one day each, one at a time
    assert sorted(result.patched) == DATES  # collected and patched in the same run
    assert result.fetch.failed == {} and clock.t > 0
    assert set(f"{bio.DAYS_PREFIX}{d}.npz" for d in DATES) <= set(store.list(bio.DAYS_PREFIX))


def test_the_wait_is_bounded_and_what_is_still_queued_is_left_for_the_next_run(tmp_path):
    store = make_published(tmp_path)
    ads = Ads(tmp_path / "ads", polls_until_done=10_000, max_queued=1)  # never finishes
    clock = Clock()
    result, _, _ = run(
        store, tmp_path, ads, wait_s=300.0, poll_s=30.0, sleep=clock.sleep, now=clock.now
    )
    assert 300.0 <= clock.t <= 330.0 and result.patched == []
    pending = json.loads((tmp_path / "bucket" / "state" / "bio" / "pending.json").read_text())
    assert len(pending) == 1  # its ID is kept for the next run
    assert len(ads.submitted) == 1


def test_no_wait_by_default(tmp_path):
    store = make_published(tmp_path)
    ads = Ads(tmp_path / "ads", polls_until_done=3, max_queued=1)
    clock = Clock()
    run(store, tmp_path, ads, sleep=clock.sleep, now=clock.now)
    assert clock.t == 0.0


# ---- bio_eff and bio_wue in the job (milestone 29) -----------------------------------------


def decoded(out, day, lid):
    from pipeline.encode import decode

    spec = LAYERS[lid]
    return decode(png_to_ints((out / "fields" / day / f"{lid}.png").read_bytes()),
                  *spec.encode, spec.log, spec.resolution)  # fmt: skip


def test_dates_get_the_two_ratios_from_their_published_sunlight_and_latent_heat(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    result, out, _ = run(store, tmp_path)
    assert result.patched == ["2026-11-01"]
    after = store.list("")
    for lid in ("bio_eff", "bio_wue"):
        assert f"fields/2026-11-01/{lid}.png" in after
        assert f"series/{lid}/0_0.bin" in after and f"series/{lid}/35_17.bin" in after
    gpp, eff, wue = (decoded(out, "2026-11-01", i) for i in ("bio_gpp", "bio_eff", "bio_wue"))
    np.testing.assert_allclose(eff[LAND], 100 * gpp[LAND] / 200.0, atol=0.01)
    np.testing.assert_allclose(wue[LAND], gpp[LAND] / 100.0, atol=0.0005)
    manifest = json.loads((tmp_path / "bucket" / "manifest.json").read_text())
    assert {"bio_eff", "bio_wue"} <= set(manifest["built_layers"])
    assert manifest["layers"]["bio_eff"]["units"] == "%"


def test_the_point_chunks_are_upgraded_to_the_34_field_layout(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path)
    path = tmp_path / "bucket" / "points" / "2026-11-01" / pts.tile_name(0, 0)
    data = path.read_bytes()  # a folder store keeps chunks as they are
    assert len(pts.POINT_FIELDS) == 34
    assert len(data) == 34 * pts.TILE * pts.TILE * 2


def test_a_date_without_published_sunlight_still_gets_the_three_cams_layers(tmp_path):
    store = make_published(tmp_path, with_inputs=False)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    logged = []
    result, _, _ = run(store, tmp_path, log=logged.append)
    assert result.patched == ["2026-11-01"]
    after = store.list("")
    assert "fields/2026-11-01/bio_gpp.png" in after
    assert "fields/2026-11-01/bio_eff.png" not in after
    assert not any("bio_eff" in k for k in after if k.startswith("series/"))
    manifest = json.loads((tmp_path / "bucket" / "manifest.json").read_text())
    assert "bio_eff" not in manifest["built_layers"]


def test_a_date_with_the_three_layers_but_not_the_ratios_is_patched_again(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path, tag="first")
    # the state of milestone 28: the three layers published, the ratios not
    for lid in ("bio_eff", "bio_wue"):
        (tmp_path / "bucket" / "fields" / "2026-11-01" / f"{lid}.png").unlink()
    result, _, _ = run(store, tmp_path, tag="second")
    assert result.patched == ["2026-11-01"]
    assert "fields/2026-11-01/bio_wue.png" in store.list("fields/")
    again, _, _ = run(store, tmp_path, tag="third")
    assert again.patched == []  # now complete: not patched a third time


def test_a_date_whose_inputs_are_missing_is_not_patched_again_and_again(tmp_path):
    store = make_published(tmp_path, with_inputs=False)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path, tag="first")
    again, _, _ = run(store, tmp_path, tag="second")
    assert again.patched == []  # the ratios cannot be built: nothing is left to do


# ---- the global strip's numbers: the job patches the date's zonal file ---------------------


def zonal_global(store_root, day):
    return json.loads((store_root / "bucket" / "zonal" / f"{day}.json").read_text())["global"]


def test_the_date_s_zonal_file_gains_biosphere_power_and_keeps_the_rest(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    result, _, _ = run(store, tmp_path)
    g = zonal_global(tmp_path, "2026-11-01")
    assert g["bio_gpp_tw"] == pytest.approx(result.stats["2026-11-01"]["world_gpp_tw"], abs=1e-3)
    assert g["bio_gpp_tw"] == pytest.approx(100.0, abs=0.01)
    assert g["bio_gpp"] == pytest.approx(derived.earth_mean_from_tw(100.0), abs=1e-3)  # W m-2
    assert (g["asr_toa"], g["olr"], g["j_conv"]) == (242.0, 240.0, 101.0)  # untouched
    assert "human_share_pct" not in g  # no human layers published: no share, not a made-up one
    assert "bio_period" not in g  # a day is a day: only Climate frames carry a period
    assert "bio_gpp" not in zonal_global(tmp_path, "2026-11-02")  # not patched, not touched


def test_human_power_is_given_as_a_share_when_the_date_has_the_human_layers(tmp_path):
    store = make_published(tmp_path, human_tw=18.7)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path)
    g = zonal_global(tmp_path, "2026-11-01")
    assert g["human_tw"] == pytest.approx(18.7, rel=0.02)  # read back from the log-packed map
    assert g["human_share_pct"] == pytest.approx(18.7, rel=0.03)  # of 100 TW
    assert g["human_share_pct"] == pytest.approx(100 * g["human_tw"] / g["bio_gpp_tw"], abs=0.02)


def test_a_date_without_a_zonal_file_is_still_patched_and_says_so(tmp_path):
    store = make_published(tmp_path, with_zonal=False)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    logged = []
    result, _, _ = run(store, tmp_path, log=logged.append)
    assert result.patched == ["2026-11-01"]
    assert any("zonal/2026-11-01.json" in m for m in logged)
    assert not any(k.startswith("zonal/") for k in store.list("zonal/"))


# ---- the net exchange is CAMS's own: old saved days, old layers, and the state folder -----------


def old_day(store, root, day):
    """A saved day as milestone 28 wrote it: `state/bio/{day}.npz`, production and respiration
    only, and no `nee`."""
    base = np.where(LAND, 1.0, 0.0)
    per = 100.0 / derived.world_power_tw(
        np.where(OCEAN, np.nan, derived.carbon_power_from_mass_flux(base, "co2"))
    )
    path = root / "tmp" / f"old-{day}.npz"
    bio.save_day(path, {"gpp": base * per, "reco": base * per * 0.8})
    store.put(f"state/bio/{day}.npz", path)


def test_saved_days_of_the_old_layout_are_deleted_and_asked_for_again(tmp_path):
    store = make_published(tmp_path)
    for d in DATES:
        old_day(store, tmp_path, d)
    ads = Ads(tmp_path / "ads", polls_until_done=0)
    logged: list[str] = []
    result, _, _ = run(store, tmp_path, ads, log=logged.append)
    assert result.patched == []  # a day without nee cannot make bio_nee, and is not guessed at
    assert result.fetch.submitted  # the days are requested again, for the three fluxes
    keys = store.list("state/bio/")
    assert not [k for k in keys if k.count("/") == 2 and k.endswith(".npz")]  # old ones gone
    assert any("old layout" in m for m in logged)


def test_the_climate_job_s_month_sums_in_the_state_folder_do_not_trip_the_daily_job(tmp_path):
    # `bioclim` keeps `state/bio/clim/cams_YYYY-MM.npz`: listing `state/bio/` for saved days
    # would try to read "clim/cams_2025-01" as a date
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    path = tmp_path / "tmp" / "cams_2025-01.npz"
    bio.save_day(path, {"gpp": np.zeros((360, 720))})
    store.put("state/bio/clim/cams_2025-01.npz", path)
    store.put("state/bio/clim/pending.json", path)
    result, _, _ = run(store, tmp_path)
    assert result.patched == ["2026-11-01"]
    keys = store.list("state/bio/clim/")
    assert "state/bio/clim/cams_2025-01.npz" in keys and "state/bio/clim/pending.json" in keys


def test_a_date_built_under_the_old_definition_is_patched_again_once_and_then_marked(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    run(store, tmp_path, tag="first")
    marker = json.loads((tmp_path / "bucket" / "state" / "bio" / "patched.json").read_text())
    assert marker == {"version": bio.PATCH_VERSION, "dates": ["2026-11-01"]}
    again, _, _ = run(store, tmp_path, tag="second")
    assert again.patched == []  # marked: not patched a second time
    # the state of 2026-12-01: the layers are published but nothing marks them as built with nee
    (tmp_path / "bucket" / "state" / "bio" / "patched.json").unlink()
    redo, _, _ = run(store, tmp_path, tag="third")
    assert redo.patched == ["2026-11-01"]
    # a marker written for another definition is not believed
    (tmp_path / "bucket" / "state" / "bio" / "patched.json").write_text(
        json.dumps({"version": 1, "dates": ["2026-11-01"]})
    )
    assert run(store, tmp_path, tag="fourth")[0].patched == ["2026-11-01"]


def test_a_corrupt_marker_is_ignored(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    (tmp_path / "bucket" / "state" / "bio").mkdir(parents=True, exist_ok=True)
    (tmp_path / "bucket" / "state" / "bio" / "patched.json").write_text("{not json")
    assert run(store, tmp_path)[0].patched == ["2026-11-01"]


def test_the_log_line_names_the_net_the_difference_and_the_cells_below_zero(tmp_path):
    store = make_published(tmp_path)
    save_state(store, tmp_path, "2026-11-01", 100.0)
    logged: list[str] = []
    run(store, tmp_path, log=logged.append)
    (line,) = [m for m in logged if m.startswith("bio 2026-11-01:")]
    assert "net (CAMS aco2nee)" in line and "GPP - respiration" in line
    assert "lowest and highest" in line and "below zero" in line and "clipped" in line


# ---- complete months belong to the climate job's downloads (2026-12-02) -----------------------


def test_the_daily_job_asks_only_for_the_month_that_is_still_going():
    assert bio.climate_owns_before(date(2026, 11, 24)) == date(2026, 11, 1)
    assert bio.climate_owns_before(date(2026, 11, 1)) == date(2026, 11, 1)
    # the last day of a month completes it: the next day is the first the daily job asks for
    assert bio.climate_owns_before(date(2026, 11, 30)) == date(2026, 12, 1)
    assert bio.climate_owns_before(date(2026, 12, 31)) == date(2027, 1, 1)
    assert bio.climate_owns_before(date(2024, 2, 29)) == date(2024, 3, 1)  # a leap year


def requested_days(ads):
    out = set()
    for request in ads.submitted:
        first, last = (date.fromisoformat(x) for x in request["date"][0].split("/"))
        out |= {date.fromordinal(o) for o in range(first.toordinal(), last.toordinal() + 1)}
    return out


def test_dates_in_a_complete_month_are_left_to_the_climate_job(tmp_path):
    store = make_published(tmp_path, dates=["2026-10-30", "2026-10-31", "2026-11-01", "2026-11-02"])
    ads = Ads(tmp_path / "ads", polls_until_done=0)
    logged: list[str] = []
    run(store, tmp_path, ads, log=logged.append)
    assert requested_days(ads) == {date(2026, 11, 1), date(2026, 11, 2)}  # not October's two
    assert any("2 dates before 2026-11-01" in m and "bio-climatology" in m for m in logged)


def test_when_the_newest_date_completes_a_month_the_daily_job_has_nothing_to_ask_for(tmp_path):
    store = make_published(tmp_path, dates=["2026-10-30", "2026-10-31"])
    ads = Ads(tmp_path / "ads", polls_until_done=0)
    run(store, tmp_path, ads)
    assert ads.submitted == []  # October is complete: the climate job's days


def test_days_the_climate_job_saved_are_patched_like_any_other(tmp_path):
    # the climate job writes `state/bio/v2/{date}.npz` (the same layout), and the daily job,
    # which does not ask for those dates, patches them from the store
    store = make_published(tmp_path, dates=["2026-10-30", "2026-10-31"])
    save_state(store, tmp_path, "2026-10-30", 100.0)
    ads = Ads(tmp_path / "ads", polls_until_done=0)
    result, _, _ = run(store, tmp_path, ads)
    assert result.patched == ["2026-10-30"] and ads.submitted == []
