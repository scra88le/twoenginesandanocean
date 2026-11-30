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


# ---- the report --------------------------------------------------------------------------


def default_checks(
    describe: Callable[[str], Any] | None = None,
    probe: Callable[[str], tuple[int, str]] = http_probe,
    era5_probe: Callable[[], list[str]] | None = None,
    search: Callable[[str], Any] | None = None,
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
