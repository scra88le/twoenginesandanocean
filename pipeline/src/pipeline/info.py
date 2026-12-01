"""Info-panel text for every layer: source, formula, sign convention, meaning and caveats.

Kept next to the formulas so each layer stays traceable to its ERA5 variables, and so the
config values the panels quote (lifting height, smoothing length) come from `derived`.
Published in the manifest; the front end only displays it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .derived import (
    AMOC_SPLIT_M,
    CARBON_MOLAR_MASS,
    CO2_MOLAR_MASS,
    COOLING_BASE_K,
    E_CARBON,
    E_CARBON_KJ_PER_MOL,
    H_LIFT_M,
    HEATING_BASE_K,
    LATENT_HEAT_VAPORISATION,
    MIN_ABSORBED_SUNLIGHT,
    MIN_SURFACE_SOLAR,
    MIN_TURBULENT_FLUX,
    NUCLEAR_EFFICIENCY,
    PHOTOSYNTHESIS_CEILING_PCT,
    PHOTOSYNTHESIS_CEILING_REFERENCE,
    SIGMA,
    SMOOTH_LENGTH_M,
    THERMAL_RENEWABLE_EFFICIENCY,
    USEFUL_FRACTION,
    carbon_per_water,
)


@dataclass(frozen=True)
class LayerInfo:
    summary: str  # the one-line description in the layer menu
    source: str
    formula: str
    sign: str
    meaning: str
    caveats: str
    mask: str | None = None  # why cells are greyed out, if the layer masks any
    anomaly: str = ""  # how the anomaly is computed, or why there is none


_DAILY = "ERA5 daily statistics (Copernicus Climate Change Service / ECMWF), UTC day"
_HUMAN_SOURCE = (
    "National primary energy by source: Our World in Data's energy dataset (Energy Institute "
    "Statistical Review, Ember; CC BY). Sector shares, placement and seasonal shape: EDGAR CO2 "
    "sector gridmaps (European Commission JRC; CC BY 4.0). Power stations: WRI Global Power "
    "Plant Database (CC BY 4.0). Countries: Natural Earth. Daily weather: ERA5 skin temperature."
)
_HUMAN_TIME = (
    "Climate mode: the latest energy year's typical month, from EDGAR's monthly sector shape "
    "(2016–2023 without 2020–2021). Today: the date's month, with the buildings' part scaled by "
    f"the day's skin temperature against the month's 1991–2020 normal (heating below "
    f"{HEATING_BASE_K - 273.15:.0f} °C, cooling above {COOLING_BASE_K - 273.15:.0f} °C)."
)
_HUMAN_CAVEATS = (
    "An estimate from annual national statistics spread over the map, not a measurement: "
    "national totals are right, the placement within a country follows EDGAR's emission "
    "maps. Traditional biomass (about 1.3 TW, mostly cooking fuel) is not in the statistics "
    "and not counted. Daily changes come from a simple temperature model of buildings only."
)

_BIO_SOURCE = (
    "CAMS global greenhouse gas forecasts (Copernicus Atmosphere Monitoring Service / ECMWF, via "
    "the Atmosphere Data Store; CC BY 4.0): the 00 UTC forecast of each UTC day, the accumulated "
    "flux at step 24 h minus step 0, divided by 86 400 s. Modelled by the IFS land-surface "
    "scheme (CTESSEL), not observed. Regridded from 0.1° to 0.5° by area-weighted averages."
)
_BIO_ENERGY = (
    f"× E_C, the free energy per carbon atom: {E_CARBON_KJ_PER_MOL:.0f} kJ per mol C "
    f"({E_CARBON / 1000:.2f} kJ per g C), a sixth of the Gibbs energy of glucose "
    f"(about 2 870 kJ per mol). The fluxes are CO₂ mass, so × {CARBON_MOLAR_MASS} / "
    f"{CO2_MOLAR_MASS} first. One g C m⁻² day⁻¹ is 0.46 W m⁻²."
)
_BIO_MASK = "Ocean and sea ice: the layer is land only (ERA5's land-sea mask)."
_BIO_NO_ANOMALY = (
    "No anomaly: the CAMS record starts in March 2024, far short of a 1991–2020 normal. Climate "
    "mode shows typical months of that record instead (each calendar month averaged over the "
    "complete months the record has of it, at least two; the legend names the years), and it is "
    "not a 1991–2020 mean. The ratios' Climate frames divide the same months' means of sunlight "
    "or latent heat from ERA5, not the 1991–2020 ones."
)

_SUM = f"{_DAILY}: daily sum of hourly accumulations, divided by 86 400 s"
_MEAN = f"{_DAILY}: daily mean of hourly values"
_UP = "Positive upward: heat leaving the surface. ECMWF stores fluxes as positive downward; the sign is flipped."
_DOWN = "Positive downward: energy absorbed."
_LAND = "Ocean and sea ice: the single-column model ignores heat storage, so it is shown over land only."
_WIND_CAVEAT = (
    "Computed from the day's mean u and v components, so it is the speed of the day's average "
    "wind. Where the direction changes during the day it is lower than the average speed."
)

_TEXT: dict[str, dict[str, str | None]] = {
    "asr_toa": dict(
        summary="Sunlight absorbed by the Earth system: the engine's fuel.",
        source=f"{_SUM}. Variable: top net solar radiation (tsr, parameter 178).",
        formula="ASR = tsr (incoming minus reflected sunlight at the top of the atmosphere)",
        sign=_DOWN,
        meaning=(
            "This is the fuel for the heat engine. On global average the Earth absorbs about "
            "240 W m⁻² of sunlight, most of it in the tropics where the sun is high. The "
            "difference between tropics and poles is what the atmosphere and oceans work to even out."
        ),
        caveats="Zero in polar night. Clouds change it a lot from day to day.",
    ),
    "asr_sfc": dict(
        summary="Sunlight absorbed at the surface, heating the ground and the ocean.",
        source=f"{_SUM}. Variable: surface net solar radiation (ssr, parameter 176).",
        formula="R_s = ssr (downward minus reflected sunlight at the surface)",
        sign=_DOWN,
        meaning=(
            "This heats the engine's hot side. It is the R_s of the maximum-power model: the "
            "energy the surface has to get rid of again, by radiation, evaporation and rising warm air."
        ),
        caveats="Depends on modelled clouds and surface reflectivity (snow, ice, desert).",
    ),
    "net_toa": dict(
        summary="Where Earth gains or loses energy overall (net radiation at the top of the atmosphere).",
        source=(
            f"{_SUM}. Variables: top net solar radiation (tsr, 178) and top net thermal "
            "radiation (ttr, 179)."
        ),
        formula="N = tsr − OLR, with OLR = −ttr",
        sign="Positive: the Earth system gains energy here. Negative: it loses energy.",
        meaning=(
            "The tropics take in more energy than they radiate away and the poles less. The "
            "atmosphere and oceans carry the surplus poleward, which is the engine's flow of heat "
            "from its hot side to its cold side. The global mean is close to zero."
        ),
        caveats=(
            "A single day reflects clouds and weather; the tropical surplus and polar deficit "
            "show most clearly in averages."
        ),
    ),
    "olr": dict(
        summary="Heat radiated to space: the engine's exhaust.",
        source=f"{_SUM}. Variable: top net thermal radiation (ttr, parameter 179).",
        formula="OLR = −ttr",
        sign="Positive upward: energy leaving the planet. ECMWF stores it as negative; the sign is flipped.",
        meaning=(
            "The Earth sheds the sunlight it absorbs as infrared radiation. Warm, dry, cloud-free "
            "regions emit most; the cold tops of deep thunderstorm clouds emit least."
        ),
        caveats="Daily mean; it changes with cloud cover from day to day.",
    ),
    "t_emit": dict(
        summary="The temperature at which Earth appears to radiate to space: the engine's cold side.",
        source=f"Derived from OLR. {_SUM}. Variable: ttr (parameter 179).",
        formula=f"T_e = (OLR / σ)^¼, with σ = {SIGMA} W m⁻² K⁻⁴",
        sign="Not applicable (a temperature).",
        meaning=(
            "This is the temperature of the engine's cold reservoir. Averaged over the globe it is "
            "about 255 K, about 33 K colder than the surface. That gap is the greenhouse effect, "
            "and it is the temperature range the atmospheric engine works across."
        ),
        caveats=(
            "An effective, blackbody-equivalent temperature, not the temperature of a particular "
            "layer. It mixes emission from the surface, water vapour and cloud tops."
        ),
    ),
    "carnot": dict(
        summary="The most work any engine could get from this heat flow (the Carnot limit).",
        source=(
            f"Derived. {_DAILY}. Variables: skin temperature (skt, 235), top net solar "
            "radiation (tsr, 178)."
        ),
        formula=(
            "η_C = (T_s − T_r) / T_s, clamped at 0. T_s is the skin temperature. T_r = "
            "(⟨ASR⟩ / σ)^¼ is the radiative temperature of the whole Earth system, from the "
            "area-weighted global mean of absorbed sunlight at the top of the atmosphere for the "
            "same day (about 255 K)."
        ),
        sign="Not applicable (an efficiency, in %).",
        meaning=(
            "About 12% on global average, and highest over hot tropical land and deserts. It is a "
            "theoretical ceiling: the real atmosphere converts far less, because carrying heat "
            "away reduces the temperature difference that drives the flow (see the maximum-power "
            "layers). The cold side is the temperature at which the whole system radiates to "
            "space, not the temperature of one height or of local cloud tops."
        ),
        caveats=(
            "Hatched where the surface is colder than T_r and the limit is clamped at zero, as "
            "over cold ice sheets and in polar night. Assumes a reversible engine. The cold side "
            "is one number for the whole map, so the local cloud signal is in the emission "
            "temperature layer instead."
        ),
    ),
    "g_max": dict(
        summary="The most power convection could generate at this surface (maximum-power model).",
        source=(
            f"Derived. {_DAILY}. Variables: ssr (176), skt (235), tsr (178). "
            "Model: Kleidon & Renner (2013)."
        ),
        formula=(
            "G_max = R_s² / (4 k_r T_s), with k_r = 4 σ T_r³ (T_r, the radiative temperature of "
            "the whole system as in the Carnot layer, clipped to 230–290 K). "
            "Reached at J_opt = R_s / 2."
        ),
        sign="Positive: power available to drive motion.",
        meaning=(
            "Rising air carries heat away from the surface, which shrinks the temperature "
            "difference that drives it. So there is an optimum heat flux, J_opt, at which the "
            "power generated peaks. Kleidon argues that convection over land runs close to this "
            "maximum."
        ),
        caveats=(
            "Single-column model without heat storage, so land only. Absolute values are "
            "illustrative and model-based."
        ),
        mask=_LAND,
    ),
    "j_conv": dict(
        summary="Heat carried up from the surface by rising air and evaporation.",
        source=(
            f"{_SUM}. Variables: surface latent heat flux (slhf, 147), surface sensible heat flux "
            "(sshf, 146)."
        ),
        formula="J = LE + H, with LE = −slhf and H = −sshf",
        sign=_UP,
        meaning=(
            "This is the engine's actual heat flow out of the surface. Compare it with J_opt, the "
            "flux at maximum power (the next layer shows the ratio)."
        ),
        caveats="Negative where the surface is colder than the air: at night, in polar regions, over sea ice.",
    ),
    "j_ratio": dict(
        summary="How close the land's convection is to its maximum-power flux (actual ÷ optimum).",
        source=f"Derived. {_DAILY}. Variables: slhf (147), sshf (146), ssr (176).",
        formula="r_J = (LE + H) / J_opt, with J_opt = R_s / 2",
        sign="A ratio. 1 means the surface runs exactly at maximum power.",
        meaning=(
            "Values near 1 mean the land surface sheds heat at about the rate that maximises the "
            "power of convection, as the maximum-power view predicts. Values well above or below "
            "1 point to other controls, such as dry soil or heat stored and released."
        ),
        caveats=(
            "Model-based. Daily values are affected by heat stored in soil and snow, which the "
            f"model ignores. Masked where R_s < {MIN_SURFACE_SOLAR:.0f} W m⁻², where J_opt is "
            "close to zero."
        ),
        mask=f"{_LAND} Also where there is too little sunlight (R_s < {MIN_SURFACE_SOLAR:.0f} W m⁻²).",
    ),
    "lh": dict(
        summary="Heat carried up in evaporated water (latent heat flux).",
        source=f"{_SUM}. Variable: surface latent heat flux (slhf, parameter 147).",
        formula="LE = −slhf",
        sign=_UP,
        meaning=(
            "The main way oceans and wet land shed heat. The energy is released higher up when "
            "the vapour condenses, which heats the atmosphere: water vapour is the engine's "
            "working fluid."
        ),
        caveats="Negative values mean condensation or frost forming on the surface.",
    ),
    "sh": dict(
        summary="Heat carried up by warm rising air (sensible heat flux).",
        source=f"{_SUM}. Variable: surface sensible heat flux (sshf, parameter 146).",
        formula="H = −sshf",
        sign=_UP,
        meaning="Dominates over deserts and dry land, where there is little water to evaporate.",
        caveats="Negative where the air is warmer than the surface.",
    ),
    "evap_frac": dict(
        summary="Share of the surface heat flux that goes into evaporation.",
        source=f"Derived. {_SUM}. Variables: slhf (147), sshf (146).",
        formula="EF = LE / (LE + H)",
        sign="A fraction from 0 (all sensible heat) to 1 (all evaporation).",
        meaning=(
            "Close to 1 over oceans and wet vegetation, low over deserts. It shows how much of "
            "the engine's heat flow uses water as its working fluid."
        ),
        caveats="Values outside 0–1 occur where H is negative; they are shown at the ends of the scale.",
        mask=f"Where LE + H is below {MIN_TURBULENT_FLUX:.0f} W m⁻² and the fraction is not meaningful.",
    ),
    "wind10": dict(
        summary="Wind speed 10 m above the surface.",
        source=f"{_MEAN}. Variables: 10 m u and v wind (u10, v10; parameters 165, 166).",
        formula="speed = √(u² + v²)",
        sign="Not applicable (a speed).",
        meaning=(
            "Part of the engine's mechanical output. Near the surface, friction turns this motion "
            "back into heat (see boundary-layer dissipation)."
        ),
        caveats=_WIND_CAVEAT,
    ),
    "wind100": dict(
        summary="Wind speed 100 m above the surface, about the hub height of wind turbines.",
        source=f"{_MEAN}. Variables: 100 m u and v wind (u100, v100; parameters 228246, 228247).",
        formula="speed = √(u² + v²)",
        sign="Not applicable (a speed).",
        meaning=(
            "The height where wind turbines tap the engine's output, so this is the layer to "
            "compare with human energy use."
        ),
        caveats=_WIND_CAVEAT,
    ),
    "jet250": dict(
        summary="Fast winds about 10 km up (jet stream, wind speed at 250 hPa).",
        source=(
            "ERA5 pressure-level daily statistics (Copernicus Climate Change Service / ECMWF), UTC "
            "day: daily mean. Variables: u and v wind at 250 hPa (parameters 131, 132)."
        ),
        formula="speed = √(u² + v²)",
        sign="Not applicable (a speed).",
        meaning=(
            "The fastest winds, driven by the temperature contrast between tropics and poles. "
            "Much of the atmosphere's kinetic energy sits in and around the jets."
        ),
        caveats=_WIND_CAVEAT,
    ),
    "ke_col": dict(
        summary="Kinetic energy of the air in the whole column.",
        source=f"{_MEAN}. Variable: vertical integral of kinetic energy (parameter 162059), J m⁻² ÷ 10⁶.",
        formula="KE = ∫ ½ (u² + v²) dp / g, from the surface to the top of the atmosphere",
        sign="Not applicable (always positive).",
        meaning=(
            "The engine's store of motion, about 1.5–2 MJ m⁻² on global average. It is topped up "
            "by the conversion of heat into motion and drained by friction within days."
        ),
        caveats="Daily mean of hourly values.",
    ),
    "diss_bl": dict(
        summary="Wind energy turned back into heat by friction near the ground (boundary-layer dissipation).",
        source=f"{_SUM}. Variable: boundary layer dissipation (bld, parameter 145).",
        formula="D_BL = bld",
        sign="Positive: kinetic energy converted to heat.",
        meaning=(
            "Over time, the power the engine generates equals the power lost to friction. Summed "
            "over the globe this is a few W m⁻²: about 1% of the absorbed sunlight, far below "
            "the Carnot limit."
        ),
        caveats=(
            "Boundary layer only: friction higher up and gravity-wave drag are not included. "
            "It is a model estimate, not a measured quantity."
        ),
    ),
    "tcwv": dict(
        summary="Water vapour in the whole column.",
        source=f"{_MEAN}. Variable: total column water vapour (tcwv, parameter 137).",
        formula="TCWV = ∫ q dp / g",
        sign="Not applicable (always positive).",
        meaning=(
            "Water vapour carries latent heat from where it evaporates to where it condenses. "
            "Warm air can hold more: about 7% more per kelvin."
        ),
        caveats="Daily mean of hourly values.",
    ),
    "precip": dict(
        summary="Precipitation: where water vapour condensed and released its latent heat.",
        source=f"{_DAILY}: daily sum of hourly accumulations. Variable: total precipitation (tp, parameter 228).",
        formula="P = tp × 1000 (m of water per day → mm per day)",
        sign="Not applicable (always positive).",
        meaning=(
            "Each millimetre per day of rain releases about 29 W m⁻² of latent heat into the "
            "atmosphere. Rain marks where the engine burns the fuel picked up as evaporation."
        ),
        caveats="Model precipitation, not observed. Below 0.001 mm per day it is shown as the lowest value.",
    ),
    "p_lift": dict(
        summary="Power spent lifting water that falls as rain (indicative).",
        source=f"Derived from precipitation. {_DAILY}. Variable: tp (parameter 228).",
        formula=f"P_lift = P g h_lift, with g = 9.81 m s⁻² and h_lift = {H_LIFT_M:.0f} m",
        sign="Positive: power used to lift water.",
        meaning=(
            "Lifting water vapour that later falls as rain uses part of the engine's power, "
            "estimated at around 1 W m⁻² globally. That is a large share of the engine's small output."
        ),
        caveats=(
            f"Indicative only: it assumes all rain is lifted through a fixed {H_LIFT_M:.0f} m, a "
            "round number. Real lifting heights vary widely."
        ),
    ),
    "div_e": dict(
        summary="Where the atmosphere exports (positive) or imports (negative) energy.",
        source=(
            f"{_MEAN}. Variable: vertical integral of divergence of total energy flux "
            "(parameter 162086), smoothed."
        ),
        formula=(
            f"Smoothed field D_s solves (1 − L² ∇²) D_s = D, with L = {SMOOTH_LENGTH_M / 1e3:.0f} km "
            "(diffusion on the sphere)"
        ),
        sign="Positive: the column exports energy. Negative: it imports energy.",
        meaning=(
            "On average the tropics export energy and the poles import it: the transport from "
            "the engine's hot side to its cold side."
        ),
        caveats=(
            "Daily maps are dominated by weather systems moving energy around; the tropics-to-"
            "poles pattern appears in averages. Smoothed to remove grid-scale noise."
        ),
    ),
    "flux_e": dict(
        summary="Energy transported by the atmosphere, from sources to sinks.",
        source="Derived from the smoothed divergence of total energy flux (see that layer). ERA5 parameter 162086.",
        formula="∇²χ = D_s − ⟨D_s⟩, F = ∇χ (the divergent part of the energy flux)",
        sign="The arrows point the way energy flows. The scalar map shows the size of the flux.",
        meaning=(
            "Summed across a latitude circle this matches ERA5's own energy transport: around "
            "5 PW (5 × 10¹⁵ W) poleward in mid-latitudes."
        ),
        caveats=(
            "The circulating part of the flux, which moves energy around but carries none across "
            "latitude circles, is left out."
        ),
    ),
    "net_sfc": dict(
        summary="Net heat into the surface: the ocean charging (positive) or discharging (negative).",
        source=(
            f"{_SUM}. Variables: ssr (176), str (177), slhf (147), sshf (146). "
            "Same-day sums, so the four terms close exactly."
        ),
        formula="Q_net = ssr − lw_up − LE − H, with lw_up = −str, LE = −slhf and H = −sshf",
        sign=(
            "Positive: energy flowing into the surface (it warms or stores heat). Negative: the "
            "surface gives energy up. The three loss terms are flipped from ECMWF's downward-positive "
            "convention, as in the other flux layers."
        ),
        meaning=(
            "The ocean is the engine's store and its second carrier of heat. It charges in the "
            "tropics and in summer, and discharges at high latitudes and in winter, and currents "
            "carry the difference between them. Over land the annual mean is near zero, because "
            "land stores little heat."
        ),
        caveats=(
            "Daily values swing with the seasons and the weather. ERA5's surface fluxes do not "
            "close against the top-of-atmosphere budget: in the 1991–2020 annual mean the global "
            "average is about +5 W m⁻² (about +7 over the ocean, about +1 over land), while the "
            "top-of-atmosphere imbalance is about +0.5 W m⁻². Read absolute ocean values with "
            "a bias of a few W m⁻² in mind; the patterns and the seasonal cycle are what to trust. "
            "Dates built before longwave was added to the daily fetch have no value."
        ),
    ),
    "bio_gpp": dict(
        summary="Power of life on land: sunlight stored as chemical free energy by plants.",
        source=_BIO_SOURCE + " Variable: aco2gpp, accumulated gross primary production.",
        formula=f"GPP (g C m⁻² s⁻¹) {_BIO_ENERGY}",
        sign=(
            "Positive: free energy stored by photosynthesis. The source gives it positive "
            "downward (into the plants); it is read once, in the loader, so that every "
            "biosphere layer is positive in the direction its title names."
        ),
        meaning=(
            "In Kleidon's view the biosphere is a third engine: it turns low-entropy sunlight "
            "into chemical free energy (the CH₂O + O₂ disequilibrium), and respiration spends "
            "it again as heat. World gross primary production is about 125 Pg C a year, roughly "
            "160 TW, several times humanity's primary power. Plants can only photosynthesise as "
            "fast as gas passes through their stomata, and that is tied to evaporation, which "
            "the maximum power of convection in Engine one limits."
        ),
        caveats=(
            "A model, not a measurement: CAMS's land fluxes come from the IFS land-surface scheme "
            "run with a bias correction against atmospheric CO₂, forced by the day's forecast "
            "weather. The published production and respiration are not themselves "
            "bias-corrected. Crops, forests and deserts are only as good as the model's land "
            "cover. Marine production is not included."
        ),
        mask=_BIO_MASK,
    ),
    "bio_reco": dict(
        summary="Free energy the land's life uses up again as respiration, released as heat.",
        source=_BIO_SOURCE + " Variable: aco2rec, accumulated ecosystem respiration.",
        formula=f"Reco (g C m⁻² s⁻¹) {_BIO_ENERGY}",
        sign=(
            "Positive: free energy spent by respiration (plants, soil microbes, animals). The "
            "source gives it negative, because the flux leaves the surface for the air (positive "
            "downward); it is flipped once, in the loader."
        ),
        meaning=(
            "Respiration is where the third engine's output goes: the free energy stored by "
            "photosynthesis is used up again, mostly within a year, and leaves as heat. Over a "
            "year the land is close to balance, so respiration is close to production, but "
            "not on any single day."
        ),
        caveats=(
            "Modelled, as for production. Ecosystem respiration here is plants plus soil, and "
            "does not include fire or human use of biomass."
        ),
        mask=_BIO_MASK,
    ),
    "bio_eff": dict(
        summary="How much of the sunlight the surface absorbs the land's plants store as chemical free energy.",
        source=(
            _BIO_SOURCE + " Divided by ERA5's surface net solar radiation (ssr, "
            + _DAILY.split(" (")[0] + ")."
        ),
        formula=(
            "bio_eff = bio_gpp / asr_sfc × 100 %, the gross production over the sunlight absorbed "
            f"at the surface; masked where less than {MIN_ABSORBED_SUNLIGHT:.0f} W m⁻² is absorbed."
        ),
        sign="Per cent, never negative: both parts are positive.",
        meaning=(
            "The third engine's efficiency, in the sense of the heat-engine layers: free energy "
            "stored per unit of sunlight in. Over most land it is well under 1 %. The theoretical "
            f"ceiling for a leaf is about {PHOTOSYNTHESIS_CEILING_PCT['c3']} % of total sunlight "
            f"for C₃ plants and about {PHOTOSYNTHESIS_CEILING_PCT['c4']:.0f} % for C₄ plants "
            f"({PHOTOSYNTHESIS_CEILING_REFERENCE}), so real canopies reach a small fraction of "
            "it. Kleidon's explanation is not the chemistry of the leaf but transport: gas "
            "exchange, tied to evaporation, which the maximum power of convection in Engine one "
            "limits (see the next layer)."
        ),
        caveats=(
            "Not the quantity of Zhu et al., which is net biomass over incident sunlight "
            "(read from their abstract, at 30 °C and today's CO₂): this layer is gross production "
            "over sunlight absorbed at the surface, so it is only a rough comparison. It is a "
            "ratio of two modelled and reanalysed fields built on different grids; where either "
            "is small the ratio is noisy, and a day's value can exceed the average several-fold "
            "in a short growing season. The sunlight is taken from the published ERA5 map."
        ),
        mask=(
            "Ocean and sea ice (the layer is land only), and places where the surface absorbs "
            f"less than {MIN_ABSORBED_SUNLIGHT:.0f} W m⁻²: polar night."
        ),
    ),
    "bio_wue": dict(
        summary="Free energy stored by plants per unit of water evaporated: life held back by the other engines.",
        source=(
            _BIO_SOURCE + " Divided by ERA5's latent heat flux (slhf, " + _DAILY.split(" (")[0]
            + ", sign flipped as in the Latent heat flux layer)."
        ),
        formula=(
            "bio_wue = bio_gpp / le, free energy stored per unit of latent heat (both W m⁻²); "
            f"masked where le is below {MIN_TURBULENT_FLUX:.0f} W m⁻². One kg of water evaporated "
            f"is {LATENT_HEAT_VAPORISATION / 1e6:.2f} MJ, so a ratio of 0.05 is about "
            f"{float(carbon_per_water(0.05)):.1f} g C per kg of water."
        ),
        sign="A ratio, never negative.",
        meaning=(
            "Kleidon's transport limit made visible. Carbon dioxide enters a leaf through the "
            "same stomata that let water out, so photosynthesis follows evaporation; and "
            "evaporation is held down by the maximum power of convection, Engine one's ceiling. "
            "So the third engine runs on what the first lets through. Where the ratio is high, "
            "life gets much free energy for little water (cool, humid, or C₄ vegetation); where "
            "it is low, the water is lost to bare soil, wet canopies and dry air."
        ),
        caveats=(
            "Latent heat is all evaporation, from soil and wet leaves as well as through the "
            "stomata, so this is an ecosystem-scale water-use efficiency, not a leaf's. "
            "Ratios of two fields from different models are noisy where the evaporation is small. "
            "The latent heat is taken from the published ERA5 map."
        ),
        mask=(
            "Ocean and sea ice (the layer is land only), and places where the latent heat flux "
            f"is below {MIN_TURBULENT_FLUX:.0f} W m⁻² (deserts, polar regions)."
        ),
    ),
    "bio_nee": dict(
        summary="Charging the chemical battery: the land's net exchange of free energy (CAMS).",
        source=_BIO_SOURCE + " Variable: aco2nee, accumulated net ecosystem exchange.",
        formula=f"NEE (g C m⁻² s⁻¹) {_BIO_ENERGY}",
        sign=(
            "Positive: the land stores more free energy than it spends (it takes carbon from "
            "the air). Negative: it spends more than it makes (it releases carbon). The source "
            "gives it positive downward, as it does production, so it is read as it comes."
        ),
        meaning=(
            "The land's counterpart of the ocean's net heat into the surface: the ocean is the "
            "heat battery, the biosphere a chemical one. It charges in the growing season and "
            "discharges in the dormant one, and over a year the two nearly cancel."
        ),
        caveats=(
            "This is CAMS's own net ecosystem exchange (aco2nee), not the difference of the two "
            "layers above. The difference of the published production and respiration came to "
            "about −40 TW over the world in November 2026 (−40 % of production), which cannot "
            "be the land's net; on 2026-11-20 a one-day probe found CAMS's exchange about 40 % "
            "smaller than that difference, the size of a bias-correction coefficient CAMS "
            "lists, which is the likely reason (not read from a document). So the three layers "
            "do not add up cell by cell. Both are small differences of large numbers: read "
            "patterns and sign rather than the last watt."
        ),
        mask=_BIO_MASK,
    ),
    "human_q": dict(
        summary="Free energy humanity takes from the Earth's engines, per area.",
        source=_HUMAN_SOURCE,
        formula=(
            "P = Σ components, direct-equivalent: fuel energy for coal, oil, gas and biofuel; "
            f"heat for nuclear (electricity ÷ {NUCLEAR_EFFICIENCY:.2f}) and bioenergy/geothermal "
            f"power (÷ {THERMAL_RENEWABLE_EFFICIENCY:.2f}); electricity for wind, solar and hydro. "
            "Each component is placed where its heat is released: conversion losses at power "
            "stations, electricity and fuel where they are used, shipping and aviation fuel over "
            f"the ocean. {_HUMAN_TIME}"
        ),
        sign="Positive: power drawn by the technosphere (all of it ends as heat).",
        meaning=(
            "In Kleidon's view humanity runs a fourth engine on free energy taken from the others: "
            "about 19 TW, 87 % of it from the fossil store, the biosphere's past output. Over the "
            "globe that is about 0.04 W m⁻², a ten-thousandth of absorbed sunlight, but in "
            "industrial regions it reaches several W m⁻², more than the wind dissipates there."
        ),
        caveats=_HUMAN_CAVEATS,
    ),
    "human_work": dict(
        summary="The part of human primary power that does useful work: motion, heat at use, light.",
        source=_HUMAN_SOURCE,
        formula=(
            "W_u = Σ component × useful fraction (final-to-useful exergy): electricity "
            f"{USEFUL_FRACTION['elec_industry']:.2f} in industry and "
            f"{USEFUL_FRACTION['elec_buildings']:.2f} in buildings; fuel "
            f"{USEFUL_FRACTION['fuel_industry']:.2f} in industry, "
            f"{USEFUL_FRACTION['fuel_transport']:.2f} in transport, "
            f"{USEFUL_FRACTION['fuel_buildings']:.2f} in buildings and "
            f"{USEFUL_FRACTION['fuel_bunkers']:.2f} for ships and aircraft; conversion losses 0. "
            f"{_HUMAN_TIME}"
        ),
        sign="Positive: useful work delivered.",
        meaning=(
            "About a fifth of the primary power, roughly 4 TW, ends as useful work. The rest is "
            "lost on the way, most of it in power stations and engines. The work itself also "
            "becomes heat in the end, so all of the primary power leaves the planet as infrared."
        ),
        caveats=_HUMAN_CAVEATS
        + " The useful fractions are indicative world values, the same in every country.",
    ),
    "human_heat": dict(
        summary="The part of human primary power lost as heat before it does any work.",
        source=_HUMAN_SOURCE,
        formula=f"Waste heat = P − W_u, so useful work and waste heat add up to P in every cell. {_HUMAN_TIME}",
        sign="Positive: heat released.",
        meaning=(
            "About four fifths of human primary power is lost as heat at power stations, engines "
            "and boilers. Power stations show as bright points: a coal plant turns about 60 % of "
            "its fuel into heat at the site."
        ),
        caveats=_HUMAN_CAVEATS,
    ),
    "human_ratio": dict(
        summary="Human primary power compared with the wind's friction near the ground.",
        source=f"Derived: human primary power (see that layer) and {_DAILY.split(',')[0]}: boundary layer dissipation (bld, 145).",
        formula="r_H = P / D_BL",
        sign="A ratio. 1 means humanity's primary power equals the power the wind dissipates near the ground.",
        meaning=(
            "Shows where the technosphere rivals the atmosphere's engine. Over most of the globe "
            "it is far below 1; over large cities and industrial regions it passes 1."
        ),
        caveats=(
            "Two periods meet in Climate mode: present-day human use against the 1991–2020 mean "
            "dissipation of the same calendar month. Today it is the day's human estimate against "
            "the day's dissipation."
        ),
        mask="Where boundary-layer dissipation is below 0.01 W m⁻².",
    ),
}

# How each layer's anomaly is made. The climatology is the layer's formula applied to the
# 1991-2020 ERA5 monthly means: exact for layers linear in their inputs, approximate otherwise.
_ANOM_BASE = (
    "Daily value minus the 1991–2020 mean for the same calendar month, from ERA5 monthly means "
    "(reanalysis-era5-single-levels-monthly-means)."
)
_ANOM_EXACT = f"{_ANOM_BASE} Exact: the layer is linear in its inputs, so the mean of the layer is the layer of the means."
_ANOM_APPROX = (
    f"{_ANOM_BASE} The climatology applies this layer's formula to the monthly-mean inputs. The "
    "formula is nonlinear, so that is an approximation: it differs from the mean of daily values, "
    "most where the inputs vary a lot within a month. Read small anomalies with care."
)
_ANOM_VECTOR = (
    "No anomaly. ERA5 monthly means give the speed of the month's average vector, which is far "
    "below the average of daily speeds where the direction changes (by about 1.8 m/s on average "
    "for the 10 m wind in August 2026), so the difference would show that bias, not the weather."
)
_CLIM_WIND = (
    " In Climate mode the particles show the 1991–2020 mean flow of the frame. The speed of the "
    "mean wind is lower than the typical speed, and the difference is the weather: the "
    "day-to-day swings that the average cancels."
)
_CLIM_FLUX = (
    " In Climate mode the arrows come from the 1991–2020 mean of the divergence of the total "
    "energy flux, which is exact because the flux is linear in it. All frames share one arrow "
    "length reference, so lengths compare across months."
)
_ANOM_HUMAN = (
    "No anomaly. Human use has no 1991–2020 normal to compare with (it grew from about 11 TW "
    "to 19 TW over that time), and a day minus its typical month would only show the "
    "temperature model."
)
_NONLINEAR = ("t_emit", "carnot", "g_max", "j_ratio", "evap_frac")
_VECTOR_IDS = ("wind10", "wind100", "jet250", "flux_e")
_HUMAN_IDS = ("human_q", "human_work", "human_heat", "human_ratio")
_BIO_IDS = ("bio_gpp", "bio_reco", "bio_nee", "bio_eff", "bio_wue")


def _anomaly_text(lid: str) -> str:
    if lid in _BIO_IDS:
        return _BIO_NO_ANOMALY
    if lid in _HUMAN_IDS:
        return _ANOM_HUMAN
    if lid in _VECTOR_IDS:
        return _ANOM_VECTOR + (_CLIM_FLUX if lid == "flux_e" else _CLIM_WIND)
    return _ANOM_APPROX if lid in _NONLINEAR else _ANOM_EXACT


INFO: dict[str, LayerInfo] = {
    lid: LayerInfo(**text, anomaly=_anomaly_text(lid))  # type: ignore[arg-type]
    for lid, text in _TEXT.items()
}

# The ocean overlay (`pipeline.ocean`): not a map layer, so it has its own text.
_SPLIT = f"{AMOC_SPLIT_M:,.0f} m"
OCEAN_INFO = LayerInfo(
    summary="The Atlantic overturning: warm water flowing north near the surface, cold water returning south at depth.",
    source=(
        "Copernicus Marine Service, Global Ocean Physics Analysis and Forecast (GLO12, "
        "GLOBAL_ANALYSISFORECAST_PHY_001_024), daily-mean eastward and northward currents (uo, vo) "
        "on 50 depth levels at 1/12°. A model that assimilates satellite sea level and sea-surface "
        "temperature, sea ice and Argo profiles: satellites see the surface, the model carries it to depth."
    ),
    formula=(
        f"Upper limb 0–{_SPLIT}, deep limb {_SPLIT} to the sea floor. For each limb, U = ∫u dz and "
        "V = ∫v dz (m² s⁻¹, water carried per metre of width) and H, the thickness of water in it. "
        "Averaged onto 0.5° with land as no flow. Particles move at the depth-mean velocity (U, V) / H; "
        "how densely they are drawn follows the transport |(U, V)|. The 26.5° N figures integrate v "
        "across the Atlantic from Florida to Africa at full resolution: the overturning "
        "streamfunction ψ(z) = ∫∫ v dx dz from the surface down to z, and its maximum is the AMOC "
        "strength (1 Sv = 10⁶ m³ s⁻¹). The AMOC panel's latitude–depth section repeats that sum at "
        "every latitude from 40° S to 80° N over the whole Atlantic basin, in 0.5° latitude bins: "
        "ψ(lat, z) is the northward volume transport of the basin above depth z."
    ),
    sign="Directions as on the map: north is up, east is right. Northward transport across 26.5° N is positive.",
    meaning=(
        "The ocean is the engine's second carrier of heat. In the Atlantic, warm upper water flows "
        "north, gives its heat to the air at high latitudes, sinks, and returns south at depth. "
        "That overturning carries about 1 PW of heat north across 26.5° N, part of why northwest "
        f"Europe is mild. The overturning reverses near {_SPLIT} at 26.5° N, which is where the two "
        "limbs are split; RAPID's moorings there measure about 17 Sv."
    ),
    caveats=(
        "The transport includes the wind-driven gyres and eddies, not only the overturning: the "
        "Gulf Stream carries far more than 17 Sv, most of it recirculating within the subtropics. "
        "A single day is dominated by eddies; the 30-day mean shows the pathways. \"Overturning only\" "
        "removes the part of the flow that is the same at every depth (each limb loses its thickness "
        "times the whole column's mean velocity): most of the gyres go, but not the Gulf Stream's own "
        "vertical shear. What is left is smoothed over about 2.5° to take out eddies. The split at a "
        f"fixed {_SPLIT} suits 26.5° N and is approximate elsewhere. Model values, not "
        "observations: compare the 26.5° N figure with RAPID's. GLO12 runs about a day behind real "
        "time; the overlay follows the map's dates. The section's ψ is taken from the surface down, "
        "so it ends at the net transport across the latitude (which should be near zero) and is "
        "not corrected for it; the Gulf of Mexico and Mediterranean are inside the basin mask."
    ),
    mask="Grey: land, water outside the Atlantic, or less water in the limb than it needs (50 m for the upper limb, 200 m for the deep).",
    anomaly="No anomaly: GLO12 covers about the last two years, so there is no 1991–2020 normal.",
)
