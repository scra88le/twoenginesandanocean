import math

import pytest

from pipeline.layers import ADVANCED, ANOMALY, GROUP_BLURBS, GROUPS, LAYERS, MENU, NATURAL, VECTOR

SPEC_IDS = [
    "asr_toa", "asr_sfc", "net_toa", "olr", "t_emit", "carnot", "g_max", "j_conv", "j_ratio",
    "lh", "sh", "evap_frac", "wind10", "wind100", "jet250", "ke_col", "diss_bl", "tcwv",
    "precip", "p_lift", "div_e", "flux_e", "human_q", "human_ratio", "net_sfc",
    "human_work", "human_heat",  # milestone 25, appended
    "bio_gpp", "bio_reco", "bio_nee",  # milestone 28, appended
    "bio_eff", "bio_wue",  # milestone 29, appended
]  # fmt: skip


def test_ids_match_the_spec_exactly_and_in_order():
    assert list(LAYERS) == SPEC_IDS


def test_natural_layers_have_anomalies_and_human_layers_do_not():
    assert NATURAL == tuple(i for i in SPEC_IDS if not i.startswith(("human_", "bio_")))
    assert NATURAL[-1] == "net_sfc"  # appended last, so earlier point-chunk fields keep their place
    for lid, spec in LAYERS.items():
        assert spec.anomaly == (lid in NATURAL)


def test_vector_layers():
    assert set(VECTOR) == {"wind10", "wind100", "jet250", "flux_e"}
    for lid in VECTOR:
        assert LAYERS[lid].uv_encode is not None
    for lid in set(LAYERS) - set(VECTOR):
        assert LAYERS[lid].uv_encode is None


def test_groups_follow_the_title_of_the_site():
    assert GROUPS == {
        1: "Engine one: surface to sky",
        2: "Engine two: tropics to poles",
        3: "The ocean",
        4: "Water",
        5: "Humans",
        6: "Engine three: life",  # proposal v3; its first layers came with milestone 28
    }
    assert set(GROUP_BLURBS) == set(GROUPS) and all(GROUP_BLURBS.values())
    assert sorted({s.group for s in LAYERS.values()}) == [1, 2, 3, 4, 5, 6]
    assert LAYERS["net_sfc"].group == 3


def test_menu_lists_every_layer_once_in_the_proposed_order():
    assert sorted(MENU) == sorted(LAYERS)  # every layer once, none invented
    by_group = {g: [i for i in MENU if LAYERS[i].group == g] for g in GROUPS}
    assert by_group[1] == [
        "asr_sfc", "carnot", "g_max", "j_ratio", "evap_frac", "j_conv", "lh", "sh",
    ]  # fmt: skip
    assert by_group[2] == [
        "net_toa", "div_e", "flux_e", "ke_col", "jet250", "asr_toa", "olr", "t_emit", "diss_bl",
        "wind10", "wind100",
    ]  # fmt: skip
    assert by_group[3] == ["net_sfc"]
    assert by_group[4] == ["precip", "tcwv", "p_lift"]
    assert by_group[5] == ["human_q", "human_work", "human_heat", "human_ratio"]
    # the plain ones, then the advanced
    assert by_group[6] == ["bio_gpp", "bio_nee", "bio_reco", "bio_eff", "bio_wue"]
    # life sits between Water and Humans: the cascade runs water, life, humanity
    assert MENU.index("p_lift") < MENU.index("bio_gpp") < MENU.index("human_q")
    assert [LAYERS[i].menu_order for i in MENU] == list(range(len(MENU)))


def test_advanced_layers_are_the_technical_ones_and_come_after_the_plain_ones():
    assert set(ADVANCED) == {
        "j_conv", "lh", "sh", "asr_toa", "olr", "t_emit", "diss_bl", "wind10", "wind100", "p_lift",
        "bio_reco", "bio_eff", "bio_wue",
    }  # fmt: skip
    assert {i for i, s in LAYERS.items() if s.advanced} == set(ADVANCED)
    for g in GROUPS:
        flags = [LAYERS[i].advanced for i in MENU if LAYERS[i].group == g]
        assert flags == sorted(flags), f"group {g}: an advanced layer comes before a plain one"
    # the layers the story and the readout rely on are not hidden away
    plain = ("net_toa", "asr_sfc", "carnot", "j_ratio", "evap_frac", "div_e", "ke_col", "net_sfc")
    for lid in (*plain, "precip"):
        assert not LAYERS[lid].advanced


