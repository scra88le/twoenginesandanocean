"""The land biosphere from CAMS (milestone 28): the Atmosphere Data Store's global greenhouse
gas forecasts, gross primary production and ecosystem respiration (PROPOSALS-v3 F16).

So far this holds what the one-day probe (`sources.probe_cams`) and the loader share: the ADS
credentials, the dataset and variable names, and the request. The names are the catalogue's
long names (docs/DECISIONS.md, 2026-11-30); the GRIB short names are not confirmed.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import date

ADS_COLLECTION = "cams-global-greenhouse-gas-forecasts"
# The two land fluxes the layers are built from. Accumulated since the start of the forecast,
# so a day's total is the accumulation at step 24 minus step 0.
ACCUMULATED = {
    "gpp": "accumulated_carbon_dioxide_gross_primary_production",
    "reco": "accumulated_carbon_dioxide_ecosystem_respiration",
}
# Asked for by the probe only: ECMWF documents NEE as GPP + Reco in the source's own signs, so
# its sign and size show which way the other two are signed, and whether it is really their sum.
PROBE_EXTRA = (
    "accumulated_carbon_dioxide_net_ecosystem_exchange",
    # CAMS adjusts its land fluxes against atmospheric CO2 (the biogenic flux adjustment
    # system); this is the coefficient, asked for to test whether it explains why NEE is not
    # GPP + Reco (docs/DECISIONS.md, 2026-11-30)
    "gpp_coefficient_from_biogenic_flux_adjustment_system",
)
RUN_TIME = "00:00"  # UTC; the day's forecast is the 00 UTC run
STEPS_H = ("0", "24")


def read_credentials(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    """ADS (url, key) from ADSAPI_URL and ADSAPI_KEY. Not the CDS pair and not ~/.cdsapirc: the
    ADS is a different site with its own account, key and licences."""
    env = os.environ if env is None else env
    if env.get("ADSAPI_URL") and env.get("ADSAPI_KEY"):
        return env["ADSAPI_URL"], env["ADSAPI_KEY"]
    raise RuntimeError(
        "No ADS credentials: set ADSAPI_URL and ADSAPI_KEY "
        "(https://ads.atmosphere.copernicus.eu, your profile page; docs/DEPLOY.md)"
    )


def client():
    """An authenticated ADS client (the same library as the CDS client in `fetch`)."""
    from ecmwf.datastores import Client

    url, key = read_credentials()
    return Client(url=url, key=key, progress=False)


def build_request(days: list[date], variables: list[str] | None = None) -> dict:
    """The ADS request for the 00 UTC forecasts of consecutive `days`, steps 0 and 24 h."""
    first, last = min(days), max(days)
    return {
        "variable": list(variables if variables is not None else ACCUMULATED.values()),
        "date": [f"{first.isoformat()}/{last.isoformat()}"],
        "time": [RUN_TIME],
        "leadtime_hour": list(STEPS_H),
        "data_format": "netcdf",
    }
