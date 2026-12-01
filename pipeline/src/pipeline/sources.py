"""Probe the public catalogues of the datasets proposal v3 builds on, and report what is there.

PROPOSALS-v3 names dataset IDs, variables and units it has not been able to check ("confirm
the short names", "confirm the ID"). This asks the catalogues, so the answers go into
`docs/DECISIONS.md` before any loader is written against a guess. It needs no credentials
(the catalogues are public) except the optional ERA5 probe, which makes one real request.

Every check is independent and reports instead of raising: a catalogue that is down, or whose
JSON has a shape this did not expect, is a line in the report, not a failed run. The parsing
is deliberately loose (it looks for names anywhere in the JSON), because it was written
without being able to reach these services. Read the report as leads to confirm, not as proof.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .fetch import V3_VARIABLES

CDS = "https://cds.climate.copernicus.eu/api/catalogue/v1/collections/"
ADS = "https://ads.atmosphere.copernicus.eu/api/catalogue/v1/collections/"
USER_AGENT = "earth-heat-engine-source-checks"

# The ERA5 inputs v3 will need (key -> CDS name), checked in the daily-statistics and the
# monthly-means datasets.
V3_ERA5 = {key: v.cds_name for key, v in V3_VARIABLES.items()}
ERA5_DATASETS = (
    "derived-era5-single-levels-daily-statistics",
    "reanalysis-era5-single-levels-monthly-means",
)
CAMS_FORECASTS = "cams-global-greenhouse-gas-forecasts"
CAMS_EGG4 = "cams-global-ghg-reanalysis-egg4"
# The first run showed `satellite-biomass` is not a CDS dataset ID, so the biomass source is
# found by searching the catalogue, not by guessing an ID.
CDS_SEARCH = "https://cds.climate.copernicus.eu/api/catalogue/v1/collections?q="
# Description sentences worth quoting: units, and what the land fluxes are a mass of.
SNIPPET_NEEDLES = ("carbon dioxide", "kg m", "units", "gross primary", "net ecosystem", "flux")
# Copernicus Marine text searches. The first run found no product for the fgco2 ID PROPOSALS-v3
# gives (`..._MYNRT_015_008`), so the carbon products are listed by searching.
MARINE_SEARCH = ("CARBON_SURFACE",)
FLUX_NEEDLES = ("gross_primary", "respiration", "net_ecosystem", "aco2", "gpp")
# Copernicus Marine products, and the variables each is expected to carry.
MARINE = (
    ("GLOBAL_ANALYSISFORECAST_BGC_001_028", ("nppv",)),
    ("GLOBAL_MULTIYEAR_BGC_001_029", ("nppv",)),
    ("GLOBAL_ANALYSISFORECAST_PHY_001_024", ("mlotst", "uo", "vo")),
    ("GLOBAL_MULTIYEAR_PHY_001_030", ("mlotst",)),
    # PROPOSALS-v3 says `..._GLO_BIO_CARBON_...`, which is not in the catalogue; the search of
    # 2026-11-30 found it as `..._GLO_BGC_CARBON_...`.
    ("MULTIOBS_GLO_BGC_CARBON_SURFACE_MYNRT_015_008", ("fgco2",)),
)
ECOBASE_URLS = ("http://ecobase.ecopath.org/", "https://ecobase.ecopath.org/")
# ESA CCI Biomass is not on the CDS (the search found nothing); I recall CEDA distributes it.
CEDA_URLS = (
    "https://data.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/",
    "https://catalogue.ceda.ac.uk/",
)

Fetch = Callable[[str], Any]  # url -> parsed JSON; raises on any failure
Check = tuple[str, Callable[[Fetch], list[str]]]


# ---- the network, kept out of the checks so tests can replace it ------------------------


def get_json(url: str, timeout: float = 60) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URLs
        return json.load(response)


def http_probe(url: str, timeout: float = 30) -> tuple[int, str]:
    """(status, final URL) of a GET. An HTTP error status still means the host answered."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.geturl()
    except urllib.error.HTTPError as e:
        return e.code, url