def test_net_sfc_is_a_diverging_layer_centred_on_zero():
    s = LAYERS["net_sfc"]
    assert s.colour == "balance" and s.centre == 0 and s.display == (-200, 200)
    assert s.encode[0] < -842 and s.encode[1] > 500  # the 2026-07 extremes fit
    assert s.anomaly_encode is not None  # linear in its inputs: it has an anomaly


def test_log_layers_match_the_catalogue():
    assert {i for i, s in LAYERS.items() if s.log} == {
        "diss_bl", "precip", "p_lift", "human_q", "human_ratio", "human_work", "human_heat"
    }  # fmt: skip
    for s in LAYERS.values():
        if s.log:
            assert s.encode[0] > 0 and s.display[0] > 0


@pytest.mark.parametrize("lid", SPEC_IDS)
def test_encode_range_contains_display_range(lid):
    s = LAYERS[lid]
    if s.display is None:  # "auto"
        return
    assert s.encode[0] <= s.display[0] and s.display[1] <= s.encode[1]


def _span(lo, hi, log):
    return math.log10(hi) - math.log10(lo) if log else hi - lo


@pytest.mark.parametrize("lid", SPEC_IDS)
def test_resolution_is_fine_relative_to_the_display_range(lid):
    s = LAYERS[lid]
    lo, hi = s.display if s.display is not None else s.encode
    assert s.resolution <= _span(lo, hi, s.log) / 1000


@pytest.mark.parametrize("lid", SPEC_IDS)
def test_encode_ranges_fit_in_uint16_at_their_resolution(lid):
    s = LAYERS[lid]
    assert _span(*s.encode, s.log) / s.resolution <= 65_533
    if s.uv_encode is not None:
        assert _span(*s.uv_encode, False) / s.uv_resolution <= 65_533
    if s.anomaly_encode is not None:
        assert _span(*s.anomaly_encode, False) / s.anomaly_resolution <= 65_533


def test_spec_display_ranges_are_kept():
    assert LAYERS["carnot"].display == (0, 30)
    assert LAYERS["human_ratio"].display == (1e-4, 10)
    assert LAYERS["div_e"].display is None and LAYERS["flux_e"].display is None


def test_spec_encode_overrides():
    assert LAYERS["carnot"].encode == (0, 45)
    assert LAYERS["div_e"].encode == (-2000, 2000)
    assert LAYERS["flux_e"].uv_encode == (-1.5e9, 1.5e9)


def test_anomaly_ranges_are_symmetric_and_linear():
    for lid in ANOMALY:
        lo, hi = LAYERS[lid].anomaly_encode
        assert lo == -hi and hi > 0
        d_lo, d_hi = LAYERS[lid].anomaly_display
        assert d_lo == -d_hi and 0 < d_hi <= hi  # shown within what is stored


def test_natural_layers_have_anomalies_except_the_vector_ones():
    assert set(ANOMALY) == set(NATURAL) - set(VECTOR)
    for lid in VECTOR:
        assert LAYERS[lid].anomaly_encode is None and LAYERS[lid].anomaly_display is None
    assert LAYERS["precip"].anomaly_colour == "BrBG" and LAYERS["olr"].anomaly_colour == "balance"


CONCEPT = ("net_toa", "carnot", "g_max", "div_e", "net_sfc")
WIND = ("wind10", "wind100", "jet250")
BOTH = (
    "asr_toa", "asr_sfc", "olr", "t_emit", "j_conv", "lh", "sh", "evap_frac", "tcwv", "precip",
    "p_lift", "ke_col", "diss_bl",
)  # fmt: skip


def test_modes_follow_the_v2_table():
    for lid in CONCEPT:
        assert LAYERS[lid].modes == ("climate", "today", "anom")
        assert LAYERS[lid].default_mode == "climate"
    assert LAYERS["j_ratio"].modes == ("climate",) and LAYERS["j_ratio"].default_mode == "climate"
    for lid in BOTH:
        assert LAYERS[lid].modes == ("climate", "today", "anom")
        assert LAYERS[lid].default_mode == "today"
    for lid in WIND:
        assert LAYERS[lid].modes == ("today",) and LAYERS[lid].default_mode == "today"
    for lid in ("human_q", "human_work", "human_heat", "human_ratio"):
        # present-day typical months and the days; no anomaly (milestone 25)
        assert LAYERS[lid].modes == ("climate", "today") and LAYERS[lid].default_mode == "today"


