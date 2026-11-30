# Development plan v3 — Engine three: life

How to build `docs/PROPOSALS-v3.md` (milestones 28–35). Read it alongside that proposal and `CLAUDE.md`. Where this plan and the proposal disagree, the proposal wins until the change is recorded in `docs/DECISIONS.md`.

## Where things stand

These earlier items are still open, and several v3 milestones depend on them:

| Open item | What depends on it |
|---|---|
| **M23 ocean job** has never run against Copernicus Marine | Hard prerequisite for M30 and M31 |
| **M24/25 human layers**: the EDGAR grids run and `human-publish` haven't happened | The strip's "humans ≈ 12 % of biosphere power" (F15/F22) |
| **M26 wealth stock** isn't started | M34 (`bio_tau`) is meant to share its wording |
| **Storage**: the window grows to 365 days, about 37 MB a day | Passes R2's 10 GB free tier around April 2027 with no v3 layers at all |

## Phase 0: groundwork before M28 (do this first)

1. **Storage and write budget (decide and build).** The proposal asks for this decision before M28, and it's the biggest risk. Recommended:
   - Serve point and series chunks gzip-encoded (`Content-Encoding` on upload in `deploy.py`), which cuts them to about 0.6 of their size.
   - **Don't write tiles that are masked everywhere.** Land-only layers (`bio_*`, `sk_ratio`) are fully masked over all-ocean tiles, and ocean layers over all-land tiles. The manifest lists the skipped tiles per layer, and the front end treats them as masked. This saves storage and writes together.
   - Measure after M28, then choose between capping the point/series window and paying a few dollars a month.
