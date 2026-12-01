# Proposed features v3 — Engine three: life

Specification for the third round of work on the Earth Heat Engine Map (`twoenginesandanocean`). Read it alongside `CLAUDE.md`, which stays the source of truth for everything this file does not change, and `docs/PROPOSALS-v2.md`, whose working rules carry over. Milestones continue from 27.

## Why

The site maps the two physical engines, the ocean and the technosphere. It has nothing on life. The only place the biosphere appears is the technosphere's source tagging, which calls fossil fuel "the biosphere's stored past output" (`derived.SOURCE_ENGINE`).

That leaves out the part of Kleidon's argument that links thermodynamics to ecology (Kleidon 2024, arXiv:2410.10213):

1. **The biosphere is a third engine.** It turns low-entropy sunlight into chemical free energy (the CH₂O + O₂ disequilibrium), and respiration uses that free energy up again and releases it as heat.
2. **Its power is limited by transport, not by photochemistry.** Photosynthesis needs gas exchange, gas exchange is tied to evaporation, and evaporation is held down by the maximum power of convection. Engine one therefore sets a ceiling on Engine three. At sea the equivalent is mixing, which is mostly driven by the wind, so Engine two sets the ceiling there.
3. **Ecosystems are networks of dissipative structures.** Free energy flows down food webs and is used up at every link (Cushman 2023, *Entropy* 25, 405). Ecological network analysis measures how organised those flows are.
4. **Life moves free energy and carbon around.** Examples are the ocean's biological pump, which sends organic matter into the deep, and animals carrying nutrients.

Adding these makes the title literally true: three engines and an ocean. It also gives the technosphere a counterpart. Humanity runs on about 18.7 TW, of which 16.3 TW comes from the fossil store. Today's land biosphere runs on roughly 150 TW of gross photosynthesis.

## Working rules (in addition to `CLAUDE.md` and PROPOSALS-v2)

- **Formulas.** All formulas live in `pipeline/src/pipeline/derived.py`, under a new section "the biosphere", test-first. The front end only decodes and displays.
- **Signs.** Sign flips happen once, in `pipeline.convert` or the source's own loader. Every biosphere flux is stored positive in the direction its title names.
- **Layer IDs.** New layers get new IDs. **New layers are appended at the end of `LAYERS`**, because the point-chunk field order follows `LAYERS`. Old chunks must stay readable, as they already are for the human layers.
- **Units.** Energy is the site's currency. A layer that cannot honestly be expressed in W m⁻² keeps its own units, says so in its legend, and gets its own `kind`.
- **Constants from papers.** Empirical coefficients (the export ratio, any wet-weight energy density, network-analysis conventions) are copied from the cited paper into `derived.py`, with the reference in a comment and a fixture from that paper. Don't copy them from this proposal.
- **Data sources.** If a dataset ID, variable name or unit differs from what is written here, say so, use the documented fallback, and record it in `docs/DECISIONS.md`.
- **Credentials** live only in GitHub Actions secrets. Jobs that need them run in Actions, not on the laptop.
- **Records.** Record every choice in `docs/DECISIONS.md`. Fold each landed milestone into `CLAUDE.md`: layer catalogue, data sources, storage layout, story mode and URL state.
- **Free tiers.** Stay within them (see **Storage and write budget**).

## Out of scope

- **Biodiversity layers.** This covers species-richness maps and the metabolic-theory residual (richness against e^(−E/kT)). They are backlog, and need a richness dataset chosen first.
- **Landscape configurational entropy.** Boltzmann entropy of land-cover mosaics, after Cushman. Backlog.
- **Bird migration from weather radar** (OPERA vertical profiles) as a particle overlay. Backlog. It would reuse the AMOC density-weighted particles.
- **Terrestrial interaction webs** (GloBI, Web of Life). They are not quantitative flow networks, so they don't fit F19.
- **HANPP** (human appropriation of NPP) as a map layer. Open question; see F22.
- **No change here:** accounts, backend, frameworks and same-day forecasts stay out, as before.

---

## F15 — A new group: Engine three: life

