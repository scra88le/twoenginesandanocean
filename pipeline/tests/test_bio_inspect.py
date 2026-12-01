"""The diagnostic that reads the ADS's side of the bio job's requests (Check sources,
`--inspect-cams`): status, reason, and the cost estimate by request size."""

from pipeline import sources


class _Jobs:
    request_ids = ["rej-1", "ok-1"]


class _Remote:
    def __init__(self, status, reason=""):
        self._status, self._reason = status, reason

    @property
    def json(self):
        return {
            "status": self._status,
            "processID": "cams-global-greenhouse-gas-forecasts",
            "created": "2026-12-01T09:18:03",
            "metadata": {
                "request": {"ids": {"date": ["2026-11-15/2026-11-24"]}},
                "log": [["2026-12-01T09:18:04", "job rejected for someone@example.org"]],
            },
        }

    @property
    def results_ready(self):
        if self._status in ("rejected", "failed"):
            raise RuntimeError(self._reason)
        return True


class _Ads:
    def __init__(self, invalid_over=None):
        self.invalid_over = invalid_over
        self.listed = 0
        self.estimated = []
        self.submitted = []

    def check_authentication(self):
        return {"email": "someone@example.org", "id": 7}  # must never reach the report

    def get_jobs(self, limit=None, sortby=None):
        self.listed += 1
        return _Jobs()

    def get_remote(self, rid):
        return _Remote("rejected", "request too large: 40 fields over 30") if rid.startswith(
            "rej"
        ) else _Remote("successful")

    def estimate_costs(self, collection, request):
        self.estimated.append(request)
        first, last = request["date"][0].split("/")
        n = int(last[-2:]) - int(first[-2:]) + 1
        return {"cost": 4 * n, "limit": 30, "request_is_valid": 4 * n <= 30}

    def submit(self, *a, **k):  # the diagnostic must never queue anything
        self.submitted.append((a, k))


def test_it_reports_the_reason_of_a_rejected_request_and_hides_the_account():
    text = "\n".join(sources.inspect_cams(_Ads(), ["rej-1"]))
    assert "rej-1" in text and "rejected" in text and "request too large: 40 fields" in text
    assert "someone@example.org" not in text and "<email>" in text


def test_without_ids_it_reads_the_accounts_newest_jobs():
    ads = _Ads()
    text = "\n".join(sources.inspect_cams(ads))
    assert ads.listed == 1 and "rej-1" in text and "ok-1" in text


def test_it_prints_the_cost_estimate_of_requests_of_each_size_and_submits_nothing():
    ads = _Ads()
    text = "\n".join(sources.inspect_cams(ads, ["ok-1"], sizes=(1, 5, 10)))
    assert [len(r["date"]) for r in ads.estimated] == [1, 1, 1]
    for n in (1, 5, 10):
        assert f"estimate for {n} day(s)" in text
    assert '"request_is_valid": false' in text  # the 10-day request, over the limit
    assert ads.submitted == []


def test_a_bad_key_is_reported_not_raised():
    class Bad(_Ads):
        def check_authentication(self):
            raise RuntimeError("401 Unauthorized for someone@example.org")

    text = "\n".join(sources.inspect_cams(Bad()))
    assert "authentication: ERROR" in text and "someone@example.org" not in text


def test_the_report_is_part_of_check_sources_only_when_asked():
    titles = [t for t, _ in sources.default_checks()]
    assert not any("CAMS requests" in t for t in titles)
    titles = [t for t, _ in sources.default_checks(cams_inspect=lambda: ["- x"])]
    assert any("CAMS requests" in t for t in titles)
