"""The layer catalogue: IDs, units, colour scales, display ranges and fixed encode ranges.

IDs are used in file paths, URLs and code, so they match the spec exactly. Display ranges
are the catalogue's ("auto" is None). Encode ranges are fixed, wider than the display ranges
so real values aren't clipped (uint16 leaves the steps fine), and stored in the manifest.
For log layers both ranges are in the layer's units and packing happens in log10 space.
"""

from __future__ import annotations

from dataclasses import dataclass

from .derived import AMOC_SPLIT_M


@dataclass(frozen=True)
class LayerSpec:
    id: str
    title: str
    group: int
    units: str
    colour: str
    display: tuple[float, float] | None  # None = "auto" (2nd-98th percentile)
    encode: tuple[float, float]
    log: bool = False
    centre: float | None = None  # diverging scales: the value at the centre colour
    uv_encode: tuple[float, float] | None = None  # vector layers: range for u and v
    anomaly: bool = True  # a natural layer, from ERA5 (the human layers are not)
    anomaly_encode: tuple[float, float] | None = None  # set for layers with an anomaly variant
    resolution: float = 0.0  # quantisation step: layer units, or log10 decades for log layers
    uv_resolution: float | None = None
    anomaly_resolution: float | None = None
    anomaly_display: tuple[float, float] | None = None
    anomaly_colour: str = "balance"
    hatch_zero: bool = False  # cells clamped at exactly 0 are hatched (carnot)
    modes: tuple[str, ...] = ()  # the UI timescales offered: climate, today, anom (set below)
    default_mode: str | None = None
    advanced: bool = False  # technical layers sit under "More layers" in the menu (set below)
    menu_order: int = 0  # position in the menu, from MENU (set below)
    # "flow" (W m-2), "stock" or "ratio" (the human layers); "carbon" (g C m-2 day-1, not
    # energy: `co2_flux`, milestone 31, whose legend says so)
    kind: str | None = None


GROUPS = {
    1: "Engine one: surface to sky",
    2: "Engine two: tropics to poles",
    3: "The ocean",
    4: "Water",
    5: "Humans",
    6: "Engine three: life",  # proposal v3; the menu puts it between Water and Humans (MENU)
}

# One line under each group header in the menu.
GROUP_BLURBS = {
    1: "Sunlight heats the surface; convection lifts the heat away and does work on the way.",
    2: "Heat flows from the tropics to the poles, and the flow drives winds and jet streams.",
    3: "The ocean stores heat and carries part of the transport. ERA5's surface budget.",
    4: "Water carries heat up as vapour and gives it back as rain.",
    5: "Humanity's engine: free energy taken from the others, its useful work and waste heat.",
    6: (
        "Life turns sunlight into chemical free energy and spends it again: the third engine, "
        "held back by the other two."
    ),
}

# The menu order, plain layers before the technical ones of each group (F10). Layer IDs and
# the order of LAYERS are unchanged: the point-chunk field order follows LAYERS.
MENU = (
    "asr_sfc", "carnot", "g_max", "j_ratio", "evap_frac", "j_conv", "lh", "sh",
    "net_toa", "div_e", "flux_e", "ke_col", "jet250", "asr_toa", "olr", "t_emit", "diss_bl",
    "wind10", "wind100",
    "net_sfc",
    "precip", "tcwv", "p_lift",
    "bio_gpp", "bio_nee", "bio_reco", "bio_eff", "bio_wue",
    "human_q", "human_work", "human_heat", "human_ratio",
)  # fmt: skip
ADVANCED = (
    "j_conv", "lh", "sh", "asr_toa", "olr", "t_emit", "diss_bl", "wind10", "wind100", "p_lift",
    "bio_reco", "bio_eff", "bio_wue",
)  # fmt: skip

_W = "W m-2"