- `GROUPS[6] = "Engine three: life"`.
- `GROUP_BLURBS[6]`: "Life turns sunlight into chemical free energy and spends it again: the third engine, held back by the other two."
- **Menu position:** between Water and Humans. Life runs on water and humanity runs on life, so this order follows the cascade. Group IDs stay as they are; only `MENU` order changes.
- **Plain layers:** `bio_gpp`, `bio_nee`, `ocean_npp`, `ocean_export`.
- **Advanced layers:** `bio_reco`, `bio_eff`, `bio_wue`, `bio_tau`. `mld`, `w_wind` and `co2_flux` belong to The ocean group (group 3), not to this one.
- **Readout.** Add an "Engine three" row. On land it shows biosphere power, respiration and the net. At sea it shows ocean NPP and export.
- **Global strip (F8).** Add "Biosphere power" as ⟨`bio_gpp`⟩ in W m⁻² and TW. Next to it, show human P as a share of it, e.g. "humans ≈ 12 % of it". The Year frame also shows ⟨`ocean_npp`⟩.

---

## F16 — The land biosphere, daily (CAMS)

### Data

- **Source.** CAMS global greenhouse gas forecasts on the Atmosphere Data Store (ADS), `cams-global-greenhouse-gas-forecasts`, through `cdsapi` with the ADS URL. Credentials: `ADSAPI_URL`, `ADSAPI_KEY` (new repo secrets). Accept the dataset licence once on the ADS website.
- **Variables.** Accumulated net ecosystem exchange `aco2nee` (GRIB 228080) and its two parts, gross primary production and ecosystem respiration. ECMWF documents NEE as GPP + Reco. Confirm the short names (expected `aco2gpp`, `aco2rec`). Also confirm whether the mass is CO₂ or carbon, because the factor differs by 44/12. Record both in `docs/DECISIONS.md`.
- **Daily means.** Take the 00 UTC forecast of each day. The day's total is the accumulation at step 24 minus step 0, divided by 86 400 s. The day is the UTC day, as for ERA5.
- **Coverage.** The forecast exists from March 2024, so the whole published window (up to 365 days) can be backfilled. There is no 1991–2020 record (see Modes).
- **Model caveat.** The fluxes come from the IFS land-surface scheme (CTESSEL) with a bias correction. They are not observations, so the info panel says "modelled".
- **Regridding.** Conservative remap from the ADS grid to the site's 0.5° grid, reusing the overlap regridder. Test that the global area-weighted mean is preserved.
- **Schedule.** A new step in the daily job after the ERA5 build, building the same dates. A biosphere failure leaves the date published without these layers, never the reverse.

### Formulas (`derived`, section "the biosphere")

- **Free energy per carbon fixed:** E_C = 478 kJ mol⁻¹ C, the Gibbs energy of glucose (≈ 2 870 kJ mol⁻¹) per carbon atom. That is 39.80 kJ g⁻¹ C. Constant `E_CARBON`.
- **CO₂ mass to carbon mass:** × 12.011 / 44.009 = 0.27292 (only if the fields are CO₂ mass).

| ID | Layer | Formula | Units | Colour | Display | Mask |
|---|---|---|---|---|---|---|
| `bio_gpp` | Biosphere power, GPP | GPP (g C m⁻² s⁻¹) × E_C | W m⁻² | viridis | 0–8 | ocean = masked |
| `bio_reco` | Free energy used up by respiration | Reco × E_C | W m⁻² | magma | 0–8 | ocean = masked |
| `bio_nee` | Charging the chemical battery | CAMS `aco2nee` (decided 2026-12-02; first written as `bio_gpp` − `bio_reco`, which gave −40 TW in November) | W m⁻² | balance, centred on 0 | −3 to 3 | ocean = masked |
| `bio_eff` | Photosynthetic efficiency | `bio_gpp` / `asr_sfc` × 100 | % | viridis | 0–3 | masked where `asr_sfc` < 10 |
| `bio_wue` | Free energy per unit of evaporation | `bio_gpp` / `le` | ratio | viridis | 0–0.1 | masked where `le` < 10 |

- **Encode ranges.** `bio_gpp` and `bio_reco` use 0–15. `bio_nee` uses ±10. Check these against a northern-summer date before fixing them.
- **Kinds.** All five are `kind: "flow"`, except `bio_eff` and `bio_wue`, which are `"ratio"`.
- **`bio_nee` is the land's counterpart of `net_sfc`.** The ocean is the heat battery; the biosphere is a chemical free-energy battery. Use the same colour scale, so the tour can put them side by side.
- **`bio_wue` is Kleidon's transport limit made visible.** The info panel explains that carbon uptake and water loss go through the same stomata, so photosynthesis follows evaporation. In turn, evaporation follows Engine one's maximum power.
- **`bio_eff` info panel.** Note the theoretical maximum of about 4.6 % of total sunlight for C₃ plants and about 6 % for C₄ (Zhu et al. 2008). Note too that real canopies reach a fraction of that, mostly because of the transport limit.