def marine_search() -> Callable[[str], Any] | None:
    """Copernicus Marine's catalogue search by text, or None when the toolbox isn't installed."""
    try:
        import copernicusmarine
    except ImportError:
        return None
    return lambda text: copernicusmarine.describe(contains=[text])


def marine_describe() -> Callable[[str], Any] | None:
    """Copernicus Marine's catalogue lookup, or None when the toolbox isn't installed."""
    try:
        import copernicusmarine
    except ImportError:
        return None
    return lambda product: copernicusmarine.describe(product_id=product)


# ---- reading loosely shaped JSON ---------------------------------------------------------


def strings_in(obj: Any) -> Iterator[str]:
    """Every string anywhere in a JSON value."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings_in(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings_in(v)


def matching(obj: Any, *needles: str) -> list[str]:
    """The distinct strings in `obj` containing any needle (case-insensitive), sorted."""
    low = [n.lower() for n in needles]
    return sorted({s for s in strings_in(obj) if any(n in s.lower() for n in low)})


def _walk_dicts(obj: Any) -> Iterator[dict]:
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk_dicts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_dicts(v)


def _when(value: Any) -> str:
    """A catalogue time bound: epoch milliseconds become a date, anything else is shown as is."""
    if isinstance(value, (int, float)) and value > 1e11:
        return datetime.fromtimestamp(value / 1000, UTC).date().isoformat()
    return str(value)


# ---- the checks --------------------------------------------------------------------------


def check_era5_variables(fetch: Fetch) -> list[str]:
    lines = []
    for dataset in ERA5_DATASETS:
        have = set(strings_in(fetch(f"{CDS}{dataset}/form.json")))
        for name in V3_ERA5.values():
            state = "listed" if name in have else "**NOT listed**"
            lines.append(f"- `{dataset}`: `{name}` {state}")
    lines.append(
        "- Listed in the form is not proof that `daily_sum` works for it: run with the ERA5 probe."
    )
    return lines


def _snippets(meta: Any, limit: int = 6) -> list[str]:
    """Sentences of a catalogue description that mention units or the land fluxes."""
    text = meta.get("description") if isinstance(meta, dict) else None
    if not isinstance(text, str):
        return []
    text = re.sub(r"<[^>]+>", " ", text)
    sentences = (" ".join(x.split()) for x in re.split(r"(?<=[.!?])\s+|\n+", text))
    keep = [x[:240] for x in sentences if any(n in x.lower() for n in SNIPPET_NEEDLES)]
    return keep[:limit]


def _flux_names(fetch: Fetch, base: str, dataset: str) -> list[str]:
    meta = fetch(f"{base}{dataset}")
    form = fetch(f"{base}{dataset}/form.json")
    temporal = (meta.get("extent") or {}).get("temporal") if isinstance(meta, dict) else None
    names = matching(form, *FLUX_NEEDLES)
    return [
        f"- title: {meta.get('title') if isinstance(meta, dict) else '?'}",
        f"- temporal extent: {json.dumps(temporal)}",
        f"- variables that look like land fluxes: {', '.join(f'`{n}`' for n in names) or 'none'}",
        *(f'- from the description: "{x}"' for x in _snippets(meta)),
        "- CO2 mass or carbon mass is in the dataset's documentation page, not in the form:"
        " read the variable's description there.",
    ]


def check_cams(fetch: Fetch) -> list[str]:
    return _flux_names(fetch, ADS, CAMS_FORECASTS)


def check_egg4(fetch: Fetch) -> list[str]:
    return _flux_names(fetch, ADS, CAMS_EGG4)


def check_biomass(fetch: Fetch) -> list[str]:
    """Find biomass datasets by searching the CDS catalogue (a guessed ID 404ed). Says how many
    datasets the search returned, so an empty answer is told from one that was not understood."""
    seen: dict[str, str] = {}
    for d in _walk_dicts(fetch(CDS_SEARCH + "biomass")):
        ident, title = d.get("id"), d.get("title")
        if isinstance(ident, str) and isinstance(title, str):
            seen.setdefault(ident, title)
    found = {i: t for i, t in seen.items() if "biomass" in (i + t).lower()}
    if found:
        return [
            *(f"- `{ident}`: {title}" for ident, title in list(found.items())[:15]),
            "- Whether a 10-25 km aggregate exists, or only the 100 m maps: see the dataset page.",
        ]
    titles = ", ".join(f"'{t}'" for t in list(seen.values())[:5])
    lines = [f"- no dataset matching 'biomass': the search returned {len(seen)} datasets {titles}"]
    if not seen:
        lines.append(f"- check the search URL and the response shape: `{CDS_SEARCH}biomass`")
    return lines


def check_marine(
    describe: Callable[[str], Any] | None, products: Sequence[str], variables: Sequence[str]
) -> list[str]:
    if describe is None:
        return [
            "- the `copernicusmarine` toolbox is not installed here: "
            "`pip install -e ./pipeline[ocean]`"
        ]
    lines = []
    for product in products:
        described = describe(product)
        data = described.model_dump(mode="json") if hasattr(described, "model_dump") else described
        found = False
        for ds in _walk_dicts(data):
            dataset_id = ds.get("dataset_id")
            if not dataset_id:
                continue
            lines.append(f"- `{product}` dataset `{dataset_id}`")
            seen: set[str] = set()  # a dataset lists its variables once per access service
            for var in _walk_dicts(ds):
                if var.get("short_name") not in variables:
                    continue
                found = True
                lo = hi = None
                for c in _walk_dicts(var):
                    if c.get("coordinate_id") == "time":
                        lo, hi = c.get("minimum_value"), c.get("maximum_value")
                        break
                span = f", {_when(lo)} to {_when(hi)}" if lo is not None or hi is not None else ""
                line = f"  - `{var['short_name']}` ({var.get('units', '?')}){span}"
                if line not in seen:
                    seen.add(line)
                    lines.append(line)
        if not found:
            lines.append(f"- `{product}`: none of {', '.join(variables)} found")
    return lines


def check_marine_each(
    describe: Callable[[str], Any] | None, products: Sequence[tuple[str, Sequence[str]]]
) -> list[str]:
    """`check_marine` for each product on its own, so one that is not in the catalogue is a
    line of its own and does not discard what the others found."""
    if describe is None:
        return check_marine(None, (), ())
    lines = []
    for product, variables in products:
        try:
            lines += check_marine(describe, (product,), variables)
        except Exception as e:  # reported against this product only
            lines.append(f"- `{product}`: ERROR {type(e).__name__}: {e}")
    return lines


def check_marine_search(search: Callable[[str], Any] | None, texts: Sequence[str]) -> list[str]:
    """The products whose name contains each text, and the variables they carry."""
    if search is None:
        return [
            "- the `copernicusmarine` toolbox is not installed here: "
            "`pip install -e ./pipeline[ocean]`"
        ]
    lines = []
    for text in texts:
        try:
            found = search(text)
            data = found.model_dump(mode="json") if hasattr(found, "model_dump") else found
        except Exception as e:
            lines.append(f'- search "{text}": ERROR {type(e).__name__}: {e}')
            continue
        # datasets repeat `product_id` too: a product is the dict that holds the datasets
        products = [d for d in _walk_dicts(data) if d.get("product_id") and "datasets" in d]
        if not products:
            lines.append(f'- search "{text}": no product found')
        for product in products:
            names = sorted(
                {
                    v["short_name"]
                    for v in _walk_dicts(product)
                    if isinstance(v.get("short_name"), str)
                }
            )
            shown = ", ".join(f"`{n}`" for n in names[:15]) or "none listed"
            lines.append(f'- search "{text}": `{product["product_id"]}` (variables: {shown})')
    return lines


def check_reachable(probe: Callable[[str], tuple[int, str]], urls: Sequence[str]) -> list[str]:
    lines = []
    for url in urls:
        try:
            status, _final = probe(url)
            lines.append(f"- {url}: HTTP {status}")
        except Exception as e:  # reported, not raised
            lines.append(f"- {url}: unreachable ({e})")
    return lines


def check_ecobase(probe: Callable[[str], tuple[int, str]]) -> list[str]:
    return [
        *check_reachable(probe, ECOBASE_URLS),
        "- The model-export web service is documented on the site; record its endpoint.",
    ]


def check_ceda(probe: Callable[[str], tuple[int, str]]) -> list[str]:
    return [
        *check_reachable(probe, CEDA_URLS),
        "- To my recollection CEDA distributes ESA CCI Biomass (`neodc/esacci/biomass`): confirm "
        "the version, the resolution and the licence on its catalogue page.",
    ]


# ---- the one check that makes a real request (needs the CDS key) -------------------------


def describe_probe_archive(path: Path) -> list[str]:
    """The names, units and global daily means of a probe archive, after the pipeline's own
    conversion, so a wrong unit or sign shows up as a number that looks wrong."""
    from .convert import convert_fields
    from .load import load_raw_archive

    raw = load_raw_archive(path)
    converted = convert_fields(raw)
    lines = []
    for key in raw:
        da = converted[key]
        weights = np.cos(np.radians(da["latitude"].values))
        mean = float(np.average(da.values.mean(axis=1), weights=weights))
        lines.append(f"- `{key}`: global mean {round(mean, 4)} {da.attrs.get('units', '?')}")
    return lines


def probe_era5(client: Any, work: Path, day: date | None = None) -> list[str]:
    """One real daily_sum request for the three new inputs, then `describe_probe_archive`."""
    from .fetch import build_requests

    day = day or date.today() - timedelta(days=10)  # ERA5 lags real time by about 6 days
    spec = next(s for s in build_requests(day) if s.name == "single_sum")
    request = {**spec.request, "variable": list(V3_ERA5.values())}
    work.mkdir(parents=True, exist_ok=True)
    target = work / "probe_era5.zip"
    client.retrieve(spec.collection_id, request, str(target))
    return [
        f"- requested {day} from `{spec.collection_id}`: {', '.join(V3_ERA5.values())}",
        *describe_probe_archive(target),
        "- Expect ssrd about 150-200 W m-2 and the two stresses within a few hundredths of 0.",
    ]


# ---- the CAMS probe: one real request to the ADS (needs its key and licence) -------------


def _area_mean(da: Any) -> float:
    """The cos(latitude)-weighted mean of a 2-D (latitude, longitude) array, ignoring NaN."""
    lat = next(d for d in da.dims if str(d).startswith("lat"))
    da = da.transpose(lat, ...)
    w = np.cos(np.radians(da[lat].values))[:, None] * np.ones(da.shape)
    x = da.values.astype("float64")
    ok = np.isfinite(x)
    return float(np.sum(np.where(ok, x, 0.0) * w) / np.sum(w * ok))


def _earth_area() -> float:
    from .derived import EARTH_RADIUS

    return 4 * np.pi * EARTH_RADIUS**2


def _balance_lines(totals: dict[str, Any], coefficient: Any = None) -> list[str]:
    """Is NEE the sum of GPP and respiration? Compares the day totals cell by cell (area
    weighted, over cells with any production or respiration) with candidate formulas, as the
    rms residual relative to the rms of NEE, so the formula the data follow shows as the
    smallest. With the adjustment coefficient c, tests whether it explains the difference."""
    names = {k: next((n for n in totals if k in n.lower()), None) for k in ("gpp", "rec", "nee")}
    if None in names.values():
        return []
    gpp, reco, nee = (totals[names[k]].transpose("latitude", ...) for k in ("gpp", "rec", "nee"))
    w = np.cos(np.radians(gpp["latitude"].values))[:, None] * np.ones(gpp.shape)
    g, r, n = (np.asarray(x.values, dtype="float64") for x in (gpp, reco, nee))
    c = None
    if coefficient is not None:
        coefficient = coefficient.transpose("latitude", ...)
        c = np.asarray(coefficient.values, dtype="float64")
        if c.shape != g.shape:
            c = None
    cells = np.isfinite(g) & np.isfinite(r) & np.isfinite(n) & ((abs(g) + abs(r)) > 0)
    if not cells.any():
        return ["- balance check: no cells with production or respiration"]
    w = np.where(cells, w, 0.0)

    def rel(model: np.ndarray) -> float:
        resid = np.where(cells, n - model, 0.0)
        return float(np.sqrt(np.sum(w * resid**2) / np.sum(w * np.where(cells, n, 0.0) ** 2)))

    gc = np.where(cells, g, 0.0)
    k = float(np.sum(w * gc * np.where(cells, n - r, 0.0)) / np.sum(w * gc**2))
    candidates = {"GPP + Reco": g + r, "Reco + k x GPP, k fitted": r + k * g}
    lines = [f"- fitted k = {k:.3f}"]
    if c is not None:
        with np.errstate(divide="ignore", invalid="ignore"):
            candidates["Reco + c x GPP"] = r + c * g
            candidates["c x (GPP + Reco)"] = c * (g + r)
            candidates["Reco + GPP / c"] = r + np.where(c != 0, g / c, 0.0)
        used = cells & (g > 0) & np.isfinite(c)
        if used.any():
            mean = np.sum(np.where(used, c * g, 0.0) * w) / np.sum(np.where(used, g, 0.0) * w)
            lines.append(
                f"- adjustment coefficient c over producing cells: min {c[used].min():.3f},"
                f" mean (weighted by GPP) {mean:.3f}, max {c[used].max():.3f}"
            )
    lines += [f"- NEE = {label}: relative residual {rel(m):.4f}" for label, m in candidates.items()]
    return lines


def describe_cams_file(path: Path) -> list[str]:
    """What a CAMS download contains: dimensions and coordinates, each variable's attributes,
    its global mean at each step, and, for the step 24 minus step 0 difference, what it comes to
    in TW if the mass is carbon and if it is CO2, so the sign and the mass basis show up as
    numbers that look right or wrong (world GPP is about 157 TW as carbon)."""
    import tempfile
    import zipfile

    import xarray as xr

    from .derived import SECONDS_PER_DAY, carbon_power_from_mass_flux

    with tempfile.TemporaryDirectory() as tmp:
        paths = [path]
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                names = [n for n in zf.namelist() if n.endswith(".nc") and "/" not in n]
                paths = [Path(zf.extract(n, tmp)) for n in names]
        lines: list[str] = []
        totals: dict[str, Any] = {}  # variable -> its day total (step 24 minus step 0), 2-D
        coefficient: Any = None  # the adjustment coefficient, 2-D
        for p in paths:
            head = p.read_bytes()[:8]
            lines.append(f"- file `{p.name}` starts with {head!r}")
            try:
                ds = xr.open_dataset(p)
            except Exception as e:  # noqa: BLE001 - say what the file was, then go on
                lines.append(f"- ERROR: could not read it as NetCDF: {type(e).__name__}: {e}")
                continue
            with ds:
                lines.append(f"- dimensions: {dict(ds.sizes)}")
                for name, coord in ds.coords.items():
                    if coord.size:
                        first, last = coord.values.flat[0], coord.values.flat[-1]
                        lines.append(f"- coordinate `{name}` ({coord.size}): {first} ... {last}")
                for name, da in ds.data_vars.items():
                    keep = ("units", "long_name", "standard_name", "GRIB_shortName", "GRIB_name",
                            "GRIB_stepType", "GRIB_paramId")  # fmt: skip
                    attrs = {k: da.attrs[k] for k in keep if k in da.attrs}
                    da = da.squeeze(drop=True)
                    extra = [d for d in da.dims if not str(d).startswith(("lat", "lon"))]
                    head = f"- `{name}` {attrs}, dims {tuple(da.dims)}"
                    text = f"{name} {attrs.get('long_name', '')}".lower()
                    if "coef" in text:
                        coefficient = da.isel({d: -1 for d in extra}).load()
                    elif len(extra) == 1 and da.sizes[extra[0]] >= 2:
                        last, first = da.isel({extra[0]: -1}), da.isel({extra[0]: 0})
                        totals[str(name)] = (last - first).load()
                    if len(extra) != 1 or da.sizes[extra[0]] < 2:
                        mean = _area_mean(da.isel({d: 0 for d in extra}))
                        lines.append(f"{head}: global mean {mean:.6g}")
                        continue
                    step = extra[0]
                    means = [_area_mean(da.isel({step: k})) for k in range(da.sizes[step])]
                    by_step = ", ".join(
                        f"{da[step].values[k]}: {m:.6g}" for k, m in enumerate(means)
                    )
                    rate = (means[-1] - means[0]) / SECONDS_PER_DAY  # per second, if 24 h apart
                    area_tw = _earth_area() / 1e12
                    tw = {
                        basis: float(carbon_power_from_mass_flux(rate, basis)) * area_tw
                        for basis in ("carbon", "co2")
                    }
                    sign = "negative" if rate < 0 else "positive"
                    lines.append(
                        f"{head}: global mean by {step} {by_step}; last minus first / 86400 s = "
                        f"{rate:.4g} per second ({sign}) = {tw['carbon']:.1f} TW (if carbon mass),"
                        f" {tw['co2']:.1f} TW (if CO2 mass)"
                    )
        lines.extend(_balance_lines(totals, coefficient))
        return lines


def describe_form(form: Any, limit: int = 12) -> list[str]:
    """The widgets of a catalogue form (`form.json`): each key a request may carry, its type and
    its first few values, so a request is written against the dataset's real keys."""
    lines = []
    for widget in _walk_dicts(form):
        name = widget.get("name")
        if not isinstance(name, str) or not isinstance(widget.get("type"), str):
            continue
        details = widget.get("details") or {}
        values = [
            v for v in strings_in({k: x for k, x in details.items() if k != "text"})
            if len(v) < 60
        ]  # fmt: skip
        shown = ", ".join(values[:limit]) + (" ..." if len(values) > limit else "")
        shown = shown or json.dumps(details, default=str)[:200]
        lines.append(f"- `{name}` ({widget['type']}): {shown}")
    return lines or ["- no widgets found in the form"]