# Encode ranges come from physical limits and the 2026-10-01 data (see docs/DECISIONS.md).
_SPECS = [
    LayerSpec(
        "asr_toa", "Sunlight absorbed, top of atmosphere", 2, _W, "inferno", (0, 450), (0, 600)
    ),
    LayerSpec("asr_sfc", "Sunlight absorbed, surface", 1, _W, "inferno", (0, 350), (0, 500)),
    LayerSpec(
        "net_toa",
        "Net radiation, top of atmosphere",
        2,
        _W,
        "balance",
        (-200, 200),
        (-400, 400),
        centre=0,
    ),
    LayerSpec("olr", "Heat radiated to space, OLR", 2, _W, "thermal", (100, 320), (50, 400)),
    LayerSpec(
        "t_emit", "Temperature seen from space, T_e", 2, "K", "thermal", (200, 290), (150, 300)
    ),
    LayerSpec(
        "carnot",
        "Efficiency ceiling, Carnot limit",
        1,
        "%",
        "viridis",
        (0, 30),
        (0, 45),
        hatch_zero=True,
    ),
    LayerSpec("g_max", "Maximum convective power", 1, _W, "magma", (0, 15), (0, 60)),
    LayerSpec(
        "j_conv", "Heat lifted by convection, LE + H", 1, _W, "magma", (0, 300), (-300, 1500)
    ),
    LayerSpec(
        "j_ratio", "Share of the optimum, r_J", 1, "ratio", "balance", (0, 2), (-50, 50), centre=1
    ),
    LayerSpec("lh", "Latent heat flux", 1, _W, "deep", (0, 300), (-200, 1200)),
    LayerSpec("sh", "Sensible heat flux", 1, _W, "amp", (-50, 150), (-300, 600)),
    LayerSpec("evap_frac", "Evaporative fraction", 1, "0-1", "BrBG", (0, 1), (-20, 20)),
    LayerSpec("wind10", "Wind 10 m", 2, "m s-1", "viridis", (0, 25), (0, 90), uv_encode=(-60, 60)),
    LayerSpec(
        "wind100", "Wind 100 m", 2, "m s-1", "viridis", (0, 30), (0, 120), uv_encode=(-80, 80)
    ),
    LayerSpec(
        "jet250",
        "Jet stream 250 hPa",
        2,
        "m s-1",
        "viridis",
        (0, 80),
        (0, 220),
        uv_encode=(-150, 150),
    ),  # fmt: skip
    LayerSpec("ke_col", "Column kinetic energy", 2, "MJ m-2", "magma", (0, 6), (0, 40)),
    LayerSpec(
        "diss_bl",
        "Friction near the ground, BL dissipation",
        2,
        _W,
        "magma",
        (0.01, 20),
        (1e-4, 1e3),
        log=True,
    ),
    LayerSpec("tcwv", "Column water vapour", 4, "kg m-2", "rain", (0, 70), (0, 120)),
    LayerSpec("precip", "Precipitation", 4, "mm day-1", "rain", (0.1, 100), (1e-3, 1e3), log=True),
    LayerSpec(
        "p_lift",
        "Power lifting water (indicative)",
        4,
        _W,
        "deep",
        (0.01, 10),
        (1e-5, 1e3),
        log=True,
    ),  # fmt: skip
    LayerSpec(
        "div_e",
        "Heat exported by the air, energy flux divergence (smoothed)",
        2,
        _W,
        "balance",
        None,
        (-2000, 2000),
        centre=0,
    ),  # fmt: skip
    LayerSpec(
        "flux_e",
        "Divergent energy transport",
        2,
        "W m-1",
        "cividis",
        None,
        (0, 2.2e9),
        uv_encode=(-1.5e9, 1.5e9),
    ),  # fmt: skip
    LayerSpec(
        "human_q",
        "Human primary power, P",
        5,
        _W,
        "magma",
        (0.001, 100),
        (1e-5, 1e4),
        log=True,
        anomaly=False,
        kind="flow",
    ),  # fmt: skip
    LayerSpec(
        "human_ratio",
        "Human power against friction near the ground, r_H",
        5,
        "ratio",
        "balance",
        (1e-4, 10),
        (1e-7, 1e4),
        log=True,
        centre=1,
        anomaly=False,
        kind="ratio",
    ),  # fmt: skip
    # Appended, so the point-chunk field order of the layers above doesn't change.
    LayerSpec(
        "net_sfc",
        "Net heat into the surface",
        3,
        _W,
        "balance",
        (-200, 200),
        (-1000, 700),  # daily values reach -842 over the ocean (2026-07)
        centre=0,
    ),  # fmt: skip
    # The technosphere's cascade (milestone 25): P splits into useful work and waste heat.
    # After the readout extras in the point chunks (`LATE_POINT_LAYERS`).
    LayerSpec(
        "human_work",
        "Useful work from human energy use, W_u",
        5,
        _W,
        "inferno",
        (0.001, 100),
        (1e-5, 1e4),
        log=True,
        anomaly=False,
        kind="flow",
    ),  # fmt: skip
    LayerSpec(
        "human_heat",
        "Waste heat from human energy use",
        5,
        _W,
        "amp",
        (0.001, 100),
        (1e-5, 1e4),
        log=True,
        anomaly=False,
        kind="flow",
    ),  # fmt: skip
    # The land biosphere, the third engine (milestone 28): CAMS gross primary production and
    # ecosystem respiration as free energy (E_C per carbon fixed). Land only; Today only until
    # their typical months exist (milestone 29). After the human layers in the point chunks.
    LayerSpec(
        "bio_gpp",
        "Biosphere power, GPP",
        6,
        _W,
        "viridis",
        (0, 8),
        (0, 15),
        anomaly=False,
        kind="flow",
    ),  # fmt: skip
    LayerSpec(
        "bio_reco",
        "Free energy used up by respiration",
        6,
        _W,
        "magma",
        (0, 8),
        (0, 15),
        anomaly=False,
        kind="flow",
    ),  # fmt: skip
    LayerSpec(
        "bio_nee",
        "Charging the chemical battery",
        6,
        _W,
        "balance",
        (-3, 3),
        (-10, 10),
        centre=0,
        anomaly=False,
        kind="flow",
    ),  # fmt: skip
    # Milestone 29: the biosphere set against the other engines. Built from `bio_gpp` and the
    # day's `asr_sfc` and `lh` in the `bio` job. The encode ranges are the physical limits
    # (GPP up to 15 W m-2 over at least 10 W m-2 of sunlight or latent heat), not yet checked
    # against real data (docs/DECISIONS.md, 2026-12-01).
    LayerSpec(
        "bio_eff",
        "Photosynthetic efficiency",
        6,
        "%",
        "viridis",
        (0, 3),
        (0, 50),
        anomaly=False,
        kind="ratio",
    ),  # fmt: skip
    LayerSpec(
        "bio_wue",
        "Free energy per unit of evaporation",
        6,
        "ratio",
        "viridis",
        (0, 0.1),
        (0, 2),
        anomaly=False,
        kind="ratio",
    ),  # fmt: skip
]