### Modes

- **Today:** the date.
- **Climate:** 12 typical months and a Year frame from the CAMS record, labelled with their own period through `climate_label`, as the human layers are (e.g. "CAMS 2024–2026, typical July"). Each month is averaged over every complete year in the archive; a month with fewer than two years is left out and the legend says so. It is not a 1991–2020 mean, and the legend says that.
- **Today vs normal:** none. The record is too short for a normal.
- **Derived Climate frames** (`bio_eff`, `bio_wue`) apply the formula to the frame's mean inputs. The ERA5 inputs come from the matching months of the same years, not from 1991–2020, so that numerator and denominator cover the same period. This needs ERA5 monthly means for 2024 onward, fetched as a separate request set merged by key.

### Readout scatter (optional, after milestone 29)

A small uPlot scatter in the readout (desktop only) plots `bio_wue` against `j_ratio` for the land cells of the pinned point's 10° box, in the current frame. It asks directly whether land working near maximum power is also where life gets the most free energy per unit of water.

### Tests

- **Fixtures:**
  - 1 g C m⁻² day⁻¹ → 0.4606 W m⁻².
  - 1 × 10⁻⁷ kg CO₂ m⁻² s⁻¹ → 1.086 W m⁻².
  - 10 g C m⁻² day⁻¹ on `asr_sfc` = 200 W m⁻² → `bio_eff` = 2.30 %.
  - The same GPP on `le` = 100 W m⁻² → `bio_wue` = 0.0461.
  - 125 Pg C yr⁻¹ → 157.6 TW, 0.309 W m⁻² over the whole Earth.
- **Signs:** on a July date, mean `bio_gpp` over 40–60° N land is greater than over 40–60° S land. `bio_gpp` ≥ 0 nearly everywhere: report the share of negative cells, don't clip.
- **Accumulation:** step 24 minus step 0 equals the sum of the hourly fluxes on a synthetic file.
- **Validation (fail the biosphere layers for the date, not the date):** world GPP between 60 and 300 TW (`BIO_RANGE_TW`). Record the range actually seen over the window.

---

## F17 — The marine biosphere and what drives it

### Prerequisite

Milestone 23's ocean job has never run against Copernicus Marine. Its first live run, with the checks listed in its decision entry, comes before anything here.

### `ocean_npp` — Ocean biosphere power

- **Source.** Copernicus Marine global biogeochemistry analysis and forecast, `GLOBAL_ANALYSISFORECAST_BGC_001_028`: daily means at 0.25° on 50 depth levels. Variable `nppv`, net primary production in mg C m⁻³ day⁻¹. Expected dataset ID `cmems_mod_glo_bgc-bio_anfc_0.25deg_P1D-m`; confirm it. The product is a rolling window of about two years, which covers the 365-day published window.
- **Subset:** global, 0–300 m, where nearly all production lies. Record the share of the column integral below 200 m on one date, to justify the cut.
- **Formula:** NPP_col = Σ_k `nppv`_k × Δz_k, giving mg C m⁻² day⁻¹. Then × 10⁻³ × E_C / 86 400 gives W m⁻². Layer thicknesses come from the depth-level bounds (`derived.level_thickness`, shared with `limb_transports` if it fits).
- **Display:** 0–1 W m⁻², log scale, cmocean `algae`, exported reversed so low values are dark (as F11 did for `rain`). Land is masked.
- **Climate frames.** Use the multi-year reanalysis `GLOBAL_MULTIYEAR_BGC_001_029` (confirm the ID and its period), monthly means 1993–2020, labelled "1993–2020" through `climate_label`.
- **No anomaly.** The reanalysis and the forecast are different model configurations, so their difference would partly be a model difference. Record this.
- **Fixture:** 500 mg C m⁻² day⁻¹ → 0.2303 W m⁻². 50 Pg C yr⁻¹ → 63.1 TW.
- **Validation:** world ocean NPP 30–100 TW.

