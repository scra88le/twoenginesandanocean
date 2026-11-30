import json
from datetime import date, timedelta

import numpy as np
import pytest
from _helpers import synthetic_tidy

from pipeline import derived, publish
from pipeline.encode import decode, png_to_ints
from pipeline.layers import LAYERS, NATURAL, VECTOR

D = "2026-10-01"


@pytest.fixture(scope="module")
def layers():
    return derived.compute_layers(synthetic_tidy(lw_up=50.0))


@pytest.fixture(scope="module")
def encoded(layers):
    return publish.encode_date(layers)


def test_every_natural_layer_gets_a_png_and_vectors_get_uv(encoded):
    files, _, _ = encoded
    expected = {f"{i}.png" for i in NATURAL} | {f"{i}_uv.png" for i in VECTOR}
    assert set(files) == expected


def test_encoded_values_decode_back(encoded, layers):
    files, _, _ = encoded
    spec = LAYERS["carnot"]
    got = decode(png_to_ints(files["carnot.png"]), *spec.encode, step=spec.resolution)
    assert got[0, 0] == pytest.approx(15.0, abs=1e-3)
    spec = LAYERS["g_max"]
    got = decode(png_to_ints(files["g_max.png"]), *spec.encode, step=spec.resolution)
    assert np.isnan(got[-1]).all()  # ocean is masked


def test_uv_png_decodes_to_components(encoded):
    files, _, _ = encoded
    u, v = png_to_ints(files["wind100_uv.png"])
    lo, hi = LAYERS["wind100"].uv_encode
    step = LAYERS["wind100"].uv_resolution
    assert decode(u, lo, hi, step=step)[0, 0] == pytest.approx(6.0, abs=step / 2)
    assert decode(v, lo, hi, step=step)[0, 0] == pytest.approx(8.0, abs=step / 2)


def test_stats_count_masked_nodata_and_clipped(encoded):
    _, stats, _ = encoded
    assert stats["g_max"]["masked_pct"] == pytest.approx(50.0)
    assert stats["carnot"]["nodata_pct"] == 0.0
    assert stats["carnot"]["clipped"] == 0


def test_publish_writes_fields_and_manifest(tmp_path, encoded):
    files, _, _ = encoded
    publish.publish_date(tmp_path, D, files, built_at="2026-10-18T00:00:00Z")
    assert (tmp_path / "fields" / D / "carnot.png").is_file()
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["dates"] == [D]
    assert m["built_at"] == "2026-10-18T00:00:00Z"
    assert m["codes"] == {"nodata": 0, "masked": 1, "first_valid": 2}
    lay = m["layers"]["precip"]
    assert lay["log"] is True and lay["units"] == "mm day-1"
    assert lay["encode"]["offset"] == pytest.approx(-3.0)
    assert lay["encode"]["scale"] == pytest.approx(0.002)
    assert m["layers"]["wind10"]["uv_encode"]["offset"] == pytest.approx(-60.0)
    assert m["layers"]["div_e"]["display"] == "auto"
    assert list(m["layers"]) == list(LAYERS)
    assert "Copernicus" in m["credits"]


def test_republishing_a_date_replaces_it_cleanly(tmp_path, encoded):
    files, _, _ = encoded
    publish.publish_date(tmp_path, D, {"old.png": b"x", **files})
    publish.publish_date(tmp_path, D, files)
    assert not (tmp_path / "fields" / D / "old.png").exists()
    assert json.loads((tmp_path / "manifest.json").read_text())["dates"] == [D]
    assert [p.name for p in (tmp_path / "fields").iterdir()] == [D]  # no temp dirs left


def test_failed_write_leaves_the_published_site_untouched(tmp_path, encoded, monkeypatch):
    files, _, _ = encoded
    publish.publish_date(tmp_path, D, files)
    before = (tmp_path / "fields" / D / "carnot.png").read_bytes()
    manifest_before = (tmp_path / "manifest.json").read_text()

    real_write = publish._write_file
    calls = {"n": 0}

    def flaky(path, data):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        real_write(path, data)

    monkeypatch.setattr(publish, "_write_file", flaky)
    with pytest.raises(OSError):
        publish.publish_date(tmp_path, D, {k: b"broken" for k in files})
    assert (tmp_path / "fields" / D / "carnot.png").read_bytes() == before
    assert (tmp_path / "manifest.json").read_text() == manifest_before
    assert [p.name for p in (tmp_path / "fields").iterdir()] == [D]


def test_failed_manifest_write_keeps_the_old_manifest(tmp_path, encoded, monkeypatch):
    files, _, _ = encoded
    publish.publish_date(tmp_path, D, files)
    manifest_before = (tmp_path / "manifest.json").read_text()

    def boom(*a, **k):
        raise OSError("no space for manifest")

    monkeypatch.setattr(publish, "_write_manifest", boom)
    with pytest.raises(OSError):
        publish.publish_date(tmp_path, "2026-10-02", files)
    assert (tmp_path / "manifest.json").read_text() == manifest_before


def test_only_the_newest_90_dates_are_kept(tmp_path):
    start = date(2026, 1, 1)
    days = [(start + timedelta(days=i)).isoformat() for i in range(92)]
    for day in days:
        publish.publish_date(tmp_path, day, {"x.png": b"x"}, keep_days=90)
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["dates"] == days[2:]
    assert sorted(p.name for p in (tmp_path / "fields").iterdir()) == days[2:]