# Quantisation steps: about what the data and display can resolve, so PNGs stay under
# 400 kB (measured 2026-10-18, see docs/DECISIONS.md). Log layers: decades (0.002 is 0.46%).
RESOLUTION = {
    "asr_toa": 0.25, "asr_sfc": 0.25, "net_toa": 0.25, "olr": 0.2, "t_emit": 0.02,
    "carnot": 0.02, "g_max": 0.01, "j_conv": 0.25, "j_ratio": 0.002, "lh": 0.25, "sh": 0.1,
    "evap_frac": 0.001, "wind10": 0.02, "wind100": 0.02, "jet250": 0.05, "ke_col": 0.005,
    "diss_bl": 0.002, "tcwv": 0.05, "precip": 0.002, "p_lift": 0.002, "div_e": 1.0,
    "flux_e": 1e6, "human_q": 0.002, "human_ratio": 0.002, "net_sfc": 0.25,
    "human_work": 0.002, "human_heat": 0.002,
    "bio_gpp": 0.005, "bio_reco": 0.005, "bio_nee": 0.005,
    "bio_eff": 0.002, "bio_wue": 0.0001,
}  # fmt: skip
UV_RESOLUTION = {"wind10": 0.1, "wind100": 0.1, "jet250": 0.1, "flux_e": 1e6}