2. **ERA5 inputs: `ewss`, `nsss` and `ssrd`.** *Corrected 2026-11-30.* This item first said to add them to the daily fetch now, so data would accrue while M28–M31 are built. That was wrong: the daily runner keeps no tidy files, so a field no layer consumes at build time is fetched and thrown away. They are named in `fetch.V3_VARIABLES` and joined to the daily fetch in the milestone whose layers use them (M31, M32), with the published dates backfilled then.
   - Done now: the conversions, and one new `climatology.Part` holding these three variables for 1991–2020 (a separate request set, merged by key). The `ssr`, `slhf`, `sshf` and `str` monthly means for 2024 onward (M29's derived frames) are left to M29.
3. **Allow more than one old point-chunk layout.** `points.py` only knows one legacy layout (`POINT_FIELDS` / `LEGACY_POINT_FIELDS`), and v3 adds 10 or more layers to the end. Change it to an ordered tuple of past layouts (27 fields, 29 fields, then the v3 lengths), matched by the chunk's length, in both `points.py` and the front end's `pointCodes`.
4. **Scaffolding:**
   - Group 6 in `GROUPS`/`GROUP_BLURBS`, placed between Water and Humans in `MENU`.
   - `kind: "carbon"`, with legend support.
   - An empty "the biosphere" section in `derived.py`.
5. **Credentials:** add the `ADSAPI_URL`/`ADSAPI_KEY` secrets and accept the CAMS licence on the ADS website. Set the Copernicus Marine secrets and **run the M23 ocean job live**, with the checks in its decision entry.
6. **Data check script.** One script, run in Actions, that writes its findings to `docs/DECISIONS.md` before any loader is built. It confirms:
   - **CAMS:** the GPP and respiration short names, whether masses are CO₂ or carbon, the native grid, and that the archive really starts in March 2024.
   - **EGG4:** whether it carries GPP and respiration.
   - **Marine datasets:** the dataset IDs for BGC `nppv`, GLO12 `mlotst` and MULTIOBS `fgco2`, and how far back `fgco2` goes.
   - **Biomass:** whether ESA CCI Biomass offers an aggregated (10–25 km) version.
   - **EcoBase:** that its endpoint answers from the Actions runners.

## Phase 1: the land biosphere (critical path)

**M28: biosphere foundations.** Size: L.

- Test-first in `derived`: `E_CARBON`, the CO₂-to-carbon factor, and all five F16 fixtures.
- A new `pipeline.bio` module, modelled on `pipeline.ocean`:
  - ADS fetch of the 00 UTC run (step 24 minus step 0, divided by 86 400 s). Test it against summed hourly fluxes on a synthetic file.
  - Regrid with `ocean.regridder`, the general overlap regridder. `convert.regrid_half_degree` is hard-wired to ERA5's 0.25° grid, so it can't be reused.
  - Save the 0.5° days to `state/bio/{date}.npz`.
- **Recommended: run it as its own job in `daily.yml` after `build`**, like the ocean job, in the same concurrency group. That keeps "a biosphere failure never blocks the date" structural. It patches the layers and point chunks of published dates, as `human --sync` does.
- `bio_gpp`, `bio_reco` and `bio_nee`, appended to `LAYERS`, with `BIO_RANGE_TW` validation. Check the encode ranges on a July date.
- Backfill the published window (about 120 dates by then).
- **Exit:** the July north/south sign test, the share of negative cells reported, and storage and writes measured with the budget table corrected.

**M29: derived layers and Climate frames.** Size: M–L.

- `bio_eff` and `bio_wue`. If they run in the separate job, take `asr_sfc`/`le` from the published PNGs; decoding error is far below the mask thresholds.
- A one-off `bio-climatology` command that fetches CAMS from March 2024 by month, reduces it to per-month sums and deletes the downloads, following the `climatology.py` pattern. Every calendar month already has at least 2 years in the archive.
- The derived frames use the 2024+ ERA5 Part from Phase 0.
- The strip item, the readout's "Engine three" row and the info text.
- Optional: the `bio_wue` against `j_ratio` scatter.
- The write mitigation (see **Problems in the proposal**, point 1).

## Phase 2: the marine biosphere (gated on M23's live run)

**M30: `ocean_npp` and `mld`.** Size: L.

- Depth integration test-first, with a shared `derived.level_thickness`. Fetch BGC at 0–300 m and record the share of production below 200 m.
- `mlotst` comes as a daily 2-D field from GLO12.
- **Risk:** Climate frames from the 1993–2020 BGC reanalysis are a large download (global, 0–300 m, 336 months). Reduce each piece as it arrives and make the job resumable over several runs. Size it in the Phase 0 check before choosing between the reanalysis and typical months of the forecast window.

**M31: wind work and the pumps.** Size: M.

- `w_wind` from the ERA5 stresses (already accruing since Phase 0) and a global top-level `uo`/`vo` subset. Report the result against Wunsch's ~1 TW.
- `ocean_export` using Laws (2011) as the default ratio, with coefficients and a fixture taken from the paper itself.
- `co2_flux` Climate frames, plus an anomaly if the record covers 1991–2020.

## Phase 3: independent tracks (run in parallel)

- **M32 Schneider–Kay.** Size: S. Small once `ssrd` and its climatology Part are in from Phase 0, so it could come straight after M29.
- **M33 food webs.** Size: L. Needs no secrets, no gridded data and has no dependency on M28–M31, so it fits while queues are slow.
  - Order: mirror the models to `state/foodweb/raw/`, compute the flows, then the network measures. Build Cone Spring (published values copied from the enaR docs) and the chain and cycle fixtures before running real models.
  - **Hardest part:** the Lindeman spine and transfer efficiencies need fractional trophic levels split across integer levels. Budget time for it.
  - Front end: `foodweb.ts`, a vanilla `sankey.ts`, the overlay pins and URL state.
- **M34 stock and flow.** Size: M. Only after M26, or together with it.

## Phase 4: M35 tour, overview and title. Size: M.

- Seven new cards; cards 11–12 become 18–19; update the `story.ts` tests and the overview's `data-step` links.
- Renumbering breaks existing `?tour=11/12` links.
- Check every number against the data, add the third engine glyph and chip, write the Humans "bridges" text, and verify the Dukes figure.
- Title change after M31, as the proposal defaults.

## Problems in the proposal

1. **Write mitigation (a) does almost nothing day to day.** Every daily layer gains a date and drops one each day, so every series chunk changes every day anyway. Skipping fully masked tiles (Phase 0) and option (c) (leaving `bio_eff`/`bio_wue` out of the series) are the options that actually cut writes.
2. **The daily job's state download grows too.** Series are rebuilt from every published map: about 425 MB today, roughly 2.9 GB at 365 days × 37 layers. Consider extending yesterday's series chunks by one day instead of rebuilding them from all the maps.
3. **"Reuse the overlap regridder"** should point to `ocean.regridder`, not the ERA5 stencil regridder in `convert.py`.
4. The "Writes" row in the budget table has slipped below the paragraph and no longer renders as part of the table.

## Decisions needed

| Item | Question | Recommended |
|---|---|---|
| Storage | Gzip plus skipping fully masked tiles, or cap the point/series window now? | Gzip and skip masked tiles, then measure |
| Biosphere build | A separate job like the ocean job, or a step inside the daily build (as the proposal says)? | Separate job |
| Food webs | Start M33 alongside Phase 1? | Yes |