def test_dates_are_sorted_and_unique(tmp_path):
    for day in ("2026-10-03", "2026-10-01", "2026-10-02", "2026-10-01"):
        publish.publish_date(tmp_path, day, {"x.png": b"x"})
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["dates"] == ["2026-10-01", "2026-10-02", "2026-10-03"]


def test_rejects_bad_date_strings(tmp_path):
    with pytest.raises(ValueError):
        publish.publish_date(tmp_path, "../etc", {"x.png": b"x"})


def test_manifest_carries_info_hatching_and_built_layers(tmp_path, encoded):
    files, _, _ = encoded
    publish.publish_date(tmp_path, D, files)
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["layers"]["carnot"]["hatch_zero"] is True
    assert m["layers"]["olr"]["hatch_zero"] is False
    assert m["layers"]["p_lift"]["info"]["formula"]
    assert m["layers"]["g_max"]["info"]["mask"]
    assert m["built_layers"] == sorted(NATURAL)


def test_built_layers_accumulate_across_publishes(tmp_path):
    publish.publish_date(
        tmp_path, "2026-10-01", {"olr.png": b"x", "wind10.png": b"x", "wind10_uv.png": b"x"}
    )
    publish.publish_date(tmp_path, "2026-10-02", {"precip.png": b"x"})
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["built_layers"] == ["olr", "precip", "wind10"]


def test_the_manifest_carries_each_dates_radiative_temperature(tmp_path):
    rad = {"asr": 240.0, "t_r": derived.radiative_temperature(240.0)}
    publish.publish_date(tmp_path, "2026-10-01", {"olr.png": b"x"}, radiative=rad)
    publish.publish_date(
        tmp_path, "2026-10-02", {"olr.png": b"x"}, radiative={"asr": 239.0, "t_r": 254.8}
    )
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["radiative"]["2026-10-01"] == pytest.approx(rad)
    assert m["radiative"]["2026-10-02"]["asr"] == 239.0
    publish.refresh_manifest(tmp_path)  # keeps them
    assert set(json.loads((tmp_path / "manifest.json").read_text())["radiative"]) == {
        "2026-10-01",
        "2026-10-02",
    }


def test_radiative_values_leave_with_their_dates(tmp_path):
    start = date(2026, 7, 1)
    for k in range(3):
        day = (start + timedelta(days=k)).isoformat()
        publish.publish_date(
            tmp_path, day, {"x.png": b"x"}, keep_days=2, radiative={"asr": 240.0, "t_r": 255.0}
        )
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert sorted(m["radiative"]) == m["dates"] == ["2026-07-02", "2026-07-03"]


def test_radiative_summary_is_the_global_mean_and_its_temperature():
    t = synthetic_tidy(tsr=240.0)
    asr, t_r = derived.radiative_summary(t["tsr"].values)
    assert asr == pytest.approx(240.0) and t_r == pytest.approx(255.1, abs=0.05)


def test_manifest_publishes_modes_and_default_mode():
    m = publish.build_manifest(["2026-01-01"], "2026-01-02T00:00:00Z")
    assert m["layers"]["net_toa"]["modes"] == ["climate", "today", "anom"]
    assert m["layers"]["net_toa"]["default_mode"] == "climate"
    assert m["layers"]["j_ratio"]["modes"] == ["climate"]
    assert m["layers"]["wind10"]["modes"] == ["today"]
    assert m["layers"]["human_q"]["modes"] == ["climate", "today"]
    assert m["layers"]["human_q"]["default_mode"] == "today"
    assert m["layers"]["human_q"]["kind"] == "flow" and m["layers"]["net_toa"]["kind"] is None


def test_human_layers_get_a_climate_label_once_their_frames_are_published():
    m = publish.build_manifest(["2026-01-01"], "2026-01-02T00:00:00Z", clim={"layers": []})
    assert m["layers"]["human_q"]["climate_label"] is None
    clim = {"layers": [], "human": {"year": 2024, "label": "2024 energy use"}}
    m = publish.build_manifest(["2026-01-01"], "2026-01-02T00:00:00Z", clim=clim)
    assert m["layers"]["human_work"]["climate_label"] == "2024 energy use"
    assert m["layers"]["net_toa"]["climate_label"] is None


def test_the_default_window_is_365_dates(tmp_path):
    assert publish.KEEP_DAYS == 365
    start = date(2026, 1, 1)
    days = [(start + timedelta(days=i)).isoformat() for i in range(367)]
    for day in days:
        publish.publish_date(tmp_path, day, {"x.png": b"x"})
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["dates"] == days[2:]


def test_engine_three_is_published_now_that_it_has_layers_and_sits_before_humans():
    from pipeline.layers import GROUP_BLURBS, GROUPS, MENU

    assert GROUPS[6] == "Engine three: life" and GROUP_BLURBS[6]
    manifest = publish.build_manifest(["2026-10-01"], "2026-10-02T00:00:00Z", ["olr"])
    used = {str(s.group) for s in LAYERS.values()}
    assert set(manifest["groups"]) == used  # an empty group would show a header over nothing
    assert "6" in manifest["groups"]  # milestone 28 gave it its first layers
    # its place in the menu: after Water's layers, before the Humans group's
    assert MENU.index("p_lift") < MENU.index("bio_gpp") < MENU.index("human_q")


def test_every_group_the_manifest_publishes_has_its_name_and_blurb():
    manifest = publish.build_manifest(["2026-10-01"], "2026-10-02T00:00:00Z", ["olr"])
    for g, entry in manifest["groups"].items():
        assert entry["name"] and entry["blurb"], g
