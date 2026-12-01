"""Fetching CAMS without waiting on the ADS queue: requests are remembered in `pending.json`,
collected on a later run, and reduced to saved 0.5 degree days (milestone 28).

The ADS is not reachable from the sandbox this was written in, so it is a fake with a queue.
"""

import json
import shutil
from datetime import date, timedelta

import numpy as np
import pytest
from _cams import cams_file

from pipeline import bio


def days(first, n):
    return [first + timedelta(days=k) for k in range(n)]


# The keys of the dataset's form, as the live probe printed it (run 46473592385, 2026-11-30). The
# first production run sent `time`, which is not among them, and was refused: a fake that took
# any request let that through.
FORM_KEYS = {"variable", "pressure_level", "model_level", "date", "leadtime_hour", "area",
             "data_format"}  # fmt: skip


class Job:
    def __init__(self, request_id, request, polls_until_done, outcome, reason=""):
        self.request_id, self.request = request_id, request
        self.polls, self.outcome, self.reason = polls_until_done, outcome, reason
        self.seen = 0
        self.done = False  # the result has been downloaded: it no longer counts as queued

    @property
    def status(self):
        self.seen += 1
        if self.outcome != "successful":
            return self.outcome if self.seen > self.polls else "accepted"
        return "successful" if self.seen > self.polls else "accepted"


class FakeQueue:
    """An ADS with a queue: a request is `accepted` for `polls_until_done` polls, then done."""

    def __init__(
        self, tmp_path, polls_until_done=1, outcome="successful", max_days=None, max_queued=None
    ):
        self.tmp, self.polls, self.outcome = tmp_path, polls_until_done, outcome
        self.max_days = max_days  # a request for more days is rejected, as a cost limit would
        # The real ADS rejects a request while another of the account's is still queued
        # (docs/DECISIONS.md, 2026-12-01): "Maximum number queued requests for this dataset has
        # been reached". `None` leaves the fake lax, for tests that are not about the limit.
        self.max_queued = max_queued
        self.jobs: dict[str, Job] = {}
        self.submitted: list[dict] = []
        self.submit_error: Exception | None = None
        self.download_error: Exception | None = None
        self.bad_file = False
        self.scale = 1.0  # the synthetic files' flux scale

    def submit(self, collection, request):
        assert collection == "cams-global-greenhouse-gas-forecasts"
        if self.submit_error:
            raise self.submit_error
        unknown = set(request) - FORM_KEYS
        if unknown:
            raise ValueError(f"400: invalid request: Invalid key name: {sorted(unknown)}")
        outcome, reason = self.outcome, "request too large (fake)"
        if self.max_days is not None and len(request_days(request)) > self.max_days:
            outcome, reason = "rejected", f"request too large: more than {self.max_days} days"
        waiting = [j for j in self.jobs.values() if j.outcome == "successful" and not j.done]
        if self.max_queued is not None and len(waiting) >= self.max_queued:
            outcome = "rejected"
            reason = (
                "The job has been rejected Maximum number queued requests for this dataset has "
                "been reached. Please configure your scripts to request data sequentially"
            )
        job = Job(f"job-{len(self.jobs) + 1}", request, self.polls, outcome, reason)
        self.jobs[job.request_id] = job
        self.submitted.append(request)
        return job

    def get_remote(self, request_id):
        job = self.jobs[request_id]
        queue = self

        class Remote:
            status = property(lambda self: job.status)

            @property
            def results_ready(self):  # as the real client: a failed job raises its error
                if job.outcome in ("failed", "rejected"):
                    raise RuntimeError(f"{job.outcome}: {job.reason} contact me@example.org")
                return job.outcome == "successful"

            json = property(lambda self: {"metadata": {"log": [["2026-12-01T09:00", "queue: x"]]}})

            def download(self, target):
                job.done = True
                if queue.download_error:
                    raise queue.download_error
                if queue.bad_file:
                    open(target, "wb").write(b"not a netcdf")
                    return target
                first, last = (date.fromisoformat(x) for x in job.request["date"][0].split("/"))
                n = (last - first).days + 1
                where = queue.tmp / f"{request_id}.nc"
                path, _, _ = cams_file(where, days(first, n), scale=queue.scale)
                shutil.copy(path, target)
                return target

        return Remote()


def request_days(request):
    first, last = (date.fromisoformat(x) for x in request["date"][0].split("/"))
    return days(first, (last - first).days + 1)


# ---- what to ask for ---------------------------------------------------------------------


def test_missing_days_are_planned_as_runs_of_consecutive_days_newest_first():
    missing = days(date(2026, 11, 1), 3) + days(date(2026, 11, 10), 2) + [date(2026, 11, 20)]
    chunks = bio.plan_chunks(missing, chunk_days=10)
    assert chunks == [
        [date(2026, 11, 20)],
        [date(2026, 11, 10), date(2026, 11, 11)],
        days(date(2026, 11, 1), 3),
    ]