def probe_cams(
    client: Any,
    work: Path,
    day: date | None = None,
    wait_s: float = 3600.0,
    poll_s: float = 30.0,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> list[str]:
    """One real request to the ADS for one forecast day: who the key belongs to, which
    licences are accepted, what the request would cost, then the file's contents
    (`describe_cams_file`). Each stage reports instead of raising; a request still queued at
    `wait_s` seconds is left running and reported with its ID."""
    from . import bio

    day = day or date.today() - timedelta(days=10)
    variables = [*bio.ACCUMULATED.values(), *bio.PROBE_EXTRA]
    request = bio.build_request([day], variables)
    lines = [f"- dataset `{bio.ADS_COLLECTION}`, forecast day {day}, request {json.dumps(request)}"]

    def stage(label: str, call: Callable[[], Any], show: bool = True) -> Any:
        try:
            result = call()
        except Exception as e:  # noqa: BLE001 - the server's words are the finding
            lines.append(f"- {label}: ERROR {type(e).__name__}: {e}")
            raise _Stop from e
        lines.append(f"- {label}: {json.dumps(result, default=str)[:600] if show else 'ok'}")
        return result

    try:
        try:
            stage("authentication", lambda: bool(client.check_authentication()) or True, show=False)
            lines[-1] = "- authentication: ok"  # the response names the account: not reported
        except _Stop:
            lines.append(
                "- Check the ADSAPI_URL and ADSAPI_KEY secrets (the key is on your ADS profile)."
            )
            return lines
        try:
            accepted = client.get_accepted_licences()
            ids = [f"{x.get('id')} r{x.get('revision')}" for x in accepted if isinstance(x, dict)]
            lines.append(f"- licences accepted: {', '.join(ids) or 'none'}")
        except Exception as e:  # noqa: BLE001 - informative only
            lines.append(f"- licences accepted: ERROR {type(e).__name__}: {e}")
        # Validate before queueing: a key the dataset's form does not have is dropped, and
        # the request is validated again, so one run learns every key that is wrong.
        for _ in range(8):
            costs = stage(
                "estimated cost", lambda: client.estimate_costs(bio.ADS_COLLECTION, request)
            )
            if costs.get("request_is_valid", True):
                break
            reason = str(costs.get("invalid_reason", ""))
            bad = re.search(r"Invalid key name: '([^']+)'", reason)
            if not bad or bad.group(1) not in request:
                lines.append(f"- the request is not valid: {reason}; not submitted")
                return lines
            del request[bad.group(1)]
            lines.append(f"- dropped `{bad.group(1)}` (not a key of this dataset's form)")
        else:
            lines.append("- the request is still not valid after dropping keys; not submitted")
            return lines
        lines.append(f"- request as validated: {json.dumps(request)}")
        remote = stage("submitted", lambda: client.submit(bio.ADS_COLLECTION, request), show=False)
        request_id = remote.request_id
        lines[-1] = f"- submitted: request {request_id}"
        started = now()
        while True:
            st = client.get_remote(request_id).status
            if st == "successful":
                break
            if st in ("failed", "rejected", "dismissed"):
                lines.append(f"- request {request_id}: {st}")
                return lines
            if now() - started >= wait_s:
                lines.append(
                    f"- request {request_id} is still {st} after {wait_s / 60:.0f} min and keeps"
                    " running at the ADS; read it later with the same key"
                )
                return lines
            sleep(poll_s)
        work.mkdir(parents=True, exist_ok=True)
        target = work / "probe_cams.nc"
        client.get_remote(request_id).download(str(target))
        lines.append(f"- downloaded {target.stat().st_size} bytes")
        lines.extend(describe_cams_file(target))
    except _Stop:
        pass
    except Exception as e:  # noqa: BLE001
        lines.append(f"- ERROR: {type(e).__name__}: {e}")
    return lines


def _scrub(text: str) -> str:
    """The report goes into a public run log: no e-mail addresses."""
    from .bio import _EMAIL

    return _EMAIL.sub("<email>", text)


def inspect_cams(
    client: Any,
    request_ids: Sequence[str] = (),
    sizes: Sequence[int] = (1, 2, 5, 10),
    recent: int = 8,
    day: date | None = None,
) -> list[str]:
    """Why were the bio job's requests rejected? For each given request ID, and for the
    account's `recent` newest jobs on the dataset when none is given: status, times, the
    request as the ADS stored it, and the reason (`bio.failure_reason`). Then the ADS's own
    cost estimate for requests of `sizes` days, with its limits, so a size limit shows up as a
    number. Nothing is submitted, and nothing that names the account is printed."""
    from . import bio

    lines: list[str] = []
    try:
        client.check_authentication()
        lines.append("- authentication: ok")
    except Exception as e:  # noqa: BLE001
        return [f"- authentication: ERROR {type(e).__name__}: {_scrub(str(e))[:300]}"]
    ids = list(request_ids)
    if not ids:
        try:
            jobs = client.get_jobs(limit=recent, sortby="-created")
            ids = list(jobs.request_ids)
            lines.append(f"- the account's {len(ids)} newest jobs: {', '.join(ids) or 'none'}")
        except Exception as e:  # noqa: BLE001
            lines.append(f"- listing jobs: ERROR {type(e).__name__}: {_scrub(str(e))[:300]}")
    for rid in ids:
        try:
            remote = client.get_remote(rid)
            reply = remote.json
            meta = reply.get("metadata") or {}
            shown = {
                "status": reply.get("status"),
                "dataset": reply.get("processID"),
                "created": reply.get("created"),
                "started": reply.get("started"),
                "finished": reply.get("finished"),
                "request": (meta.get("request") or {}).get("ids"),
            }
            lines.append(f"- request {rid}: {_scrub(json.dumps(shown, default=str))}")
            if shown["status"] in ("failed", "rejected", "dismissed"):
                lines.append(f"  - reason: {bio.failure_reason(remote, max_chars=1500)}")
            for entry in sorted(meta.get("log") or [])[-8:]:
                lines.append(f"  - log: {_scrub(' '.join(str(entry[-1]).split()))[:300]}")
        except Exception as e:  # noqa: BLE001
            lines.append(f"- request {rid}: ERROR {type(e).__name__}: {_scrub(str(e))[:300]}")
    last = day or date.today() - timedelta(days=7)
    for n in sizes:
        request = bio.build_request([last - timedelta(days=k) for k in range(n)])
        try:
            costs = client.estimate_costs(bio.ADS_COLLECTION, request)
            lines.append(
                f"- estimate for {n} day(s) ({request['date'][0]}): "
                f"{_scrub(json.dumps(costs, default=str))[:700]}"
            )
        except Exception as e:  # noqa: BLE001
            why = _scrub(str(e))[:300]
            lines.append(f"- estimate for {n} day(s): ERROR {type(e).__name__}: {why}")
    return lines


class _Stop(Exception):
    """A probe stage failed and said so in the report."""


# ---- the report --------------------------------------------------------------------------


def default_checks(
    describe: Callable[[str], Any] | None = None,
    probe: Callable[[str], tuple[int, str]] = http_probe,
    era5_probe: Callable[[], list[str]] | None = None,
    search: Callable[[str], Any] | None = None,
    cams_probe: Callable[[], list[str]] | None = None,
    cams_inspect: Callable[[], list[str]] | None = None,
) -> tuple[Check, ...]:
    def marine(_fetch: Fetch) -> list[str]:
        return [
            *check_marine_each(describe, MARINE),
            *check_marine_search(search, MARINE_SEARCH),
        ]

    checks: list[Check] = [
        ("ERA5: the inputs added for v3", check_era5_variables),
        ("CAMS global greenhouse gas forecasts: land fluxes", check_cams),
        ("CAMS global GHG reanalysis (EGG4): a longer record?", check_egg4),
        ("ESA CCI biomass on the CDS", check_biomass),
        ("ESA CCI biomass at CEDA", lambda _f: check_ceda(probe)),
        ("Copernicus Marine products", marine),
        ("EcoBase", lambda _f: check_ecobase(probe)),
    ]
    if era5_probe is not None:
        checks.append(("ERA5 probe: one real daily_sum request", lambda _f: era5_probe()))
    if cams_probe is not None:
        checks.append(("CAMS probe: one real request, one forecast day", lambda _f: cams_probe()))
    if cams_inspect is not None:
        checks.append(("CAMS requests: what the ADS says about them", lambda _f: cams_inspect()))
    return tuple(checks)


def run_checks(fetch: Fetch, checks: Sequence[Check] | None = None) -> str:
    """Run every check and return the report as Markdown."""
    parts = [f"# Source checks, {date.today().isoformat()}\n"]
    for title, check in checks if checks is not None else default_checks():
        try:
            lines = check(fetch)
        except Exception as e:  # one dead catalogue must not hide the others
            lines = [f"- ERROR: {type(e).__name__}: {e}"]
        parts.append(f"## {title}\n\n" + "\n".join(lines) + "\n")
    return "\n".join(parts)
