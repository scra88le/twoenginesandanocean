import json

import numpy as np
import pytest
from _helpers import synthetic_tidy

from pipeline import derived, publish
from pipeline.encode import FIRST_VALID, MASKED, NODATA, decode, scalar_png
from pipeline.layers import EXTRAS, LAYERS
from pipeline.points import (
    NTX,
    NTY,
    POINT_FIELDS,
    TILE,
    build_series,
    point_tiles,
    read_series,
    series_tiles,
)

j, i = np.mgrid[0:360, 0:720]
RAMP = ((j * 720 + i) % 60000 + FIRST_VALID).astype(np.uint16)  # a distinct code per cell


def tile_codes(data: bytes, nfields: int) -> np.ndarray:
    return np.frombuffer(data, dtype="<u2").reshape(nfields, TILE, TILE)


def test_there_are_648_tiles_of_20_by_20_cells():
    assert (NTX, NTY, TILE) == (36, 18, 20)
    assert len(point_tiles({})) == 648


# The point chunks published before milestone 25, field by field: never reorder these.
LEGACY = (
    "asr_toa", "asr_sfc", "net_toa", "olr", "t_emit", "carnot", "g_max", "j_conv", "j_ratio",
    "lh", "sh", "evap_frac", "wind10", "wind100", "jet250", "ke_col", "diss_bl", "tcwv",
    "precip", "p_lift", "div_e", "flux_e", "human_q", "human_ratio", "net_sfc",
    "t_skin", "j_opt",
)  # fmt: skip


def test_point_fields_extend_the_legacy_layout_with_the_late_layers():
    from pipeline.points import LEGACY_POINT_FIELDS

    assert LEGACY_POINT_FIELDS == LEGACY
    assert POINT_FIELDS == (*LEGACY, "human_work", "human_heat", "bio_gpp", "bio_reco", "bio_nee",
                           "bio_eff", "bio_wue")
    assert set(POINT_FIELDS) == {*LAYERS, "t_skin", "j_opt"}


def test_a_point_tile_holds_every_field_for_its_cells_little_endian():
    tiles = point_tiles({"olr": RAMP, "j_opt": RAMP[::-1]})
    data = tiles["3_2.bin"]  # columns 60..79, rows 40..59
    assert len(data) == len(POINT_FIELDS) * TILE * TILE * 2  # 20.8 kB
    t = tile_codes(data, len(POINT_FIELDS))
    k = POINT_FIELDS.index("olr")
    assert (t[k] == RAMP[40:60, 60:80]).all()
    assert (t[POINT_FIELDS.index("j_opt")] == RAMP[::-1][40:60, 60:80]).all()
    assert (t[POINT_FIELDS.index("carnot")] == NODATA).all()  # not given: no data
    # byte order: the first value of olr in this tile, as two little-endian bytes
    first = k * TILE * TILE * 2
    assert data[first] + 256 * data[first + 1] == RAMP[40, 60]


def test_point_tiles_reject_unknown_fields():
    with pytest.raises(ValueError):
        point_tiles({"nonsense": RAMP})


def test_series_tiles_carry_their_dates_and_round_trip():
    dates = ["2026-08-31", "2026-10-01"]  # with a gap
    stack = np.stack([RAMP, RAMP[::-1]])
    tiles = series_tiles(dates, stack)
    assert len(tiles) == 648
    data = tiles["35_17.bin"]  # the south-east corner tile
    assert data[:4] == b"EHS1"
    assert len(data) == 8 + 4 * 2 + 2 * TILE * TILE * 2
    got_dates, codes = read_series(data)
    assert got_dates == dates
    assert (codes[0] == RAMP[340:, 700:]).all()
    assert (codes[1] == RAMP[::-1][340:, 700:]).all()


def test_series_tiles_check_the_shape():
    with pytest.raises(ValueError):
        series_tiles(["2026-10-01"], np.stack([RAMP, RAMP]))


@pytest.fixture(scope="module")
def tidy():
    return synthetic_tidy()


