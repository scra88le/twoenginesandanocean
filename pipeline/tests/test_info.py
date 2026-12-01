import pytest

from pipeline import derived
from pipeline.info import INFO
from pipeline.layers import LAYERS

FIELDS = ("summary", "source", "formula", "sign", "meaning", "caveats")


def test_every_layer_has_info_and_nothing_else_does():
    assert set(INFO) == set(LAYERS)


@pytest.mark.parametrize("lid", list(LAYERS))
def test_info_is_complete(lid):
    info = INFO[lid]
    for f in FIELDS:
        assert getattr(info, f).strip(), f"{lid}.{f} is empty"


@pytest.mark.parametrize("lid", list(LAYERS))
def test_summary_is_one_short_line(lid):
    s = INFO[lid].summary
    assert "\n" not in s and len(s) <= 100


@pytest.mark.parametrize("lid", [i for i in LAYERS if not i.startswith(("human_", "bio_"))])
def test_natural_layers_name_era5_as_their_source(lid):
    assert "ERA5" in INFO[lid].source


def test_config_values_are_filled_in_from_derived():
    assert f"{derived.H_LIFT_M:.0f} m" in INFO["p_lift"].formula
    assert f"{derived.SMOOTH_LENGTH_M / 1e3:.0f} km" in INFO["div_e"].formula
    for info in INFO.values():
        for f in FIELDS:
            assert "{" not in getattr(info, f), "unfilled placeholder"


def test_masked_layers_explain_their_mask():
    for lid in ("g_max", "j_ratio", "evap_frac", "human_ratio"):
        assert INFO[lid].mask
    for lid in ("olr", "precip", "carnot"):
        assert INFO[lid].mask is None


def test_p_lift_is_labelled_indicative():
    assert "indicative" in INFO["p_lift"].summary.lower()
    assert "indicative" in LAYERS["p_lift"].title.lower()


def test_flipped_fluxes_state_the_sign_convention():
    for lid in ("olr", "lh", "sh", "j_conv"):
        assert "upward" in INFO[lid].sign.lower()


def test_every_layer_says_how_its_anomaly_is_made_or_why_there_is_none():
    from pipeline.layers import ANOMALY, LAYERS

    for lid in LAYERS:
        text = INFO[lid].anomaly
        assert text
        if lid in ANOMALY:
            assert "1991–2020" in text and ("Exact" in text or "approximation" in text)
        else:
            assert text.startswith("No anomaly")
    assert "approximation" in INFO["carnot"].anomaly and "Exact" in INFO["olr"].anomaly


def test_net_sfc_says_the_surface_budget_does_not_close():
    caveats = INFO["net_sfc"].caveats
    assert "do not close" in caveats and "top-of-atmosphere" in caveats


@pytest.mark.parametrize("lid", ["bio_gpp", "bio_reco", "bio_nee"])
def test_biosphere_layers_say_modelled_name_cams_and_the_missing_climatology(lid):
    info = INFO[lid]
    assert "CAMS" in info.source and "not observed" in info.source
    assert "Climate mode" in info.anomaly and "2024" in info.anomaly
    assert info.mask and "ocean" in info.mask.lower()


def test_the_energy_per_carbon_is_quoted_from_derived():
    assert f"{derived.E_CARBON_KJ_PER_MOL:.0f} kJ per mol C" in INFO["bio_gpp"].formula
    assert f"{derived.E_CARBON / 1000:.2f} kJ per g C" in INFO["bio_reco"].formula
    assert "12.011 / 44.009" in INFO["bio_gpp"].formula


def test_the_net_exchange_says_it_is_cams_own_nee_and_not_the_difference():
    nee = INFO["bio_nee"]
    assert "aco2nee" in nee.source and "aco2nee" in nee.caveats
    assert "not the difference" in nee.caveats and "−40 TW" in nee.caveats
    assert "bio_gpp − bio_reco" not in nee.formula  # no longer the formula
    assert "not read from a document" in nee.caveats  # the cause is a hypothesis, said so


def test_a_mask_text_starts_with_the_reason_because_the_legend_says_grey_before_it():
    # web/src/legend.ts shows `Grey: <text up to the first colon or full stop>`
    for lid, info in INFO.items():
        if info.mask:
            assert not info.mask.lower().startswith("grey"), lid
