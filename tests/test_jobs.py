import threading
import time
from pathlib import Path
import pytest
from core.errors import DownloadCancelled, JobConflictError, NetworkError
from core.jobs import JobRegistry, JobState


def make_registry():
    return JobRegistry(history_max=3)


def test_successful_job_reaches_completed(tmp_path):
    reg = make_registry()
    out = tmp_path / "done.mp4"
    out.write_text("x")

    def runner(rep):
        rep.on_progress({"status": "downloading", "downloaded_bytes": 50,
                         "total_bytes": 100, "speed": 1000.0, "eta": 3})
        return out

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=100, runner=runner)
    reg.wait(job_id, timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["state"] == JobState.COMPLETED
    assert snap["percent"] == 100.0
    assert snap["output_path"] == str(out)
    assert snap["error"] is None


def test_second_job_is_rejected_with_conflict():
    reg = make_registry()
    gate = threading.Event()

    def slow(rep):
        gate.wait(timeout=5)
        return Path("x")

    first = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=slow)
    with pytest.raises(JobConflictError):
        reg.start(url="u2", format_key="k", title="T2", expected_total=1, runner=slow)
    gate.set()
    reg.wait(first, timeout=5)


def test_job_can_start_after_the_previous_one_finishes(tmp_path):
    reg = make_registry()
    out = tmp_path / "a.mp4"
    out.write_text("x")
    first = reg.start(url="u", format_key="k", title="T", expected_total=1,
                      runner=lambda rep: out)
    reg.wait(first, timeout=5)
    second = reg.start(url="u", format_key="k", title="T2", expected_total=1,
                       runner=lambda rep: out)
    reg.wait(second, timeout=5)
    assert reg.snapshot(second)["state"] == JobState.COMPLETED


def test_progress_is_reported():
    reg = make_registry()
    seen = threading.Event()

    def runner(rep):
        rep.on_progress({"status": "downloading", "downloaded_bytes": 25,
                         "total_bytes": 100, "speed": 2048.0, "eta": 10})
        seen.set()
        time.sleep(0.05)
        return Path("x")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=100, runner=runner)
    seen.wait(timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["downloaded_bytes"] == 25
    assert snap["percent"] == pytest.approx(25.0)
    assert snap["speed"] == 2048.0
    reg.wait(job_id, timeout=5)


def test_cancel_sets_the_event_and_ends_cancelled():
    reg = make_registry()
    started = threading.Event()

    def runner(rep):
        started.set()
        for _ in range(200):
            if rep.cancel.is_set():
                raise DownloadCancelled()
            time.sleep(0.01)
        return Path("x")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    started.wait(timeout=5)
    reg.cancel(job_id)
    reg.wait(job_id, timeout=5)
    assert reg.snapshot(job_id)["state"] == JobState.CANCELLED


def test_cancel_during_postprocessing_reports_cancelling_then_cancelled():
    reg = make_registry()
    in_pp = threading.Event()
    release = threading.Event()

    def runner(rep):
        rep.set_phase(JobState.MERGING, "Merging video and audio")
        in_pp.set()
        release.wait(timeout=5)
        if rep.cancel.is_set():
            raise DownloadCancelled()
        return Path("x")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    in_pp.wait(timeout=5)
    reg.cancel(job_id)
    assert reg.snapshot(job_id)["state"] == JobState.CANCELLING
    assert "cancel" in reg.snapshot(job_id)["phase"].lower()
    release.set()
    reg.wait(job_id, timeout=5)
    assert reg.snapshot(job_id)["state"] == JobState.CANCELLED


def test_failure_records_the_typed_error():
    reg = make_registry()

    def runner(rep):
        raise NetworkError("Couldn't reach YouTube.")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    reg.wait(job_id, timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["state"] == JobState.FAILED
    assert snap["error"]["code"] == "NETWORK_ERROR"
    assert snap["error"]["hint"]


def test_unexpected_exception_is_still_reported():
    reg = make_registry()

    def runner(rep):
        raise ZeroDivisionError("boom")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    reg.wait(job_id, timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["state"] == JobState.FAILED
    assert "boom" in snap["error"]["message"]


def test_active_snapshot_is_none_when_idle(tmp_path):
    reg = make_registry()
    assert reg.active_snapshot() is None
    out = tmp_path / "a.mp4"
    out.write_text("x")
    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1,
                       runner=lambda rep: out)
    reg.wait(job_id, timeout=5)
    assert reg.active_snapshot() is None


def test_history_is_capped(tmp_path):
    reg = make_registry()  # history_max=3
    out = tmp_path / "a.mp4"
    out.write_text("x")
    ids = []
    for _ in range(5):
        job_id = reg.start(url="u", format_key="k", title="T", expected_total=1,
                           runner=lambda rep: out)
        reg.wait(job_id, timeout=5)
        ids.append(job_id)
    assert reg.snapshot(ids[0]) is None
    assert reg.snapshot(ids[-1]) is not None


def test_cancelling_a_finished_job_is_a_noop(tmp_path):
    reg = make_registry()
    out = tmp_path / "a.mp4"
    out.write_text("x")
    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1,
                       runner=lambda rep: out)
    reg.wait(job_id, timeout=5)
    assert reg.cancel(job_id)["state"] == JobState.COMPLETED


def test_snapshot_of_unknown_job_is_none():
    assert make_registry().snapshot("nope") is None
