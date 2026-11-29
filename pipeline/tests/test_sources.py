import zipfile

import numpy as np
import pytest
import xarray as xr

from pipeline import sources


def test_strings_in_walks_any_json_shape():
    obj = {"a": ["x", {"b": "y", "c": 3}], "d": {"e": [["z"]]}}
    assert sorted(sources.strings_in(obj)) == ["x", "y", "z"]


def test_matching_finds_names_whatever_the_case_and_nesting():
    form = [
        {
            "name": "variable",
            "details": {"groups": [{"values": ["aco2gpp", "Net_Ecosystem_Exchange", "t2m"]}]},
        }
    ]
    assert sources.matching(form, "gpp", "ecosystem") == ["Net_Ecosystem_Exchange", "aco2gpp"]
    assert sources.matching(form, "nothing") == []


def _fetch(table):
    def fetch(url):
        if url not in table:
            raise OSError(f"HTTP 404 for {url}")
        return table[url]

    return fetch


def test_era5_check_says_which_variables_each_dataset_lists():
    daily = sources.CDS + "derived-era5-single-levels-daily-statistics/form.json"
    monthly = sources.CDS + "reanalysis-era5-single-levels-monthly-means/form.json"
    fetch = _fetch(
        {
            daily: [
                {
                    "values": [
                        "surface_solar_radiation_downwards",
                        "eastward_turbulent_surface_stress",
                    ]
                }
            ],
            monthly: [{"values": list(sources.V3_ERA5.values())}],
        }
    )
    lines = sources.check_era5_variables(fetch)
    text = "\n".join(lines)
    assert "`surface_solar_radiation_downwards` listed" in text
    assert (
        "northward_turbulent_surface_stress` **NOT listed**" in text
    )  # missing from the daily form
    assert sum("NOT listed" in line for line in lines) == 1


def test_cams_check_reports_the_flux_names_and_the_temporal_extent():
    base = sources.ADS + "cams-global-greenhouse-gas-forecasts"
    fetch = _fetch(
        {
            base: {
                "title": "CAMS GHG forecasts",
                "extent": {"temporal": {"interval": [["2015-01-01T00:00:00Z", None]]}},
            },
            base + "/form.json": [
                {"values": ["gross_primary_production", "ecosystem_respiration", "2m_temperature"]}
            ],
        }
    )
    text = "\n".join(sources.check_cams(fetch))
    assert "gross_primary_production" in text and "ecosystem_respiration" in text
    assert "2m_temperature" not in text
    assert "2015-01-01" in text


def test_a_failing_check_is_reported_and_the_others_still_run():
    def boom(_fetch):
        raise OSError("HTTP 403")

    report = sources.run_checks(
        lambda url: {}, checks=(("Broken", boom), ("Fine", lambda _f: ["- all good"]))
    )
    assert "## Broken" in report and "ERROR" in report and "HTTP 403" in report
    assert "## Fine" in report and "- all good" in report


def test_ecobase_probe_reports_each_scheme_without_raising():
    def probe(url):
        if url.startswith("https"):
            raise OSError("refused")
        return 200, url

    text = "\n".join(sources.check_ecobase(probe))
    assert "http://ecobase.ecopath.org/: HTTP 200" in text
    assert "https://ecobase.ecopath.org/: unreachable (refused)" in text


def test_marine_check_lists_datasets_variables_and_time_range_from_a_describe_result():
    described = {
        "products": [
            {
                "product_id": "GLOBAL_ANALYSISFORECAST_BGC_001_028",
                "datasets": [
                    {
                        "dataset_id": "cmems_mod_glo_bgc-bio_anfc_0.25deg_P1D-m",
                        "versions": [
                            {
                                "parts": [
                                    {
                                        "services": [
                                            {
                                                "variables": [
                                                    {
                                                        "short_name": "nppv",
                                                        "units": "mg m-3 day-1",
                                                        "coordinates": [
                                                            {
                                                                "coordinate_id": "time",
                                                                "minimum_value": 1.7e12,
                                                                "maximum_value": 1.8e12,
                                                            }
                                                        ],
                                                    },
                                                    {"short_name": "chl", "units": "mg m-3"},
                                                ]
                                            }
                                        ]
                                    }
                                ]
                            }
                        ],
                    }
                ],
            }
        ]
    }
    text = "\n".join(
        sources.check_marine(
            lambda product: described, ("GLOBAL_ANALYSISFORECAST_BGC_001_028",), ("nppv",)
        )
    )
    assert "cmems_mod_glo_bgc-bio_anfc_0.25deg_P1D-m" in text
    assert "nppv" in text and "mg m-3 day-1" in text
    assert "chl" not in text


def test_the_marine_check_says_so_when_the_toolbox_is_missing():
    text = "\n".join(sources.check_marine(None, ("X",), ("nppv",)))
    assert "copernicusmarine" in text and "not installed" in text


def _archive(tmp_path):
    lat, lon = np.linspace(90, -90, 5), np.arange(0, 360, 90.0)
    names = {"ssrd": 185.0 * 86400, "ewss": 0.02 * 86400, "nsss": -0.01 * 86400}
    members = []
    for k, v in names.items():
        ds = xr.Dataset(
            {k: (("valid_time", "latitude", "longitude"), np.full((1, 5, 4), v, "float32"))},
            coords={"valid_time": [np.datetime64("2026-11-01")], "latitude": lat, "longitude": lon},
        )
        ds.to_netcdf(tmp_path / f"{k}.nc")
        members.append(tmp_path / f"{k}.nc")
    path = tmp_path / "probe.zip"
    with zipfile.ZipFile(path, "w") as zf:
        for m in members:
            zf.write(m, m.name)
    return path


def test_describing_a_probe_archive_gives_names_and_daily_mean_values(tmp_path):
    lines = sources.describe_probe_archive(_archive(tmp_path))
    text = "\n".join(lines)
    for name in ("ssrd", "ewss", "nsss"):
        assert f"`{name}`" in text
    assert "185.0 W m-2" in text and "0.02 N m-2" in text and "-0.01 N m-2" in text


def test_the_report_has_a_title_and_one_section_per_check():
    report = sources.run_checks(
        lambda url: {}, checks=(("One", lambda _f: ["- a"]), ("Two", lambda _f: ["- b"]))
    )
    assert report.startswith("# Source checks")
    assert report.count("\n## ") == 2


@pytest.mark.parametrize("bad", [None, 3, "text"])
def test_strings_in_ignores_non_containers(bad):
    assert list(sources.strings_in(bad)) == ([bad] if isinstance(bad, str) else [])