### `mld` — Mixed-layer depth

- **Source:** the GLO12 physics product already used by the ocean job, variable `mlotst`, daily 2-D field. Expected dataset `cmems_mod_glo_phy_anfc_0.083deg_P1D-m`; confirm it.
- **Display:** m, log scale, 10–500. Climate frames come from the physics multi-year reanalysis, if it has `mlotst`; otherwise Today only.

### `w_wind` — Wind work on the ocean (indicative)

- **Formula:** P_wind = τ_x u_s + τ_y v_s, in W m⁻² and signed, where τ is the surface stress and u_s, v_s the surface current.
- **Inputs:**
  - **New ERA5 variables:** `ewss` and `nsss` (eastward and northward turbulent surface stress, daily sums, N m⁻² s → ÷ 86 400). Add them to `fetch.VARIABLES` and to a new climatology request set merged by key; don't re-fetch the existing keys.
  - **Surface current:** global `uo`, `vo` at the top level from GLO12. That is a small 2-D subset, separate from the Atlantic full-depth fetch.
- **Display:** balance scale, centred on 0, ±0.05 W m⁻². Label it "indicative". The info panel explains that this is the wind's work on the surface circulation, which feeds mixing and the ocean's kinetic energy.
- **Validation (report, don't fail):** global integral, compared with Wunsch (1998), about 1 TW to the general circulation. Record the actual value.

### The chain

The tour (F23) and the info panels present `w_wind` → `mld` → `ocean_npp` as one chain: Engine two powers the mixing that brings nutrients up, which sets the ceiling on Engine three at sea. The North Atlantic spring bloom in Climate mode is the example.

---

## F18 — The ocean carbon pumps

### Three things kept apart

Every info panel in this feature distinguishes three things:

- **The biological pump.** The marine biosphere sends organic matter, and so free energy, into the deep, and respiration there uses it up. It keeps a vertical gradient in dissolved carbon against mixing. In steady state it causes little net air–sea exchange.
- **The solubility pump.** Cold, dense water takes up CO₂ and sinks. The AMOC's deep limb is its conveyor belt.
- **Net air–sea CO₂ flux.** The observable outcome of both, plus uptake of the CO₂ humans have added (about 2.5–3 Pg C yr⁻¹ today). A flux map is not a map of the biological pump.

### `ocean_export` — Free energy sent to the deep (indicative)

- **Formula:** export = `ocean_npp` × e, where e is an empirical export ratio of sea temperature and productivity. Use Laws et al. (2011) or Dunne et al. (2005), coefficients copied from the paper into `derived.export_ratio`, with a fixture from that paper's own worked values. Record which one.
- **Sea temperature:** ERA5 `skt` over ocean, which is the sea-surface temperature there. No new fetch. Record this choice.
- **Display:** W m⁻², log scale, 0.005–0.3, labelled "indicative". The info panel says published global estimates range from about 5 to 12 Pg C yr⁻¹ (about 6–15 TW), the same order as humanity's 18.7 TW. It also says this flow is the entire energy supply of the deep-sea food web.
- **Modes:** as `ocean_npp`.
- **Acceptance:** the Year frame's global export is between 4 and 15 Pg C yr⁻¹. Record the value.

### `co2_flux` — Ocean taking in or giving off CO₂

- **Source:** Copernicus Marine surface ocean carbon fields, `MULTIOBS_GLO_BIO_CARBON_SURFACE_MYNRT_015_008`: monthly, 0.25°, a neural-network reconstruction from SOCAT, with fluxes from the air–sea pCO₂ difference and Wanninkhof (2014) gas exchange. Variable `fgco2`; confirm its name, units and sign.
- **Units:** g C m⁻² day⁻¹, positive into the ocean. `kind: "carbon"` (new). The legend says "carbon, not energy".
- **Display:** balance scale, centred on 0.
- **Modes:** Climate only in v3. If the record covers 1991–2020 in full, build the frames from 1991–2020 and give the layer a "Today vs normal" of the latest available month. Otherwise use the record's own period through `climate_label`. That makes it the only layer in the group that could have an honest anomaly against the site's baseline. Record what the coverage turned out to be.
- **Validation (report):** the Year-frame global integral, compared with the Global Carbon Budget's ocean sink.

### No new layer for the AMOC carbon link

Tour card 17 (F23) and the `co2_flux` info panel say what the AMOC overlay's deep limb carries. The overlay stays Today-only and off in tour steps (F14).

---

## F19 — Ecological networks: food webs from EcoBase

### What

Mass-balanced food webs from published Ecopath models are drawn as pins at sea. Clicking a pin opens the web as a Sankey of free-energy flows, with network-analysis measures beside it. This is where the second law meets network structure: free energy is used up along every link, and the network measures say how organised the remaining flow is.

### Data

- **Source.** EcoBase (ecobase.ecopath.org) lists about 500 Ecopath models, 233 of them downloadable. Use the model-export web service its published R scripts use, and record the endpoint.
- **Mirror.** EcoBase access has had outages. Mirror each model's export into `state/foodweb/raw/{model_id}.xml` and build from the mirror.
- **Per model:** groups with biomass B, P/B, Q/B, ecotrophic efficiency EE, the unassimilated fraction U, the diet matrix DC, catches, exports, imports, plus metadata (area, location, period, reference).
- **Location.** A pin goes at the model's centroid, with its area if EcoBase gives one. Models with no usable location are reported and left out.
- **Job.** A by-hand workflow `foodweb.yml`, like `human.yml`. It needs no secrets.

### Flows (`derived`, section "food webs")

- **Consumption** of i by j: T_ij = B_j (Q/B)_j DC_ij.
- **Respiration** of i: R_i = Q_i − P_i − U_i Q_i. This is the network's dissipation: free energy leaving as heat.
- **To detritus:** U_i Q_i + P_i (1 − EE_i). Detritus is a node.
- **Exports:** catch plus other export.
- **Energy.** Wet weight → energy with one density factor (kJ g⁻¹ wet weight), copied from a cited source and labelled "indicative". Then t km⁻² yr⁻¹ → W m⁻². At 5 kJ g⁻¹, 1 000 t km⁻² yr⁻¹ ≈ 0.158 W m⁻²; use this as a test of the unit chain only, not as the factor.

### Network measures

Compute these per model. Use log base 2 (bits) and record that convention.

- **Total system throughput** TST = Σ all flows.
- **Development capacity** C = −TST Σ (T_ij/TST) log(T_ij/TST).
- **Ascendency** A = Σ T_ij log(T_ij TST / (T_i. T_.j)).
- **Overhead** Φ = C − A, and **relative ascendency** A/C.
- **Finn cycling index**, from the Leontief inverse.
- **Effective trophic levels** TL_j = 1 + Σ_i DC_ij TL_i, and the transfer efficiency between integer trophic levels (the Lindeman spine), shown against the 10 % rule.

### Tests

- A three-node chain with no cycling: FCI = 0, and A ≤ C.
- A network with a known cycle: FCI > 0.
- Ulanowicz's Cone Spring network, with published TST, A, C and FCI copied from a cited source (e.g. the enaR package's documentation), not from this proposal.
- Respiration of every living group is non-negative for every mirrored model. Report models that fail mass balance and leave them out.