def test_a_long_run_is_cut_into_chunks_of_at_most_chunk_days_newest_first():
    chunks = bio.plan_chunks(days(date(2026, 10, 1), 25), chunk_days=10)
    assert [len(c) for c in chunks] == [10, 10, 5]
    assert chunks[0][-1] == date(2026, 10, 25) and chunks[-1][0] == date(2026, 10, 1)
    assert all(c == sorted(c) for c in chunks)


def test_a_request_is_30_days_because_the_queue_not_the_work_is_what_costs_time():
    # 2026-12-01: 37-40 s to run a 10-day request, 5 min to 3 h 44 min to wait for its turn
    assert bio.CHUNK_DAYS == 30
    assert [len(c) for c in bio.plan_chunks(days(date(2026, 1, 1), 30))] == [30]
    assert [len(c) for c in bio.plan_chunks(days(date(2026, 1, 1), 31))] == [30, 1]
    window = bio.plan_chunks(days(date(2026, 1, 1), 125))
    assert len(window) == 5 and window[0][-1] == date(2026, 5, 5)  # the newest 30 days first
    # 30 days of three fluxes cost 180 of the ADS's 10 000 fields: the size limit is far off
    assert 30 * 3 * 2 < 10_000


def test_nothing_missing_plans_nothing():
    assert bio.plan_chunks([], chunk_days=10) == []


def test_cams_starts_in_march_2024():
    assert bio.CAMS_START == date(2024, 3, 1)


# ---- one pass ----------------------------------------------------------------------------


def test_the_ads_takes_one_queued_request_at_a_time():
    # two at once were both rejected on 2026-12-01 ("request data sequentially")
    assert bio.MAX_QUEUED == 1


def test_a_first_pass_submits_at_most_two_requests_newest_first_and_does_not_wait(tmp_path):
    ads = FakeQueue(tmp_path)
    wanted = days(date(2026, 10, 1), 35)
    result = bio.advance(ads, wanted, tmp_path / "state", max_queued=2, chunk_days=10)
    assert len(ads.submitted) == 2 and len(result.submitted) == 2
    first = [request_days(r) for r in ads.submitted]
    assert first[0][-1] == date(2026, 11, 4)  # the newest day is in the first request
    assert first[0][0] == date(2026, 10, 26) and first[1][-1] == date(2026, 10, 25)
    assert result.saved == []
    assert all(j.seen == 0 for j in ads.jobs.values())  # nothing was polled: it just submitted


def test_a_request_asks_for_the_three_fluxes_over_its_days_and_nothing_else(tmp_path):
    ads = FakeQueue(tmp_path)
    bio.advance(ads, days(date(2026, 11, 1), 3), tmp_path / "state")
    (request,) = ads.submitted
    assert request == bio.build_request(days(date(2026, 11, 1), 3))
    assert len(request["variable"]) == 3  # production, respiration and the net exchange
    assert "net_ecosystem_exchange" in json.dumps(request)  # `bio_nee` is CAMS's own
    assert "coefficient" not in json.dumps(request)  # the probe's extra is not asked for


def test_the_pending_requests_are_remembered_on_disk(tmp_path):
    ads = FakeQueue(tmp_path)
    state = tmp_path / "state"
    bio.advance(ads, days(date(2026, 11, 1), 3), state)
    pending = json.loads((state / "pending.json").read_text())
    assert list(pending) == ["job-1"]
    assert pending["job-1"]["days"] == ["2026-11-01", "2026-11-02", "2026-11-03"]


def test_a_later_pass_collects_a_finished_request_and_saves_its_days(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 3)
    bio.advance(ads, wanted, state)  # submits
    result = bio.advance(ads, wanted, state)  # collects
    assert sorted(result.saved) == wanted
    for d in wanted:
        fields = bio.load_saved(state / f"{d.isoformat()}.npz")
        assert fields["gpp"].shape == (360, 720) and fields["gpp"].max() > 0
        assert fields["reco"].min() >= 0  # the source's sign is already flipped
    assert json.loads((state / "pending.json").read_text()) == {}
    assert not any((state / "raw").glob("*"))  # the download is deleted once reduced


def test_each_saved_day_has_its_own_totals(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 2)
    bio.advance(ads, wanted, state)
    bio.advance(ads, wanted, state)
    a = bio.load_saved(state / "2026-11-01.npz")["gpp"]
    b = bio.load_saved(state / "2026-11-02.npz")["gpp"]
    np.testing.assert_allclose(b, 2 * a, rtol=1e-4)  # the synthetic second day is twice the first