def test_flux_e_has_no_climate_raster_yet():
    # Its climate frames are arrows only (clim/{frame}/flux_e_uv.png); see DECISIONS.md.
    assert LAYERS["flux_e"].modes == ("today",)


def test_modes_agree_with_the_anomaly_and_default_is_supported():
    for lid, s in LAYERS.items():
        assert ("anom" in s.modes) == (s.anomaly_encode is not None and lid != "j_ratio")
        assert s.default_mode is None or s.default_mode in s.modes


def test_human_layers_have_a_kind():
    from pipeline.layers import BIO_ALL as BIO
    from pipeline.layers import HUMAN

    assert HUMAN == ("human_q", "human_ratio", "human_work", "human_heat")
    assert {lid: LAYERS[lid].kind for lid in HUMAN} == {
        "human_q": "flow", "human_work": "flow", "human_heat": "flow", "human_ratio": "ratio",
    }  # fmt: skip
    # only the human and biosphere layers carry a kind: the natural layers are all W m-2 or plain
    assert all(s.kind is None for lid, s in LAYERS.items() if lid not in (*HUMAN, *BIO))


BIO = ("bio_gpp", "bio_reco", "bio_nee")


def test_the_biosphere_layers_are_group_6_flows_with_climate_and_today():
    from pipeline.layers import BIO as layers_bio

    assert layers_bio == BIO
    for lid in BIO:
        s = LAYERS[lid]
        assert s.group == 6 and s.kind == "flow" and s.units == "W m-2"
        assert s.anomaly is False and s.anomaly_encode is None  # no 1991-2020 record (F16)
        # typical months of the CAMS record, and the days; no "Today vs normal": too short a record
        assert s.modes == ("climate", "today") and s.default_mode == "today"
        assert s.uv_encode is None and not s.log
    assert LAYERS["bio_reco"].advanced
    assert not LAYERS["bio_gpp"].advanced and not LAYERS["bio_nee"].advanced


def test_the_two_derived_biosphere_layers_are_advanced_ratios():
    from pipeline.layers import BIO_ALL, BIO_DERIVED, LATE_POINT_GENERATIONS

    assert BIO_DERIVED == ("bio_eff", "bio_wue") and BIO_ALL == (*BIO, *BIO_DERIVED)
    assert LATE_POINT_GENERATIONS[-1] == BIO_DERIVED  # a new point layout of 34 fields
    for lid, units in zip(BIO_DERIVED, ("%", "ratio"), strict=True):
        s = LAYERS[lid]
        assert s.group == 6 and s.kind == "ratio" and s.units == units and s.advanced
        assert s.anomaly is False and s.colour == "viridis" and not s.log
        assert s.modes == ("climate", "today") and s.default_mode == "today"
        assert 0 < s.resolution <= (s.display[1] - s.display[0]) / 1000
        assert (s.encode[1] - s.encode[0]) / s.resolution <= 65_533
    assert LAYERS["bio_eff"].display == (0, 3) and LAYERS["bio_wue"].display == (0, 0.1)


def test_the_biosphere_scales_follow_the_proposal():
    gpp, reco, nee = (LAYERS[i] for i in BIO)
    assert (gpp.colour, gpp.display, gpp.encode) == ("viridis", (0, 8), (0, 15))
    assert (reco.colour, reco.display, reco.encode) == ("magma", (0, 8), (0, 15))
    # the land's counterpart of net_sfc: same colour scale, centred on zero
    assert (nee.colour, nee.centre, nee.display, nee.encode) == ("balance", 0, (-3, 3), (-10, 10))
    for s in (gpp, reco, nee):  # at most 1/1000 of the display span, and fits in 65 533 steps
        assert 0 < s.resolution <= (s.display[1] - s.display[0]) / 1000
        assert (s.encode[1] - s.encode[0]) / s.resolution <= 65_533


def test_a_human_climate_label_is_not_put_on_a_biosphere_layer():
    from pipeline.publish import _climate_label

    clim = {"human": {"label": "2024 energy use"}}
    assert _climate_label(LAYERS["human_q"], clim) == "2024 energy use"
    assert all(_climate_label(LAYERS[i], clim) is None for i in BIO)
