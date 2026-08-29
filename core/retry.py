"""Riding out a flaky connection instead of throwing the download away.

yt-dlp will retry a broken transfer, but only if you hand it a delay
function. With none set its sleep is `None`, so ten retries burn through in
milliseconds and a two-second Wi-Fi blip kills a download that was 90% done.
"""
from __future__ import annotations

import re
import threading
import time

from core.errors import DownloadCancelled

# 1, 2, 4, 8, 15, 15, ... Doubling past a quarter of a minute just makes the
# app look hung, and 30 attempts at that cap is about six minutes of grace.
BACKOFF_CAP_SECONDS = 15
NETWORK_RETRIES = 30
_SLICE_SECONDS = 0.2

# "[download] Got error: <reason>. Retrying (3/30)..."  and the fragment
# variant, "... Retrying fragment 12 (3/30)...".
_RETRY_RE = re.compile(r"Retrying[^(]*\((\d+)/(\d+)\)")


def backoff_delay(attempt: int, cap: int = BACKOFF_CAP_SECONDS) -> float:
    """Seconds to wait before a 0-based retry attempt."""
    return float(min(2 ** max(0, attempt), cap))


class RetryWatcher:
    """A yt-dlp logger that turns retry chatter into progress events.

    Retries never reach `progress_hooks`, so without this the bar simply
    freezes and there is no way to tell a stalled download from a dead one.
    The same object supplies the sleep function, which is why the countdown
    it reports and the wait it performs can't drift apart.
    """

    def __init__(self, on_progress, cancel: threading.Event | None = None,
                 cap: int = BACKOFF_CAP_SECONDS) -> None:
        self._on_progress = on_progress
        self._cancel = cancel if cancel is not None else threading.Event()
        self._cap = cap
        self.attempt = 0
        self.total = 0

    # ---- yt-dlp's logger protocol ----

    def debug(self, message: str) -> None:
        self._note(message)

    def info(self, message: str) -> None:
        self._note(message)

    def warning(self, message: str) -> None:
        self._note(message)

    def error(self, message: str) -> None:
        # A fatal error arrives as a raised DownloadError too, and that is
        # what gets classified. Logging it again would double-report.
        pass

    def _note(self, message: str) -> None:
        match = _RETRY_RE.search(message or "")
        if not match:
            return
        self.attempt, self.total = int(match.group(1)), int(match.group(2))
        self._on_progress({
            "status": "retrying",
            "attempt": self.attempt,
            "total": self.total,
            "delay": backoff_delay(self.attempt - 1, self._cap),
        })

    # ---- yt-dlp's retry_sleep_functions protocol ----

    def sleep(self, n: int) -> int:
        """Wait out the backoff here so a cancel isn't stuck behind it.

        yt-dlp would happily sleep for us, but it does so in one
        uninterruptible call — pressing cancel would then appear to do
        nothing for up to fifteen seconds. Returning 0 tells it the waiting
        is already done.
        """
        deadline = time.monotonic() + backoff_delay(n, self._cap)
        while time.monotonic() < deadline:
            if self._cancel.is_set():
                raise DownloadCancelled()
            time.sleep(_SLICE_SECONDS)
        return 0
