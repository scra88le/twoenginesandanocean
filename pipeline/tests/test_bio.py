"""The CAMS land-biosphere fetch: credentials, the request, and the one-day probe that checks
a real ADS response before any loader is built on a guess (milestone 28).

The ADS is not reachable from the sandbox this was written in, so every service here is a fake.
"""

import numpy as np
import pytest
import xarray as xr

from pipeline import bio, sources

# ---- credentials ------------------------------------------------------------------------


def test_credentials_come_from_the_ads_variables():
    env = {"ADSAPI_URL": "https://ads.example/api", "ADSAPI_KEY": "k"}
    assert bio.read_credentials(env) == ("https://ads.example/api", "k")


def test_the_cds_variables_are_not_taken_for_ads_ones():
    env = {"CDSAPI_URL": "https://cds.example/api", "CDSAPI_KEY": "k"}
    with pytest.raises(RuntimeError, match="ADSAPI_URL"):
        bio.read_credentials(env)


@pytest.mark.parametrize("missing", ["ADSAPI_URL", "ADSAPI_KEY"])
def test_either_missing_is_an_error_that_names_the_pair(missing):
    env = {"ADSAPI_URL": "u", "ADSAPI_KEY": "k"}
    del env[missing]
    with pytest.raises(RuntimeError, match="ADSAPI_URL and ADSAPI_KEY"):
        bio.read_credentials(env)


# ---- the request ------------------------------------------------------------------------


def test_the_request_is_the_00_utc_run_at_steps_0_and_24():
    from datetime import date

    request = bio.build_request([date(2026, 11, 1), date(2026, 11, 2)])
    assert request["date"] == ["2026-11-01/2026-11-02"]
    assert request["time"] == ["00:00"]
    assert request["leadtime_hour"] == ["0", "24"]
    assert request["data_format"] == "netcdf"
    assert request["variable"] == list(bio.ACCUMULATED.values())


def test_the_accumulated_variables_are_the_catalogues_long_names():
    assert set(bio.ACCUMULATED) == {"gpp", "reco"}
    assert bio.ACCUMULATED["gpp"] == "accumulated_carbon_dioxide_gross_primary_production"
    assert bio.ACCUMULATED["reco"] == "accumulated_carbon_dioxide_ecosystem_respiration"
    assert bio.PROBE_EXTRA == ("accumulated_carbon_dioxide_net_ecosystem_exchange",)


# ---- the probe --------------------------------------------------------------------------

RATE_CARBON_KG = 1.0e-8  # kg C m-2 s-1 everywhere: about 0.4 W m-2, 204 TW over the globe


def _cams_file(path, rate=RATE_CARBON_KG, sign=1.0, names=("aco2gpp", "aco2rec", "aco2nee")):
    """A CAMS-like NetCDF: accumulations since the forecast start at steps 0 and 24 h."""
    lat, lon = np.linspace(90, -90, 19), np.arange(0, 360, 20.0)
    steps = np.array([0, 24], dtype="timedelta64[h]").astype("timedelta64[ns]")
    acc = np.stack([np.zeros((19, 18)), np.full((19, 18), rate * 86400 * sign)])
    ds = xr.Dataset(
        {
            n: (("step", "latitude", "longitude"), acc.astype("float32"), {"units": "kg m**-2"})
            for n in names
        },
        coords={"step": steps, "latitude": lat, "longitude": lon},
    )
    ds.to_netcdf(path)
    return path


class FakeRemote:
    def __init__(self, request_id, statuses, source):
        self.request_id = request_id
        self._statuses = list(statuses)
        self._source = source

    @property
    def status(self):
        return self._statuses.pop(0) if len(self._statuses) > 1 else self._statuses[0]

    def download(self, target):
        import shutil

        shutil.copy(self._source, target)
        return target