def test_a_request_still_in_the_queue_stays_pending_and_blocks_new_ones(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=5)
    state = tmp_path / "state"
    wanted = days(date(2026, 10, 1), 30)
    bio.advance(ads, wanted, state, max_queued=2, chunk_days=10)
    result = bio.advance(ads, wanted, state, max_queued=2, chunk_days=10)
    assert len(ads.submitted) == 2  # two are waiting, so no third is submitted
    assert set(result.pending) == {"job-1", "job-2"} and result.saved == []


def test_a_finished_request_makes_room_for_the_next_in_the_same_pass(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0)
    state = tmp_path / "state"
    wanted = days(date(2026, 10, 1), 30)
    bio.advance(ads, wanted, state, max_queued=1, chunk_days=10)  # submits the newest 10
    result = bio.advance(ads, wanted, state, max_queued=1, chunk_days=10)
    assert len(result.saved) == 10 and len(ads.submitted) == 2  # collected, then submitted next
    assert set(request_days(ads.submitted[1])) == set(days(date(2026, 10, 11), 10))


def test_days_already_saved_or_already_requested_are_not_asked_for_again(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=5)
    state = tmp_path / "state"
    zeros = np.zeros((360, 720))
    bio.save_day(state / "2026-11-03.npz", {"gpp": zeros, "reco": zeros})
    wanted = days(date(2026, 11, 1), 5)
    bio.advance(ads, wanted, state, max_queued=2, chunk_days=10)
    asked = [d for r in ads.submitted for d in request_days(r)]
    assert date(2026, 11, 3) not in asked  # saved already
    n = len(ads.submitted)
    bio.advance(ads, wanted, state, max_queued=2, chunk_days=10)
    assert len(ads.submitted) == n  # what is queued is not requested again


def test_days_in_the_store_count_as_saved(tmp_path):
    ads = FakeQueue(tmp_path)
    wanted = days(date(2026, 11, 1), 3)
    have = {date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3)}
    result = bio.advance(ads, wanted, tmp_path / "state", have=have)
    assert ads.submitted == [] and result.submitted == []


def test_days_before_the_archive_starts_are_never_requested(tmp_path):
    ads = FakeQueue(tmp_path)
    bio.advance(ads, [date(2024, 2, 28), date(2024, 3, 1), date(2024, 3, 2)], tmp_path / "state")
    (request,) = ads.submitted
    assert request_days(request) == [date(2024, 3, 1), date(2024, 3, 2)]


# ---- when things go wrong ----------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["failed", "rejected", "dismissed"])
def test_a_failed_request_is_forgotten_and_its_days_are_requested_again(tmp_path, outcome):
    ads = FakeQueue(tmp_path, polls_until_done=0, outcome=outcome)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 3)
    bio.advance(ads, wanted, state, max_queued=1)
    result = bio.advance(ads, wanted, state, max_queued=1)
    assert result.saved == [] and "job-1" in result.failed
    assert len(ads.submitted) == 2  # the days are asked for again, in smaller pieces
    assert request_days(ads.submitted[0]) == wanted
    assert request_days(ads.submitted[1]) == [wanted[-1]]  # half of 3, newest first


def test_an_expired_result_is_forgotten_so_its_days_are_requested_again(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 2)
    bio.advance(ads, wanted, state, max_queued=1)
    ads.download_error = OSError("404: result expired")
    result = bio.advance(ads, wanted, state, max_queued=1)
    assert "job-1" in result.failed and "expired" in result.failed["job-1"]
    assert len(ads.submitted) == 2


def test_a_file_that_cannot_be_read_is_reported_and_does_not_stop_the_run(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 2)
    bio.advance(ads, wanted, state, max_queued=1)
    ads.bad_file = True
    result = bio.advance(ads, wanted, state, max_queued=1)
    assert "job-1" in result.failed and result.saved == []
    assert not any((state / "raw").glob("*"))  # the bad download is not left behind


def test_a_rejected_submission_is_reported_and_the_pass_carries_on(tmp_path):
    ads = FakeQueue(tmp_path)
    ads.submit_error = ValueError("400: invalid date")
    result = bio.advance(ads, days(date(2026, 11, 1), 3), tmp_path / "state")
    assert result.submitted == [] and any("invalid date" in m for m in result.failed.values())
    assert json.loads((tmp_path / "state" / "pending.json").read_text()) == {}


def test_a_crash_after_submitting_still_leaves_the_ids_on_disk(tmp_path):
    ads = FakeQueue(tmp_path)
    state = tmp_path / "state"
    calls = {"n": 0}
    real = ads.submit

    def flaky(collection, request):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt  # not an Exception: the run is killed
        return real(collection, request)

    ads.submit = flaky
    with pytest.raises(KeyboardInterrupt):
        bio.advance(ads, days(date(2026, 10, 1), 30), state, max_queued=2, chunk_days=10)
    assert list(json.loads((state / "pending.json").read_text())) == ["job-1"]


# ---- a rejection says why, halves the request, and is not repeated forever ---------------


