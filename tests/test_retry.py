import threading
import time

import pytest

from core.errors import DownloadCancelled
from core.retry import BACKOFF_CAP_SECONDS, RetryWatcher, backoff_delay


def test_backoff_doubles_then_flattens_at_the_cap():
    assert [backoff_delay(n) for n in range(6)] == [1.0, 2.0, 4.0, 8.0, 15.0, 15.0]
    assert backoff_delay(50) == BACKOFF_CAP_SECONDS


def test_a_retry_line_becomes_a_progress_event():
    seen = []
    watcher = RetryWatcher(seen.append)
    watcher.debug("[download] Got error: Connection reset. Retrying (3/30)...")
    assert seen == [{"status": "retrying", "attempt": 3, "total": 30, "delay": 4.0}]


def test_the_fragment_wording_is_recognised_too():
    seen = []
    RetryWatcher(seen.append).debug(
        "[download] Got error: timed out. Retrying fragment 12 (1/30)...")
    assert seen[0]["attempt"] == 1


def test_ordinary_chatter_is_not_reported_as_a_retry():
    seen = []
    watcher = RetryWatcher(seen.append)
    watcher.debug("[download] Destination: download.f137.mp4")
    watcher.info("[info] Downloading 1 format(s): 137+251")
    watcher.error("ERROR: something broke")
    assert seen == []


def test_sleep_waits_and_tells_yt_dlp_not_to_sleep_again():
    watcher = RetryWatcher(lambda _s: None)
    started = time.monotonic()
    assert watcher.sleep(n=0) == 0
    assert 0.9 <= time.monotonic() - started < 2.0


def test_cancelling_during_the_backoff_stops_it_immediately():
    cancel = threading.Event()
    watcher = RetryWatcher(lambda _s: None, cancel)
    threading.Timer(0.3, cancel.set).start()

    started = time.monotonic()
    with pytest.raises(DownloadCancelled):
        watcher.sleep(n=5)          # would otherwise wait the full 15s cap
    assert time.monotonic() - started < 2.0
