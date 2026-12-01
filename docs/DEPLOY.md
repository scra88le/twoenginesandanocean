# Deploying the Earth Heat Engine Map

> **Status (2026-10-23):** deployed and verified once end to end. The site is live at
> https://scra88le.github.io/twoenginesandanocean/, reading up to 365 dates (90 at the start, one more a day) from a Cloudflare R2 bucket;
> the Site workflow and one manual Daily build run both passed on GitHub's runners, including the
> live smoke test. **Not yet shown:** the schedule running unattended on its own for days, and the
> keep-alive step doing its job over a real 60-day gap. Provider steps come from their
> documentation; expect small differences in the dashboards.

## How it fits together

```
 GitHub Actions                      object storage (R2 or S3)               visitors
┌────────────────────┐  upload   ┌────────────────────────────┐   GET    ┌──────────────┐
│ daily.yml          │──────────▶│ manifest.json   (no-cache) │◀─────────│ the browser  │
│  pipeline daily    │ manifest  │ fields/ points/ series/    │  (CORS)  │              │
│  (CDS → maps)      │   last    │ clim/ logs/ state/         │          │              │
└────────────────────┘           └────────────────────────────┘          │              │
┌────────────────────┐  deploy   ┌────────────────────────────┐   GET    │              │
│ site.yml           │──────────▶│ static site (Pages)        │◀─────────│              │
│  npm run build     │           │ index.html, JS, CSS, cards │          └──────────────┘
└────────────────────┘           └────────────────────────────┘
```

- **The data and the site are separate.** The site is built once per code change and knows
  only the address of the bucket (`VITE_DATA_URL`). The data changes daily and never touches the
  site's build.
- **A daily run never waits on CDS.** It submits requests, saves their IDs in
  `state/pending.json`, and collects finished ones on a later run. A date is published once all
  three of its requests (single-level means, single-level sums, pressure levels) are in.
- **`manifest.json` is written last,** so until it changes the old site keeps working. A failed
  run leaves yesterday's site exactly as it was. Files of dates that fell out of the 90-day window
  are deleted only after the new manifest is in place.

## One-time setup

### 1. The bucket (Cloudflare R2, the chosen provider)

Done on the Cloudflare dashboard, with your own account (R2 asks for a payment method even
within its free tier; the code works the same with any S3-compatible service).

1. Sign up at cloudflare.com and open **R2 Object Storage**; enable it.
2. **Create bucket** (for example `earth-heat-engine`, automatic location).
3. **Public access.** In the bucket's *Settings*, either connect a **custom domain** (best for
   a real site; the domain must be on Cloudflare) or enable the **`r2.dev` public address**
   (quick to start; Cloudflare rate-limits it and says it is not meant for production). Note the
   address: it is your `DATA_URL`.
4. **CORS.** In the bucket's *Settings → CORS policy*, add (the origin is the site's address
   without a path):

   ```json
   [
     {
       "AllowedOrigins": ["https://scra88le.github.io"],
       "AllowedMethods": ["GET", "HEAD"],
       "AllowedHeaders": ["*"],
       "MaxAgeSeconds": 3600
     }
   ]
   ```

   Without this the page loads but every data request is blocked, which shows as "No data for…"
   and CORS errors in the browser console. Add `http://localhost:5173` while testing locally.
5. **API token.** *R2 → Manage API tokens → Create API token*, permission **Object Read &
   Write**, limited to this one bucket. Copy the **Access Key ID**, the **Secret Access Key**
   and the account's S3 address (`https://<account-id>.r2.cloudflarestorage.com`); the secret is
   shown only once.

### 2. The repository

The repository is `scra88le/twoenginesandanocean` (public), Pages is enabled with GitHub Actions
as its source, and `SITE_URL` is already set to `https://scra88le.github.io/twoenginesandanocean/`.
The rest, once the bucket exists (each `gh secret set` asks for the value, so it never appears in
your shell history or in a chat):