def test_extras_are_t_skin_and_land_only_j_opt(tidy):
    extras = derived.compute_extras(tidy)
    assert set(extras) == set(EXTRAS)
    assert float(extras["t_skin"].values[0, 0]) == pytest.approx(300.0)
    assert float(extras["j_opt"].values[0, 0]) == pytest.approx(100.0)  # R_s / 2
    assert extras["j_opt"].masked.values[-1].all()  # ocean in the synthetic south
    assert not extras["t_skin"].masked.values.any()


def test_encode_date_returns_point_tiles_with_layers_and_extras(tidy):
    layers = derived.compute_layers(tidy)
    _, _, points = publish.encode_date(layers, derived.compute_extras(tidy))
    t = tile_codes(points["0_0.bin"], len(POINT_FIELDS))  # far north: land
    spec = EXTRAS["j_opt"]
    assert decode(t[POINT_FIELDS.index("j_opt")], *spec.encode, step=spec.resolution)[0, 0] == (
        pytest.approx(100.0, abs=spec.resolution / 2)
    )
    s = LAYERS["carnot"]
    assert decode(t[POINT_FIELDS.index("carnot")], *s.encode, step=s.resolution)[0, 0] == (
        pytest.approx(15.0, abs=s.resolution / 2)
    )
    south = tile_codes(points["0_17.bin"], len(POINT_FIELDS))
    assert (south[POINT_FIELDS.index("g_max")] == MASKED).all()
    assert (south[POINT_FIELDS.index("human_q")] == NODATA).all()  # not built


def test_publish_swaps_in_points_and_describes_them(tmp_path, tidy):
    layers = derived.compute_layers(tidy)
    files, _, points = publish.encode_date(layers, derived.compute_extras(tidy))
    publish.publish_date(tmp_path, "2026-10-01", files, points=points)
    assert len(list((tmp_path / "points" / "2026-10-01").iterdir())) == 648
    assert [p.name for p in (tmp_path / "points").iterdir()] == ["2026-10-01"]  # no temp dirs
    m = json.loads((tmp_path / "manifest.json").read_text())
    assert m["points"]["fields"] == list(POINT_FIELDS)
    assert m["points"]["tile"] == 20
    assert m["points"]["file"] == "points/{date}/{tx}_{ty}.bin"
    assert m["points"]["extras"]["j_opt"]["encode"]["scale"] == pytest.approx(0.25)
    assert m["series"]["file"] == "series/{layer}/{tx}_{ty}.bin"


def test_old_points_are_pruned_with_their_dates(tmp_path):
    tiny = {"0_0.bin": b"x"}
    for day in ("2026-10-01", "2026-10-02", "2026-10-03"):
        publish.publish_date(tmp_path, day, {"olr.png": b"x"}, keep_days=2, points=tiny)
    assert sorted(p.name for p in (tmp_path / "points").iterdir()) == ["2026-10-02", "2026-10-03"]


def test_build_series_reads_published_pngs_and_fills_missing_dates_with_no_data(tmp_path):
    for k, day in enumerate(("2026-09-30", "2026-10-01")):
        files = {"olr.png": scalar_png((RAMP + k).astype(np.uint16))}
        if k == 1:
            files["precip.png"] = scalar_png(RAMP)
        publish.publish_date(tmp_path, day, files)
    assert build_series(tmp_path) == 2 * 648
    dates, codes = read_series((tmp_path / "series" / "olr" / "1_0.bin").read_bytes())
    assert dates == ["2026-09-30", "2026-10-01"]
    assert (codes[0] == RAMP[0:20, 20:40]).all() and (codes[1] == RAMP[0:20, 20:40] + 1).all()
    _, precip = read_series((tmp_path / "series" / "precip" / "1_0.bin").read_bytes())
    assert (precip[0] == NODATA).all()  # no precip PNG on the first date
    assert not list((tmp_path / "series" / "olr").glob("*.tmp"))


def test_build_series_without_a_manifest_does_nothing(tmp_path):
    assert build_series(tmp_path) == 0