class FakeAds:
    def __init__(
        self,
        source=None,
        statuses=("accepted", "running", "successful"),
        invalid_keys=(),
        **errors,
    ):
        self.source, self.statuses, self.errors = source, statuses, errors
        self.invalid_keys = list(invalid_keys)  # keys the "server" refuses, one per validation
        self.calls = []

    def check_authentication(self):
        self.calls.append("auth")
        if "auth" in self.errors:
            raise self.errors["auth"]
        return {"id": 1234, "sub": "abc-def", "role": None, "email": "someone@example.org"}

    def get_accepted_licences(self):
        self.calls.append("licences")
        return [{"id": "cams-products", "revision": 1}]

    def estimate_costs(self, collection, request):
        self.calls.append("costs")
        for key in self.invalid_keys:
            if key in request:
                return {
                    "cost": 6.0,
                    "limit": 1000,
                    "request_is_valid": False,
                    "invalid_reason": f"request: Invalid key name: '{key}'",
                }
        return {"cost": 12, "limit": 1000, "request_is_valid": True}

    def submit(self, collection, request):
        self.calls.append(("submit", collection, request))
        if "submit" in self.errors:
            raise self.errors["submit"]
        self.remote = FakeRemote("job-1", self.statuses, self.source)
        return self.remote

    def get_remote(self, request_id):
        assert request_id == "job-1"
        return self.remote


def _probe(client, tmp_path, **kw):
    kw.setdefault("sleep", lambda _s: None)
    return "\n".join(sources.probe_cams(client, tmp_path / "probe", **kw))


def test_the_probe_reports_each_variable_with_its_units_and_global_mean(tmp_path):
    ads = FakeAds(_cams_file(tmp_path / "cams.nc"))
    text = _probe(ads, tmp_path)
    for name in ("aco2gpp", "aco2rec", "aco2nee"):
        assert f"`{name}`" in text
    assert "kg m**-2" in text
    assert "step" in text and "latitude" in text and "longitude" in text


def _tw(text, name, reading):
    """The TW the report gives for `name` if its mass is `reading` ("carbon" or "CO2")."""
    import re

    m = re.search(rf"`{name}`.*?(-?\d+(?:\.\d+)?) TW \(if {reading} mass\)", text)
    assert m, f"no TW figure for {name} read as {reading} in:\n{text}"
    return float(m.group(1))


def test_the_probe_reads_the_same_field_both_ways(tmp_path):
    from pipeline import derived

    text = _probe(FakeAds(_cams_file(tmp_path / "cams.nc")), tmp_path)
    area = 4 * np.pi * derived.EARTH_RADIUS**2  # a uniform field: its mean is exact
    carbon_tw = RATE_CARBON_KG * 1000 * derived.E_CARBON * area / 1e12
    assert _tw(text, "aco2gpp", "carbon") == pytest.approx(carbon_tw, abs=0.6)
    assert _tw(text, "aco2gpp", "CO2") == pytest.approx(carbon_tw * derived.CO2_TO_CARBON, abs=0.6)


def test_the_probe_shows_the_sign_of_the_source_field(tmp_path):
    ads = FakeAds(_cams_file(tmp_path / "cams.nc", sign=-1.0))
    text = _probe(ads, tmp_path)
    assert "negative" in text  # a downward-positive or uptake-negative convention shows up


def test_the_probe_asks_for_one_forecast_day_and_the_three_accumulations(tmp_path):
    ads = FakeAds(_cams_file(tmp_path / "cams.nc"))
    _probe(ads, tmp_path)
    (_, collection, request), = [c for c in ads.calls if isinstance(c, tuple)]
    assert collection == "cams-global-greenhouse-gas-forecasts"
    assert len(request["variable"]) == 3
    first, last = request["date"][0].split("/")
    assert first == last  # one forecast day
    assert request["leadtime_hour"] == ["0", "24"]


def test_the_probe_reports_licences_cost_and_authentication_before_requesting(tmp_path):
    ads = FakeAds(_cams_file(tmp_path / "cams.nc"))
    text = _probe(ads, tmp_path)
    assert ads.calls[:3] == ["auth", "licences", "costs"]
    assert "cams-products" in text and "12" in text