### Storage

- `foodweb/index.json`: one entry per model, with ID, name, location, area, period, reference, TST, A/C, FCI and mean transfer efficiency.
- `foodweb/{model_id}.json`: nodes (name, TL, B), links (source, target, W m⁻²), respiration per node, exports.

### Front end

- **Overlay**, not a layer: "Food webs". Pins coloured by A/C (viridis), sized by TST. Available in every mode, because the models are their own periods. The legend says each model is a published study of its own years.
- **Panel:** `web/src/foodweb.ts` and `web/src/sankey.ts`. Vanilla TypeScript with no new dependency. Columns are integer trophic levels, so no crossing minimisation is needed.
  - Link width is proportional to W m⁻².
  - Respiration flows run to a "Heat" sink on the right.
  - Flows to detritus run to a detritus node at the bottom, with its consumption looping back.
  - Beside the Sankey: the measures and a transfer-efficiency bar per level against 10 %.
  - The reference is shown and linked.
- **URL:** `foodweb=1` (overlay on), `web={model_id}` (panel open).
- **Desktop first**, like the zonal panel.

---

## F20 — Stock and flow: how long the biosphere holds its free energy

### `bio_tau` — Residence time of free energy in living biomass

- **Formula:** τ = biomass energy ÷ NPP power, in years.
- **Biomass:** ESA CCI Biomass, above-ground biomass (Mg ha⁻¹ dry matter), latest version, aggregated to 0.5°. Static. Convert to carbon with a carbon fraction of 0.47, then to energy with E_C. Label it "above-ground only".
- **NPP:** the CAMS Year-frame GPP × a carbon-use efficiency of 0.5 (Waring et al. 1998), labelled "indicative". MODIS annual NPP is the documented upgrade, if an Earthdata secret is added later. Record the choice.
- **Modes:** Climate, Year frame only. Land only.
- **Fixture:** 200 Mg ha⁻¹ → 9.4 kg C m⁻² → 374 MJ m⁻². With NPP of 1 kg C m⁻² yr⁻¹, τ = 9.4 years.