# Anomaly colour scales: brown-green for water, blue-red for everything else.
WATER_ANOMALY = ("lh", "evap_frac", "tcwv", "precip", "p_lift")

# Fixed anomaly display ranges (+/-), so the colours mean the same on every date: about the
# 98th percentile of |anomaly| over the 78 dates published on 2026-10-19, rounded to a round
# number (pipeline/scripts/anomaly_ranges.py; see docs/DECISIONS.md, milestone 10).
ANOMALY_DISPLAY: dict[str, float] = {
    "asr_toa": 100, "asr_sfc": 150, "net_toa": 100, "olr": 100, "t_emit": 25, "carnot": 10,
    "g_max": 7.5, "j_conv": 150, "j_ratio": 1, "lh": 150, "sh": 100, "evap_frac": 0.5,
    "ke_col": 3, "diss_bl": 8, "tcwv": 20, "precip": 20, "p_lift": 4, "div_e": 1000,
}  # fmt: skip


# The land biosphere (group 6, from CAMS): Today, and Climate frames of the record's typical months.
BIO = ("bio_gpp", "bio_reco", "bio_nee")  # from CAMS alone
BIO_DERIVED = ("bio_eff", "bio_wue")  # `bio_gpp` over the day's `asr_sfc` and `lh` (milestone 29)
BIO_ALL = BIO + BIO_DERIVED  # everything the `bio` job builds and the ERA5 build leaves alone

# Layers whose idea shows in the climatology, so they open in Climate mode (PROPOSALS-v2 F1).
CLIMATE_FIRST = ("net_toa", "carnot", "g_max", "div_e", "net_sfc")
# Daily values test a theory meant for means against single days: offered in Climate only.
CLIMATE_ONLY = ("j_ratio",)
# `flux_e` has climate arrows but no climate magnitude raster yet (milestone 17).
TODAY_ONLY = ("flux_e",)


def _modes(s: LayerSpec) -> tuple[tuple[str, ...], str | None]:
    """The timescales the UI offers for a layer, and the one it opens in."""
    if s.id in BIO_ALL:  # typical months of the CAMS record, and the days; no "Today vs normal"
        return ("climate", "today"), "today"  # (the record is too short for a normal)
    if not s.anomaly:  # the human layers: typical months of present-day use, and the days
        return ("climate", "today"), "today"
    if s.id in CLIMATE_ONLY:
        return ("climate",), "climate"
    if s.uv_encode is not None or s.id in TODAY_ONLY:
        return ("today",), "today"
    return ("climate", "today", "anom"), ("climate" if s.id in CLIMATE_FIRST else "today")


def _complete(s: LayerSpec) -> LayerSpec:
    """Attach resolutions and, for natural non-vector layers, the anomaly encoding: +/- half
    the display span (or the encode span for "auto"), linear in layer units even for log
    layers, whose anomaly resolution is the display floor (a tenth of it made `diss_bl_anom`
    files 404 kB, just over the budget, for precision the anomalies don't have). Vector
    layers get no anomaly: the climatology of their speed can't be had from monthly means."""
    extra = {"resolution": RESOLUTION[s.id], "uv_resolution": UV_RESOLUTION.get(s.id)}
    if s.anomaly and s.uv_encode is None:
        lo, hi = s.display if s.display is not None else s.encode
        half = (hi - lo) / 2
        shown = ANOMALY_DISPLAY.get(s.id, half / 2)
        extra["anomaly_encode"] = (-half, half)
        extra["anomaly_resolution"] = s.display[0] if s.log else RESOLUTION[s.id]
        extra["anomaly_display"] = (-shown, shown)
        extra["anomaly_colour"] = "BrBG" if s.id in WATER_ANOMALY else "balance"
    extra["modes"], extra["default_mode"] = _modes(s)
    extra["advanced"] = s.id in ADVANCED
    extra["menu_order"] = MENU.index(s.id)
    return LayerSpec(**{**s.__dict__, **extra})