def run_passes(ads, wanted, state, n, **kw):
    results = []
    for _ in range(n):
        results.append(bio.advance(ads, wanted, state, **kw))
    return results


def test_a_rejection_reports_the_ads_reason_and_scrubs_e_mail_addresses(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0, outcome="rejected")
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 3)
    logged = []
    bio.advance(ads, wanted, state, max_queued=1, log=logged.append)
    result = bio.advance(ads, wanted, state, max_queued=1, log=logged.append)
    why = result.failed["job-1"]
    assert "rejected" in why and "request too large" in why and "2026-11-01..2026-11-03" in why
    assert "me@example.org" not in why and "<email>" in why
    assert any("request too large" in m for m in logged)


def test_a_rejection_halves_the_days_per_request_down_to_one(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0, max_days=2)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 8)
    sizes = []
    for _ in range(8):
        bio.advance(ads, wanted, state, max_queued=1, chunk_days=8)
        sizes.append(len(request_days(ads.submitted[-1])))
    assert sizes[:3] == [8, 4, 2]  # rejected at 8 and 4, then it fits
    assert json.loads((state / "history.json").read_text())["chunk_days"] == 2
    assert len(list(state.glob("2026-11-*.npz"))) == 8  # everything arrived in the end


def test_the_halved_size_is_remembered_between_runs(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0, max_days=5)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 10)
    bio.advance(ads, wanted, state, max_queued=1, chunk_days=10)
    bio.advance(ads, wanted, state, max_queued=1, chunk_days=10)  # sees the rejection
    assert [len(request_days(r)) for r in ads.submitted] == [10, 5]
    again = FakeQueue(tmp_path / "other", polls_until_done=0)  # a new runner, the state restored
    bio.advance(again, wanted, state, max_queued=1, chunk_days=10)
    assert all(len(request_days(r)) <= 5 for r in again.submitted)


def test_an_identical_rejected_request_is_not_submitted_a_third_time(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0, outcome="rejected")
    state = tmp_path / "state"
    wanted = [date(2026, 11, 1)]  # one day: cannot be halved
    results = run_passes(ads, wanted, state, 6, max_queued=1)
    assert len(ads.submitted) == bio.REJECTION_LIMIT == 2
    assert any("given up" in why for why in results[-1].failed.values())
    assert not any(bio.advance(ads, wanted, state).submitted for _ in range(2))


def test_deleting_the_history_lets_a_given_up_day_be_tried_again(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0, outcome="rejected")
    state = tmp_path / "state"
    wanted = [date(2026, 11, 1)]
    run_passes(ads, wanted, state, 5, max_queued=1)
    (state / "history.json").unlink()
    bio.advance(ads, wanted, state, max_queued=1)
    assert len(ads.submitted) == 3


def test_a_corrupt_history_is_ignored(tmp_path):
    ads = FakeQueue(tmp_path)
    state = tmp_path / "state"
    state.mkdir()
    (state / "history.json").write_text("{not json")
    bio.advance(ads, days(date(2026, 11, 1), 3), state)
    assert len(ads.submitted) == 1


# ---- the queue limit: one request at a time, not a reason to halve ------------------------


def test_the_default_asks_for_one_request_at_a_time_and_the_strict_fake_accepts_it(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=3, max_queued=1)
    state = tmp_path / "state"
    wanted = days(date(2026, 10, 1), 30)
    for _ in range(3):
        result = bio.advance(ads, wanted, state)
    assert len(ads.submitted) == 1 and result.failed == {}


def test_two_at_once_are_both_rejected_by_the_strict_fake(tmp_path):
    # the production failure, reproduced: this is why the limit is one
    ads = FakeQueue(tmp_path, polls_until_done=2, max_queued=1)
    state = tmp_path / "state"
    wanted = days(date(2026, 10, 1), 30)
    bio.advance(ads, wanted, state, max_queued=2, chunk_days=10)
    assert [j.outcome for j in ads.jobs.values()] == ["successful", "rejected"]


def test_a_queue_limit_rejection_does_not_halve_the_request_or_count_against_the_day(tmp_path):
    ads = FakeQueue(tmp_path, polls_until_done=0, max_queued=1)
    state = tmp_path / "state"
    wanted = days(date(2026, 11, 1), 10)
    ads.jobs["other"] = Job("other", {}, 99, "successful")  # someone else's job is queued
    bio.advance(ads, wanted, state, max_queued=1, chunk_days=10)
    result = bio.advance(ads, wanted, state, max_queued=1, chunk_days=10)  # sees the rejection
    path = state / "history.json"
    history = json.loads(path.read_text()) if path.exists() else {}
    assert "chunk_days" not in history and not history.get("rejected")
    assert result.failed == {}  # transient: not an error of the run
    assert len(request_days(ads.submitted[-1])) == 10  # asked again at full size