### The pairing with Garrett

`bio_tau` is the biosphere's counterpart of milestone 26's wealth stock: stock ÷ flow, where for humans the flow is P and the stock is accumulated output (P ÷ λ). The readout and info panels use the same wording for both: "a stock built and maintained by a flow of free energy". Build F20 after milestone 26, or with it, so the two share one presentation.

---

## F21 — The Schneider–Kay test: how completely the surface degrades sunlight

### Hypothesis

Schneider and Kay (1994) proposed that more developed ecosystems degrade incoming solar exergy more completely: cooler surfaces, more of the energy into latent heat, less high-quality energy sent back. Their measure is net radiation over incoming sunlight.

### `sk_ratio` — Share of incoming sunlight kept as net radiation

- **Formula:** sk = (`ssr` − `lw_up`) / `ssrd`. Land only, masked where `ssrd` < 50 W m⁻².
- **Data:** add `ssrd` (`surface_solar_radiation_downwards`, daily sum) to `fetch.VARIABLES` and to a climatology request set merged by key. Older dates show "not available yet" until the window fills, unless the backfill fits in two daily runs (as decided for `str`).
- **Display:** 0–1, viridis. Default mode Climate / Year. Anomaly yes (linear inputs, derived formula; say so).
- **Fixture:** `ssrd` 250, `ssr` 200, `lw_up` 60 → 0.56.
- **Acceptance (report, don't fail):** in the Year frame, the area mean over the central Amazon (70–55° W, 10° S–0°) exceeds the area mean over the central Sahara (0–20° E, 20–28° N). Record both values. The info panel presents this as a test of a hypothesis, not a settled result.

---

## F22 — Bridges to the technosphere

- **Global strip.** Human P shown as a share of biosphere power (F15).
- **Source tagging.** The technosphere's `biosphere` engine (biofuel, bioenergy) and its `fossil` engine ("the biosphere's stored past output") link to the Engine three group in their info text and the readout.
- **Buried sunshine.** In the Humans info panel: Dukes (2003) estimated that one year of fossil fuel use corresponds to roughly 400 years of past net primary production. Verify the figure against the paper before publishing; change the wording rather than the number if they differ.
- **HANPP (open question).** A static `human_hanpp` layer from the gridded human appropriation of NPP (Krausmann et al. 2013 or later), if a gridded dataset under an open licence can be found. Default: skip it in v3 and record the search.

---

## F23 — Tour, overview and title

### Tour

Insert a seven-card chapter "Engine three: life" after card 10 (The ocean's share) and before The engine today. That gives 19 cards: the existing cards 11 (The engine today) and 12 (Explore) become 18 and 19. Renumber the files, update `story.ts` tests and the overview's `data-step` links. Each body keeps to the 60–100-word test, and every number is checked against the data.

| # | File | Title | layer | mode / frame | Overlays / panel |
|---|---|---|---|---|---|
| 11 | `11-life.md` | Engine three: life | `bio_gpp` | climate / year | — |
| 12 | `12-transport-limit.md` | Held back by the other engines | `bio_wue` | climate / year | — |
| 13 | `13-chemical-battery.md` | The chemical battery | `bio_nee` | climate / 07 | — |
| 14 | `14-sea-engine.md` | Life at sea | `ocean_npp` | climate / 05 | — |
| 15 | `15-wind-and-bloom.md` | The wind feeds the bloom | `mld` | climate / 03 | — |
| 16 | `16-food-webs.md` | Down the food web | `ocean_npp` | climate / year | foodweb |
| 17 | `17-to-the-deep.md` | Down to the deep | `ocean_export` | climate / year | — |

Card 17's text names the AMOC overlay's deep limb as the solubility pump's conveyor belt and points the reader to it. The overlay itself stays off in tour steps, as F14 decided.

### Overview infographic (F13)

- Add a third engine glyph at the surface, turning sunlight into chemical free energy. It has a dotted line to a "fossil store" box and on to Humans.
- Add `data-part="engine3"` and a fourth highlight chip.
- **New slots from the Year frame's `global` block:** ⟨`bio_gpp`⟩ (TW), ⟨`ocean_npp`⟩ (TW) and global export (TW).
- Each new element opens its tour card. Extend the unit test that checks every element maps to an existing card.

### Title (open question)

Show "Three engines and an ocean" as the site title once milestones 28–31 are live. Keep the repository name and URL. Default: yes.

---

## Storage and write budget

| Item | Estimate | Note |
|---|---|---|
| Daily raster layers added | 10 (`bio_gpp`, `bio_reco`, `bio_nee`, `bio_eff`, `bio_wue`, `ocean_npp`, `mld`, `w_wind`, `ocean_export`, `sk_ratio`) | |
| Fields | about 0.25 MB per layer per date → ≈ 0.9 GB at the full 365-day window (`publish.KEEP_DAYS`) | about 225 MB at today's 90 days |
| Point chunks | about 0.45 MB per layer per date → ≈ 1.6 GB at 365 days | |
| Series | about 0.29 MB per tile per layer at 365 dates → ≈ 1.9 GB | |
| Climate frames, food webs, `co2_flux`, `bio_tau` | < 100 MB | |
| **Total added** | **about 1.1 GB now, about 4.5 GB at 365 days** | Measure after milestone 28 and correct this table |

**Status after milestone 29 (2026-12-01, by arithmetic: the `bio` job has not yet run to completion, so nothing here is measured).** Five of the ten layers exist (`bio_gpp`, `bio_reco`, `bio_nee`, `bio_eff`, `bio_wue`); at 365 days they add 5 × 648 = 3 240 series chunks a day and 648 extra point-chunk writes (the job patches the chunks the ERA5 build wrote), about 117 000 writes a month. The PNG sizes, the series bytes and the point writes are in the job's `wrote {...}` log line; the figures above stay as estimates until it has been read. The Climate frames are 13 frames × 5 layers of PNGs and 13 × 648 point chunks patched, once, plus 2 × 5 × 648 series: about 15 000 writes, one-off, and a few tens of MB in the state folder (`state/bio/clim/`, 33 months of two 0.5° fields).

**The existing data is the bigger problem.** At 90 days the bucket held about 3 GB. Growing to 365 days roughly quadruples that, to about 12 GB, before anything in this proposal is added. That is over R2's 10 GB free tier. Decide this before milestone 28, not as part of it. Options:

- Serve point and series chunks gzip-encoded (about 0.6 of their size, measured 2026-10-19).
- Cap the window for the series and point chunks lower than for the maps.
- Accept a few dollars a month above the free tier.

Record the decision in `docs/DECISIONS.md`.
**Writes.** The series rebuild grows from 27 to 37 layers × 648 tiles ≈ 24 000 objects a day, about 720 000 a month: **close to R2's free tier of 1 million Class A operations a month**, with fields and points on top. By the count in `docs/DECISIONS.md` (2026-12-01) the month is about 663 000 with the five biosphere layers and about 760 000 with all ten v3 layers.

Mitigation, decided with milestone 29:

- (a) Rebuild series only for layers whose data changed.
- (b) Pack several layers per series chunk.
- (c) Leave the advanced ratios (`bio_eff`, `bio_wue`) out of the series and compute their chart from the point chunk's inputs in the pipeline.

Decided 2026-12-01 (provisionally, by arithmetic): none of the three yet; (a) does nothing; apply (c), then (b), only if a month's measured writes pass 800 000.

## Milestones

Continue the numbering from `CLAUDE.md`. Stop and summarise after each, as before.

28. **Biosphere foundations (F15, F16 part 1).**
    - ADS fetcher with the two secrets, accumulation differencing, sign handling and regridding.
    - `E_CARBON` and the conversions in `derived`, test-first.
    - Group 6 and `bio_gpp`, `bio_reco`, `bio_nee` in the daily build.
    - Validation range; backfill the published window (CAMS goes back to March 2024, so the whole window is available).
    - Measure storage and writes, and fix the budget table.
29. **Biosphere derived layers and climate frames (F16 part 2).**
    - `bio_eff` and `bio_wue`.
    - Typical-month frames with `climate_label`, and ERA5 monthly means for 2024 onward.
    - Strip item, readout row and info text.
    - The write mitigation.
30. **Marine foundations (F17).** Prerequisite: milestone 23's first live run.
    - `ocean_npp` from BGC, depth integration test-first.
    - `mld`.
    - Climate frames from the reanalyses.
31. **Wind work and the pumps (F17, F18).**
    - `ewss`, `nsss` and global surface currents; `w_wind`.
    - `ocean_export` with its cited coefficients.
    - `co2_flux` climate frames, and the anomaly if the coverage allows.
32. **Schneider–Kay (F21).** `ssrd` fetch and climatology merge, `sk_ratio`, the Amazon/Sahara report.
33. **Food webs (F19).**
    - `pipeline.foodweb`: mirror, flows and network measures with the Cone Spring fixture.
    - `foodweb.yml`.
    - The overlay, the Sankey panel and URL state.
34. **Stock and flow (F20)**, with or after milestone 26: ESA CCI Biomass, `bio_tau`, shared wording with the wealth stock.
35. **Tour, overview and title (F22, F23).** The new chapter, the renumbered cards, the third engine on the overview, the bridges in the Humans panels, and the title decision.

## Acceptance criteria

- [ ] The Engine three group appears between Water and Humans with its blurb. Every new layer opens in its default mode, with legend, units, period label and info panel.
- [ ] `bio_gpp`, `bio_reco` and `bio_nee` exist for every published date from milestone 28 on. World GPP stays within `BIO_RANGE_TW` on every date, and the range seen is recorded.
- [ ] In July, `bio_gpp` is higher over northern than southern mid-latitude land. In the Year frame, |⟨`bio_nee`⟩| is under 5 % of ⟨`bio_gpp`⟩.
- [ ] The global strip shows biosphere power and human P as a share of it, for every frame and date that has both.
- [ ] `ocean_npp` exists for the published dates and its climate frames. World ocean NPP is 30–100 TW on every date.
- [ ] `ocean_export` in the Year frame is 4–15 Pg C yr⁻¹. `w_wind` and `co2_flux` global values are recorded against Wunsch (1998) and the Global Carbon Budget.
- [ ] Every carbon-pump info panel separates the biological pump, the solubility pump and net flux, and `co2_flux` is labelled as carbon, not energy.
- [ ] The food-web overlay shows every mirrored model with a usable location. Each panel's Sankey balances: inflows equal outflows plus respiration plus exports, within 1 %. The Cone Spring fixture passes.
- [ ] `sk_ratio` exists for the climate frames, and the Amazon/Sahara values are recorded.
- [ ] The tour runs all 19 steps forwards and back. Every card passes the 60–100-word test, and every number was checked. The overview's third engine opens its cards.
- [ ] Storage stays under 10 GB and monthly writes under the free tier, measured and recorded.
- [ ] `CLAUDE.md` and `docs/DECISIONS.md` are updated for every change above.

## Open questions

| Item | Question | Default if not answered |
|---|---|---|
| CAMS units | CO₂ mass or carbon mass; exact short names for GPP and Reco | Confirm on the ADS form at milestone 28 |
| Longer land record | Does the CAMS greenhouse-gas reanalysis (EGG4, 2003–2020) carry GPP and Reco? If so, a 2003–2020 climatology and an anomaly become possible | Check at milestone 29; otherwise typical months from the forecast archive |
| Ocean climatology | Use the BGC multi-year reanalysis (1993–2020) for Climate frames, or typical months of the forecast window? | Reanalysis, labelled 1993–2020, no anomaly |
| Export ratio | Laws et al. (2011) or Dunne et al. (2005)? | Laws (simpler inputs: temperature and NPP) |
| `co2_flux` anomaly | Does the record cover 1991–2020? | Use the record's own period if not |
| Wet-weight energy density | One factor for every group, or per group type (fish, invertebrates, plankton)? | One factor, labelled indicative |
| HANPP | Is there an openly licensed gridded dataset? | Skip in v3 |
| Title | Show "Three engines and an ocean"? | Yes, after milestone 31 |
| Write budget | Which mitigation? | Rebuild changed series only, then measure |