LAYERS: dict[str, LayerSpec] = {s.id: _complete(s) for s in _SPECS}
NATURAL = tuple(i for i, s in LAYERS.items() if s.anomaly)
HUMAN = tuple(i for i, s in LAYERS.items() if s.group == 5)
# Layers added after the point chunks' first layout go after the readout extras, so an older
# chunk is a prefix of a newer one and still reads (its missing fields are no data). One tuple
# per generation, oldest first. A milestone that adds map layers appends a tuple here AND puts
# the layers at the end of `_SPECS`: appending to `LAYERS` alone would put them before the
# extras and break every chunk already published.
LATE_POINT_GENERATIONS: tuple[tuple[str, ...], ...] = (
    ("human_work", "human_heat"),  # milestone 25
    BIO,  # milestone 28
    BIO_DERIVED,  # milestone 29
)
LATE_POINT_LAYERS = tuple(lid for generation in LATE_POINT_GENERATIONS for lid in generation)
VECTOR = tuple(i for i, s in LAYERS.items() if s.uv_encode is not None)
ANOMALY = tuple(i for i, s in LAYERS.items() if s.anomaly_encode is not None)


@dataclass(frozen=True)
class PointSpec:
    """A readout-only quantity stored in the point chunks but not drawn as a map layer."""

    id: str
    title: str
    units: str
    encode: tuple[float, float]
    resolution: float


EXTRAS: dict[str, PointSpec] = {
    s.id: s
    for s in (
        PointSpec("t_skin", "Surface (skin) temperature", "K", (150, 350), 0.02),
        PointSpec("j_opt", "Max-power convective flux", "W m-2", (0, 300), 0.25),
    )
}


@dataclass(frozen=True)
class LimbSpec:
    """One limb of the Atlantic overturning, drawn as coloured particles (the ocean overlay).

    Each date gets two files per limb and averaging: `{id}.png`, the depth-integrated transport
    per metre of width |(U, V)| (m2 s-1, log packing), which sets how densely particles are
    drawn, and `{id}_uv.png`, the depth-mean velocity (U, V) / H (m s-1), which moves them.
    """

    id: str
    title: str
    top_m: float  # depth range of the limb, m
    bottom_m: float
    colour: str  # particle colour, hex
    display: tuple[float, float]  # transport, m2 s-1 (log)
    encode: tuple[float, float]
    resolution: float  # log10 decades
    uv_encode: tuple[float, float]  # depth-mean velocity, m s-1
    uv_resolution: float
    min_thickness_m: float  # less water than this in the limb: masked
    speed_hi: float  # m s-1 that moves at the particle layer's top screen speed
    density_ref: float  # m2 s-1 at and above which every particle is drawn
    units: str = "m2 s-1"
    uv_units: str = "m s-1"


OCEAN_LIMBS: dict[str, LimbSpec] = {
    s.id: s
    for s in (
        LimbSpec(
            "amoc_upper", "Upper limb: warm water flowing north", 0.0, AMOC_SPLIT_M,
            "#f08a5d", (1, 1000), (1e-2, 1e5), 0.002, (-3, 3), 0.001,
            min_thickness_m=50.0, speed_hi=0.3, density_ref=200.0,
        ),
        LimbSpec(
            "amoc_deep", "Deep limb: cold water returning south", AMOC_SPLIT_M, float("inf"),
            "#6fb6f2", (1, 1000), (1e-2, 1e5), 0.002, (-1, 1), 0.0005,
            min_thickness_m=200.0, speed_hi=0.05, density_ref=150.0,
        ),
    )
}  # fmt: skip