```bash
gh secret set CDSAPI_URL        # https://cds.climate.copernicus.eu/api
gh secret set CDSAPI_KEY        # your CDS personal access token
gh secret set AWS_ACCESS_KEY_ID
gh secret set AWS_SECRET_ACCESS_KEY
gh secret set COPERNICUSMARINE_SERVICE_USERNAME   # the ocean overlay; optional
gh secret set COPERNICUSMARINE_SERVICE_PASSWORD
gh secret set ADSAPI_URL        # https://ads.atmosphere.copernicus.eu/api; the biosphere layers, optional
gh secret set ADSAPI_KEY        # your ADS personal access token (a separate account from the CDS)
gh variable set STORE_URL        --body "s3://earth-heat-engine"
gh variable set S3_ENDPOINT_URL  --body "https://<account-id>.r2.cloudflarestorage.com"
gh variable set DATA_URL         --body "https://<the bucket's public address>"
```

| Name | Kind | Value |
| --- | --- | --- |
| `CDSAPI_URL` | secret | `https://cds.climate.copernicus.eu/api` |
| `CDSAPI_KEY` | secret | your CDS personal access token (the licences for both ERA5 daily-statistics datasets must already be accepted on the CDS website) |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | secrets | the R2 API token's key pair |
| `COPERNICUSMARINE_SERVICE_USERNAME`, `_PASSWORD` | secrets | a free Copernicus Marine account (register at https://data.marine.copernicus.eu). Optional: without them the daily run's `ocean` job is skipped with a notice and the site works without the ocean overlay |
| `ADSAPI_URL`, `ADSAPI_KEY` | secrets | `https://ads.atmosphere.copernicus.eu/api` and the personal access token on your Atmosphere Data Store profile page (the ADS is a separate site and account from the CDS). Accept the licence of "CAMS global greenhouse gas forecasts" once, on its Download tab. Optional: without them the daily run's `bio` job is skipped with a notice and the site works without the biosphere layers |
| `BIO_MASS_BASIS` | variable | optional: `co2` (the default) or `carbon`, whether CAMS's fluxes are CO₂ mass or carbon mass. Set it only if a run's log says world GPP is out of range and reading the other way would fit |
| `STORE_URL` | variable | `s3://<bucket>` (optionally `s3://<bucket>/<prefix>`) |
| `S3_ENDPOINT_URL` | variable | `https://<account-id>.r2.cloudflarestorage.com` (AWS S3: leave empty) |
| `DATA_URL` | variable | the bucket's **public** address, no trailing slash |
| `SITE_URL` | variable | already set; the smoke test runs against it after each deploy and daily build |

### 3. Seed the data

The daily job only attempts the last 10 days, so the first 90 come from your machine:

```bash
export CDSAPI_URL=... CDSAPI_KEY=...                       # or ~/.cdsapirc
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_ENDPOINT_URL=... AWS_DEFAULT_REGION=auto
pip install -e "./pipeline[deploy]"

python -m pipeline.cli backfill --days 90 --out ./out --wait   # hours: the CDS queue
python -m pipeline.cli climatology --out ./out --wait          # about 6 GB of monthly files
python -m pipeline.cli rebuild --out ./out                     # adds anomaly maps to the dates
python -m pipeline.cli upload --store s3://<bucket> --out ./out
```

`upload` skips whatever the bucket already has, so it can be repeated and resumed. The full data
root for 90 dates is 3.4 GB in 88 420 objects.

The ocean overlay needs 119 days of Copernicus Marine currents for its first full window (the 90
dates and the 29 days before the oldest), about 0.5 GB and 1–2 minutes each to download. The
daily job fetches 15 a run, so it fills in over about eight days by itself, newest dates first.
To do it in one go, from your machine (after the ERA5 data is in the bucket):

```bash
export COPERNICUSMARINE_SERVICE_USERNAME=... COPERNICUSMARINE_SERVICE_PASSWORD=...
pip install -e "./pipeline[deploy,ocean]"
python -m pipeline.cli ocean --store s3://<bucket> --max-fetch 120   # 2-4 hours
```

or run **Actions → Daily build** with `ocean_days` set to 60 twice.

### 4. First deploy

1. **Actions → Site → Run workflow.** It builds with `DATA_URL`, publishes to Pages and runs the
   smoke test against the result.
2. **Actions → Daily build → Run workflow.** Check the log: it should download the state, find
   nothing to build (or build the newest date) and finish green.
3. Open the site. Click a point and check that the readout and chart appear.

## Day to day

- **It runs by itself** at 07:23 UTC. A failed run (a CDS outage, a date that failed validation)
  shows red and GitHub emails the repository's watchers. The previous day's site stays up.
- **A date that fails validation** is skipped and logged (`logs/global_means.csv` has a `failed`
  row and the problems) and the run is marked failed; other dates still publish.
- **Run by hand:** Actions → Daily build → Run workflow; the `days` input widens the window if
  you were away, and `ocean_days` lets the ocean job download more than 15 days.
- **The ocean overlay** is a second job in the same workflow, after the ERA5 build and never at the
  same time (both write the manifest). It runs even when the build failed, and a day it cannot
  download is logged as an error, retried the next run, and does not stop the other dates.
- **The biosphere layers** (`bio_gpp`, `bio_reco`, `bio_nee`, `bio_eff`, `bio_wue`, milestones 28–29)
  are a third job, after the ocean job and never alongside it. The ADS takes **one queued request at a
  time** (two together were both rejected: "Maximum number queued requests for this dataset has
  been reached", read with the Check sources workflow's `inspect_cams` input, 2026-12-01), and a
  request runs for under a minute but waits in the ADS's shared queue: 5 minutes, 3 h 44 minutes
  and over 90 minutes in the three requests of 2026-12-01. So the job submits one request (30 days,
  newest first), waits for it for at most 25 minutes on the schedule (`--wait-minutes`; the Daily
  build's `bio_wait` input sets it by hand, at most 120, but a long wait is a gamble: one of 90
  minutes found nothing), and a request still queued then is kept in `state/bio/pending.json` for
  the next run, which collects it and submits the next. The daily job asks only for the days of the
  month that is still going; **the days of complete months come from the Biosphere climate frames
  workflow** (below), which saves them while it reduces its downloads, so that is the backfill of
  the window: run it first. Each day's 0.5° fluxes (production, respiration and the net exchange `bio_nee` is) are
  saved in `state/bio/v2/{date}.npz`; `state/bio/patched.json` marks the dates built with the
  current definition of the layers. Then it patches up to `bio_days` (15) published dates that lack a layer
  they could have, newest first, from the saved day and the date's own published `asr_sfc` and
  `lh` (for the two ratios). Patching is 15 dates a run, so a date waits for its day to be
  saved and for its turn. A request the
  ADS rejects for any other reason logs the ADS's words, halves the days per request
  (`state/bio/history.json`) and is not sent a third time; delete that file in the store to try
  again. A date whose world GPP is outside 60–300 TW is left without the layers and the run goes
  red, with the number and a hint (`SOURCE_SIGN` for a non-positive total, `BIO_MASS_BASIS` when
  the other reading would fit). `python -m pipeline.cli bio --store ... --rebuild --force
  [--basis carbon]` rebuilds every date from the saved days with no download.
- **The biosphere's Climate frames** (milestone 29) are a one-off: Actions → Biosphere climate frames
  → Run workflow, **and again until its log ends "frames are up to date"**. It needs the ADS and CDS
  secrets and the climatology already published (and the human layers, for the humans' share in the
  strip). CAMS goes in spans of up to six calendar months a request (the record of 32 months is six
  requests; the ADS takes one queued request at a time and its queue, from minutes to hours, is what
  takes the time), the run waits up to `wait_minutes` for the one it submitted, and the same download
  also gives the published dates' days, which the daily layers are then patched from. ERA5 `ssr` and
  `slhf` for the same months go to the CDS, which can queue for hours, so the run does not wait for
  them: it remembers their request IDs in the store and collects them on the next run. A request
  the ADS rejects for any reason but its queue limit halves the span (`--span-months` sets the
  start, 6); a month that comes back short of days is asked for again and then given up. When both cover every
  complete month the run builds the 13 frames and publishes them, manifest last. A new complete
  month makes the next run rebuild them; after a new `climatology` run, use `force`.
- **The human layers** (the technosphere, milestones 24–25) come from grids kept in the store
  (`state/human/`): `human_YEAR.nc` (the energy year's components and monthly frames, ~5 MB)
  and `t_normal.nc` (the 1991–2020 monthly skin temperature). The daily job downloads them and
  gives each new date `human_q`, `human_work`, `human_heat` and `human_ratio`; a date whose human
  layers fail their check (world primary power outside 12–25 TW) still publishes without them.
  Without the grids the daily job simply builds no human layers. Once a year, after the Energy
  Institute's Statistical Review reaches Our World in Data (about July):
  1. Actions → Technosphere grids → Run workflow (leave the year empty for the latest complete
     one). It downloads EDGAR's monthly sector zips (several GB, one at a time, reduced to 0.5°
     as they arrive), builds the grids and puts them in the store. Its summary JSON is attached
     to the run: check `edgar_year`, `factor_years`, `default_shares` (should be empty for the
     ~80 countries with a fuel breakdown) and `primary_tw` (about 18–19 TW).
  2. Actions → Technosphere layers → Run workflow (`force` redoes dates that already have the
     layers, after the grids were rebuilt). The runner pulls what it needs from the store (the
     manifest, each date's `diss_bl` map and point chunks from 2026-07-28, the climate index
     and frames; about 1.3 GB), adds the human layers to every date that lacks them and to the
     13 climate frames, writes `t_normal.nc` from the climate point chunks into the store, and
     publishes only the files that changed, manifest last. It shares the daily build's
     concurrency group, so the two never write the manifest together. No secrets leave GitHub.
     The same on a computer with the data root: `python -m pipeline.cli human --out ./out
     --store s3://BUCKET`, then `upload`; or `human --sync` with no data root at all.
  `human-static --fetch` on the laptop does step 1 locally instead (it needs about 5 GB free
  while a zip is being read).
- **Change what a date contains** (a new layer, a different encoding): `rebuild` re-runs every
  published date from the cached tidy files in `./work` and `upload` publishes the result.
  Dates whose tidy file has expired need `backfill` again.
- **Roll back a bad publish:** keep a copy of `manifest.json` (turn on bucket versioning, or
  download it now and then). Re-uploading the previous manifest makes the site list the previous
  dates again. Each publish deletes the files of dates beyond the 365-day window, so the oldest
  date in the old manifest may be gone and show "No data"; everything else is still there. The
  series files are self-describing, so they stay correct either way.
- **Cloudflare Pages instead of GitHub Pages:** skip `site.yml`'s `deploy` and `smoke` jobs and
  add `npx wrangler pages deploy web/dist --project-name <name>` after the build, with
  `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` secrets. The CORS origin is then your
  `*.pages.dev` or custom domain.

### Checking what a dataset is called

Actions → Check sources → Run workflow asks the public catalogues (CDS, ADS, Copernicus Marine) and EcoBase for the dataset IDs, variable names and units that docs/PROPOSALS-v3.md says to confirm, and prints the answers in the run's summary. It needs no secrets. Tick `probe_era5` to also make one real request for `ssrd`, `ewss` and `nsss` (it can queue for hours): do that before milestone 31 starts fetching them daily, because a name the CDS rejects would fail the daily job's whole sums request. Put what it finds in `docs/DECISIONS.md`.

## Costs and limits

- **Storage:** the window is 365 days (`publish.KEEP_DAYS`), reached by one new date a day from the
  90 that were backfilled; nothing older is fetched. The bucket grows about 37 MB a day (maps 10 MB,
  points 16 MB, series 11 MB) and passes R2's 10 GB free tier at about 260 dates, around April 2027.
  Lower `KEEP_DAYS` (and `TIDY_KEEP_DAYS`) before then, or accept R2's price beyond 10 GB
  (USD 0.015 per GB-month). At 90 days it was 3.4 GB: maps 0.9 GB, point chunks 1.4 GB, series 1.0 GB,
  climatology 0.2 GB. The ocean overlay adds about 0.15 GB: eight PNGs of 50–100 kB per date
  (`ocean/`) and one 0.7 MB file per day of state (`state/ocean/`, 120 days). R2's free tier is 10 GB.
- **Compression:** since 2026-11-29 new point and series chunks go up gzip-compressed (about 0.6 of their size). The chunks already in the bucket stay plain until Actions → Compress stored chunks → Run workflow is run once (about 100 000 writes, safe to repeat; it waits for the daily build, which writes the same series). Check the bucket's size afterwards.
- **Writes:** a daily run uploads about 15 000 objects (the rebuilt series plus a day's maps and
  points), about 450 000 a month. R2's free tier is 1 million write operations a month.
- **Runner time:** the run downloads about 425 MB of state (about 2 000 files; measured against
  a local folder: 3 s), builds each new date (about 15 s), and uploads about 15 000 objects.
  My estimate is 10–20 minutes on a runner; it has not been measured there. Public repositories have no Actions minute limit; private ones have
  2 000 free minutes a month.
- **Cron shutdown:** GitHub disables scheduled workflows after 60 days with no repository
  activity. The daily workflow's last step calls the "enable workflow" API, which resets that
  clock; if it ever fails (check the log), a monthly empty commit does the same. This has not been
  verified against a real 60-day gap. Check that the schedule is still on during monthly
  maintenance (Actions → Daily build shows the last scheduled run).

## What watches it

- **The daily run's exit code** (red on any failure, including a failed validation).
- **The smoke test** (`web/e2e-live`, `npm run smoke` with `SITE_URL` set): the site loads, the
  manifest is no more than 14 days old (`MAX_AGE_DAYS`), the map drew pixels, a click shows the
  readout and chart (so the bucket's CORS is right), no request failed, and the manifest is not
  cached for long. It runs after each daily build and each site deploy.
- **The validation log** `logs/global_means.csv`: one row per date with the global means that
  the validator checks.

## When something goes wrong

| Symptom | Likely cause |
| --- | --- |
| The page loads but shows "No data for…" and console CORS errors | The bucket's CORS rule is missing or has the wrong origin |
| `Not set: …` at the top of a daily run | A secret or variable from the table above is missing |
| `401 Unauthorized` in a daily run | The CDS key is wrong or expired (it is checked first, before anything is changed) |
| `403` from CDS naming a licence | The ERA5 daily-statistics licences are not accepted on the CDS website |
| `Number queued requests for this dataset is temporarily limited` | CDS's per-user queue limit; the job keeps two requests per dataset and retries on the next run |
| The newest date is days behind | CDS is slow (requests can sit for hours); the smoke test starts failing after 14 days |
| A date is missing from the map | It failed validation: see its row in `logs/global_means.csv` |
| `Ocean overlay skipped` notice | The Copernicus Marine secrets are not set |
| `Copernicus Marine credentials are missing or not valid` | The account's username or password is wrong (checked before anything is downloaded or changed) |
| `ocean <date> not fetched` errors | Copernicus Marine was down or slow; the day is retried on the next run |
| The site 404s on its own files | `DATA_URL` or Pages' source setting is wrong; the build is relative, so any path works |

## Security

- The CDS key, the Copernicus Marine account and the storage credentials are repository secrets
  and are only handed to the daily job (the Copernicus Marine account to its `ocean` job only);
  nothing prints them. Scope the storage credential to the one bucket.
- The site is static and has no accounts or backend. The only requests it makes are for files in
  the bucket and its own assets.
