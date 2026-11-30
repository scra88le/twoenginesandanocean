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


# ---- what the first real run showed: a missing product hid the others, a guessed ID 404ed ----


class ProductNotFound(Exception):
    pass


def _product(product_id, variables):
    return {
        "products": [
            {
                "product_id": product_id,
                "datasets": [
                    {
                        "dataset_id": f"ds_{product_id}",
                        "product_id": product_id,  # the real catalogue repeats it on datasets
                        "variables": [{"short_name": v, "units": "u"} for v in variables],
                    }
                ],
            }
        ]
    }


def test_one_missing_marine_product_does_not_hide_the_others():
    def describe(product):
        if product == "GONE":
            raise ProductNotFound("GONE Please check that the product exists")
        return _product(product, ["nppv"])

    text = "\n".join(
        sources.check_marine_each(describe, (("BGC_OK", ("nppv",)), ("GONE", ("fgco2",))))
    )
    assert "ds_BGC_OK" in text and "`nppv`" in text  # the good product is reported
    assert "`GONE`: ERROR ProductNotFound" in text  # the bad one says so, on its own line


def test_a_marine_search_lists_the_products_it_finds_and_their_variables():
    def search(text):
        assert text == "CARBON_SURFACE"
        return _product("MULTIOBS_GLO_BIO_CARBON_SURFACE_REP_015_008", ["fgco2", "spco2"])

    text = "\n".join(sources.check_marine_search(search, ("CARBON_SURFACE",)))
    assert 'search "CARBON_SURFACE"' in text
    assert "MULTIOBS_GLO_BIO_CARBON_SURFACE_REP_015_008" in text
    assert "`fgco2`" in text and "`spco2`" in text
    assert text.count('search "CARBON_SURFACE"') == 1  # one line for the product, not per dataset


def test_a_marine_search_without_the_toolbox_or_with_no_hit_says_so():
    assert "not installed" in "\n".join(sources.check_marine_search(None, ("X",)))
    empty = "\n".join(sources.check_marine_search(lambda t: {"products": []}, ("NOPE",)))
    assert "no product" in empty


def test_the_biomass_check_searches_the_catalogue_instead_of_guessing_an_id():
    asked = []

    def fetch(url):
        asked.append(url)
        return {
            "collections": [
                {"id": "satellite-forest-biomass", "title": "Forest above-ground BIOMASS maps"},
                {"id": "satellite-sea-ice", "title": "Sea ice thickness"},
            ]
        }

    text = "\n".join(sources.check_biomass(fetch))
    assert asked == [sources.CDS_SEARCH + "biomass"]
    assert "`satellite-forest-biomass`: Forest above-ground BIOMASS maps" in text
    assert "satellite-sea-ice" not in text


def test_the_biomass_check_says_so_when_nothing_matches():
    text = "\n".join(sources.check_biomass(lambda url: {"collections": []}))
    assert "no dataset" in text


def test_the_cams_check_quotes_description_sentences_about_units_and_mass():
    base = sources.ADS + "cams-global-greenhouse-gas-forecasts"
    desc = (
        "<p>Forecasts of greenhouse gases. The land fluxes are given as kg of carbon dioxide "
        "per square metre. Nothing about the weather here.</p>"
    )
    fetch = _fetch({base: {"title": "t", "description": desc}, base + "/form.json": []})
    text = "\n".join(sources.check_cams(fetch))
    assert "kg of carbon dioxide per square metre" in text
    assert "Nothing about the weather" not in text
    assert "<p>" not in text


# ---- what the second real run showed: duplicate lines, a wrong product ID, an unreadable search --


def test_a_variable_listed_by_several_services_is_reported_once():
    var = {
        "short_name": "nppv",
        "units": "mg m-3 day-1",
        "coordinates": [
            {"coordinate_id": "time", "minimum_value": 1.7e12, "maximum_value": 1.8e12}
        ],
    }
    described = {
        "products": [
            {
                "product_id": "P",
                "datasets": [
                    {
                        "dataset_id": "ds",
                        "versions": [
                            {"parts": [{"services": [{"variables": [var]}, {"variables": [var]}]}]}
                        ],
                    }
                ],
            }
        ]
    }
    lines = sources.check_marine(lambda p: described, ("P",), ("nppv",))
    assert sum("`nppv`" in line for line in lines) == 1


def test_a_time_range_the_catalogue_does_not_give_is_left_out_not_printed_as_none():
    var = {
        "short_name": "mlotst",
        "units": "m",
        "coordinates": [{"coordinate_id": "time", "minimum_value": None, "maximum_value": None}],
    }
    described = {
        "products": [{"product_id": "P", "datasets": [{"dataset_id": "ds", "variables": [var]}]}]
    }
    text = "\n".join(sources.check_marine(lambda p: described, ("P",), ("mlotst",)))
    assert "`mlotst` (m)" in text and "None" not in text


def test_the_marine_products_are_the_ones_the_catalogue_really_has():
    ids = dict(sources.MARINE)
    assert "MULTIOBS_GLO_BGC_CARBON_SURFACE_MYNRT_015_008" in ids  # found by search, 2026-11-30
    assert not any("GLO_BIO_CARBON" in product for product in ids)  # the proposal's ID: not found
    assert ids["MULTIOBS_GLO_BGC_CARBON_SURFACE_MYNRT_015_008"] == ("fgco2",)


def test_the_biomass_check_says_how_many_datasets_the_search_returned_when_none_match():
    def fetch(url):
        return {"collections": [{"id": "a", "title": "Sea ice"}, {"id": "b", "title": "Snow"}]}

    text = "\n".join(sources.check_biomass(fetch))
    assert "no dataset" in text and "returned 2" in text and "Sea ice" in text


def test_the_biomass_check_tells_an_empty_search_from_one_it_could_not_read():
    assert "returned 0" in "\n".join(sources.check_biomass(lambda url: {"collections": []}))
    unreadable = "\n".join(sources.check_biomass(lambda url: "<html>not json shaped</html>"))
    assert "returned 0" in unreadable and "check the search URL" in unreadable


def test_ceda_probe_reports_each_url_without_raising():
    def probe(url):
        if "catalogue" in url:
            raise OSError("refused")
        return 200, url

    text = "\n".join(sources.check_ceda(probe))
    assert "HTTP 200" in text and "unreachable (refused)" in text