# ---- layouts: every chunk layout ever published stays readable --------------------------


def test_point_layouts_nest_generation_by_generation():
    from pipeline.points import point_layouts

    layouts = point_layouts(("a", "b"), (("c",), ("d", "e")))
    assert layouts == (("a", "b"), ("a", "b", "c"), ("a", "b", "c", "d", "e"))
    assert all(new[: len(old)] == old for old, new in zip(layouts, layouts[1:], strict=False))


def test_an_empty_generation_is_a_mistake():
    from pipeline.points import point_layouts

    with pytest.raises(ValueError, match="empty"):
        point_layouts(("a",), (("b",), ()))


def test_the_real_layouts_end_in_the_current_one_and_start_at_the_legacy_one():
    from pipeline.points import LEGACY_POINT_FIELDS, POINT_LAYOUTS

    assert POINT_LAYOUTS[0] == LEGACY_POINT_FIELDS
    assert POINT_LAYOUTS[-1] == POINT_FIELDS
    lengths = [len(layout) for layout in POINT_LAYOUTS]
    assert len(set(lengths)) == len(lengths)  # told apart by length


def test_a_chunk_of_any_published_generation_is_recognised_read_and_upgraded():
    from pipeline.points import POINT_LAYOUTS, read_tile, tile_fields, upgrade_tile

    for layout in POINT_LAYOUTS:
        data = np.arange(len(layout) * TILE * TILE, dtype="<u2").tobytes()
        assert tile_fields(data) == layout
        assert list(read_tile(data)) == list(layout)
        up = np.frombuffer(upgrade_tile(data), dtype="<u2").reshape(len(POINT_FIELDS), TILE, TILE)
        old = np.frombuffer(data, dtype="<u2").reshape(len(layout), TILE, TILE)
        assert (up[: len(layout)] == old).all()  # what was there is untouched
        assert (up[len(layout) :] == NODATA).all()  # what is newer reads as no data


def test_tile_fields_takes_the_layouts_as_an_argument_for_a_generation_not_built_yet():
    from pipeline.points import point_layouts, tile_fields

    layouts = point_layouts(("a", "b"), (("c",), ("d",)))
    middle = bytes(3 * TILE * TILE * 2)
    assert tile_fields(middle, layouts) == ("a", "b", "c")
    with pytest.raises(ValueError, match="no known layout"):
        tile_fields(bytes(7 * TILE * TILE * 2), layouts)


def test_every_published_point_layout_is_a_prefix_of_the_next():
    from pipeline.points import POINT_LAYOUTS

    assert [len(x) for x in POINT_LAYOUTS] == [27, 29, 32, 34]  # milestones 1-24, 25, 28, 29
    for older, newer in zip(POINT_LAYOUTS, POINT_LAYOUTS[1:], strict=False):
        assert newer[: len(older)] == older
    assert POINT_LAYOUTS[-1] == POINT_FIELDS


def test_the_default_series_rebuild_leaves_the_biosphere_layers_to_their_own_job(tmp_path):
    import json

    from pipeline.encode import scalar_png
    from pipeline.layers import BIO
    from pipeline.points import build_series

    dates = ["2026-11-01", "2026-11-02"]
    for d in dates:
        (tmp_path / "fields" / d).mkdir(parents=True)
        for lid in ("olr", *BIO):
            (tmp_path / "fields" / d / f"{lid}.png").write_bytes(scalar_png(RAMP))
    (tmp_path / "manifest.json").write_text(
        json.dumps({"dates": dates, "built_layers": ["olr", *BIO]})
    )
    # The bio job rebuilds its own series (and the ERA5 build does not download its maps), so
    # the daily ERA5 build must not write them a second time or blank them out.
    assert build_series(tmp_path) == 648
    assert (tmp_path / "series" / "olr").is_dir()
    assert not any((tmp_path / "series" / lid).exists() for lid in BIO)
    assert build_series(tmp_path, layers=list(BIO)) == 3 * 648  # asked for by name: built