def test_a_failed_authentication_is_reported_and_stops_there(tmp_path):
    ads = FakeAds(auth=PermissionError("401 Unauthorized"))
    text = _probe(ads, tmp_path)
    assert "401 Unauthorized" in text and "ADSAPI_KEY" in text
    assert not any(isinstance(c, tuple) for c in ads.calls)  # nothing was requested


def test_a_rejected_request_puts_the_servers_words_in_the_report(tmp_path):
    ads = FakeAds(submit=ValueError("400: invalid value for leadtime_hour; allowed: 0, 3, 6"))
    text = _probe(ads, tmp_path)
    assert "invalid value for leadtime_hour" in text


def test_a_failed_job_is_reported(tmp_path):
    ads = FakeAds(statuses=("accepted", "failed"))
    text = _probe(ads, tmp_path)
    assert "failed" in text


def test_a_job_still_queued_at_the_deadline_is_reported_not_raised(tmp_path):
    ads = FakeAds(statuses=("accepted",))
    clock = iter(range(0, 10_000, 600))
    text = _probe(ads, tmp_path, wait_s=1200, now=lambda: next(clock))
    assert "still" in text and "job-1" in text


def test_a_file_the_probe_cannot_read_says_what_it_was(tmp_path):
    bad = tmp_path / "bad.nc"
    bad.write_bytes(b"not a netcdf file")
    text = _probe(FakeAds(bad), tmp_path)
    assert "ERROR" in text or "could not read" in text


def test_the_report_leaves_out_who_the_key_belongs_to(tmp_path):
    text = _probe(FakeAds(_cams_file(tmp_path / "cams.nc")), tmp_path)
    assert "someone@example.org" not in text and "@" not in text
    assert "authenticat" in text


def test_a_key_the_form_does_not_have_is_dropped_and_the_request_validated_again(tmp_path):
    ads = FakeAds(_cams_file(tmp_path / "cams.nc"), invalid_keys=["time"])
    text = _probe(ads, tmp_path)
    (_, _, request), = [c for c in ads.calls if isinstance(c, tuple)]
    assert "time" not in request and request["leadtime_hour"] == ["0", "24"]
    assert "dropped `time`" in text
    assert "`aco2gpp`" in text  # and it went on to download and describe


def test_several_invalid_keys_are_dropped_in_turn(tmp_path):
    ads = FakeAds(_cams_file(tmp_path / "cams.nc"), invalid_keys=["time", "leadtime_hour"])
    text = _probe(ads, tmp_path)
    (_, _, request), = [c for c in ads.calls if isinstance(c, tuple)]
    assert not {"time", "leadtime_hour"} & set(request)
    assert "dropped `time`" in text and "dropped `leadtime_hour`" in text


def test_an_invalid_request_that_is_not_a_bad_key_is_reported_and_not_submitted(tmp_path):
    ads = FakeAds(_cams_file(tmp_path / "cams.nc"))
    ads.estimate_costs = lambda c, r: {
        "request_is_valid": False,
        "invalid_reason": "request: Invalid value for date",
    }
    text = _probe(ads, tmp_path)
    assert "Invalid value for date" in text
    assert not any(isinstance(c, tuple) for c in ads.calls)


def test_the_form_is_described_by_widget_name_type_and_values():
    form = [
        {"name": "variable", "type": "StringListArrayWidget",
         "details": {"groups": [{"values": ["a", "b", "c"]}]}},
        {"name": "date", "type": "DateRangeWidget", "details": {"minStart": "2024-03-01"}},
        {"name": "leadtime_hour", "type": "StringListWidget", "details": {"values": ["0", "24"]}},
    ]  # fmt: skip
    text = "\n".join(sources.describe_form(form))
    assert "`variable`" in text and "StringListArrayWidget" in text and "a, b, c" in text
    assert "`leadtime_hour`" in text and "0, 24" in text
    assert "2024-03-01" in text


def test_a_form_of_an_unexpected_shape_is_reported_not_raised():
    assert "no widgets" in "\n".join(sources.describe_form({"unexpected": 1}))
