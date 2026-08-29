"""One download at a time, with honest progress and a cancel that works.

Nothing here knows about yt-dlp: the caller supplies a runner. That is what
makes this file testable in milliseconds with no network.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from core.errors import (
    DownloadCancelled, DownloaderError, JobConflictError, NetworkError,
)

log = logging.getLogger(__name__)


class JobState(str, Enum):
    QUEUED = "queued"
    PROBING = "probing"
    DOWNLOADING = "downloading"
    MERGING = "merging"
    CONVERTING = "converting"
    FINALIZING = "finalizing"
    COMPLETED = "completed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    FAILED = "failed"


TERMINAL_STATES = frozenset({JobState.COMPLETED, JobState.CANCELLED, JobState.FAILED})
_POSTPROCESS_STATES = frozenset({JobState.MERGING, JobState.CONVERTING, JobState.FINALIZING})


@dataclass
class Job:
    id: str
    url: str
    format_key: str
    title: str
    expected_total: int | None
    state: JobState = JobState.QUEUED
    phase: str = "Starting"
    downloaded_bytes: int = 0
    finished_bytes: int = 0
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | None = None
    output_path: str | None = None
    filename: str | None = None
    error: dict | None = None
    retrying: bool = False
    # Set when the connection dropped rather than the video being unusable:
    # the staged bytes survive and a Resume picks up where this left off.
    resumable: bool = False
    # Which staging folder the job owns. A resumed job inherits the failed
    # job's key so yt-dlp finds the partial file it left there.
    resume_key: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None


class JobReporter:
    """The handle a runner gets. Deliberately tiny."""

    def __init__(self, registry: "JobRegistry", job_id: str, cancel: threading.Event) -> None:
        self._registry = registry
        self.job_id = job_id
        self.cancel = cancel

    def on_progress(self, status: dict) -> None:
        self._registry._apply_progress(self.job_id, status)

    def set_phase(self, state: JobState, phase: str) -> None:
        self._registry._set_phase(self.job_id, state, phase)


class JobRegistry:
    def __init__(self, history_max: int = 20) -> None:
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._active_id: str | None = None
        self._cancels: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        self.history_max = history_max

    # ---------- public ----------

    def start(self, *, url: str, format_key: str, title: str,
              expected_total: int | None, runner: Callable[[JobReporter], Path],
              resume_key: str | None = None) -> str:
        with self._lock:
            if self._active_id is not None:
                active = self._jobs[self._active_id]
                raise JobConflictError(
                    f'Already downloading "{active.title}". '
                    "Only one download runs at a time."
                )
            job_id = uuid.uuid4().hex[:12]
            self._jobs[job_id] = Job(id=job_id, url=url, format_key=format_key,
                                     title=title, expected_total=expected_total,
                                     resume_key=resume_key or job_id)
            self._active_id = job_id
            cancel = threading.Event()
            self._cancels[job_id] = cancel

        thread = threading.Thread(target=self._run, args=(job_id, runner, cancel),
                                  name=f"download-{job_id}", daemon=True)
        self._threads[job_id] = thread
        thread.start()
        return job_id

    def snapshot(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return self._snapshot_locked(job) if job else None

    def active_snapshot(self) -> dict | None:
        with self._lock:
            if self._active_id is None:
                return None
            return self._snapshot_locked(self._jobs[self._active_id])

    def cancel(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.state in TERMINAL_STATES:
                return self._snapshot_locked(job)
            event = self._cancels.get(job_id)
            in_postprocess = job.state in _POSTPROCESS_STATES
            job.state = JobState.CANCELLING
            job.phase = ("Cancelling — finishing up first" if in_postprocess
                         else "Cancelling")
            snap = self._snapshot_locked(job)
        if event:
            event.set()
        return snap

    def wait(self, job_id: str, timeout: float = 10.0) -> None:
        """Test helper. Not used by the web layer."""
        thread = self._threads.get(job_id)
        if thread:
            thread.join(timeout)

    # ---------- internals ----------

    def _run(self, job_id: str, runner: Callable[[JobReporter], Path],
             cancel: threading.Event) -> None:
        reporter = JobReporter(self, job_id, cancel)
        self._set_phase(job_id, JobState.DOWNLOADING, "Starting download")
        try:
            path = runner(reporter)
        except DownloadCancelled:
            self._finish(job_id, JobState.CANCELLED, "Cancelled")
        except DownloaderError as exc:
            self._finish(job_id, JobState.FAILED, exc.user_message,
                         error=exc.to_dict(), resumable=isinstance(exc, NetworkError))
        except Exception:  # never let a worker die silently
            # The class name and repr of a Python exception mean nothing to
            # the person watching the bar. They belong in the log.
            log.exception("download job %s failed unexpectedly", job_id)
            self._finish(job_id, JobState.FAILED, "Something went wrong", error={
                "code": "INTERNAL_ERROR",
                "message": "Something went wrong and the download stopped.",
                "hint": "Try again. If it keeps happening, restart the app.",
            })
        else:
            if cancel.is_set():
                self._finish(job_id, JobState.CANCELLED, "Cancelled")
            else:
                self._finish(job_id, JobState.COMPLETED, "Done", output=path)

    def _apply_progress(self, job_id: str, status: dict) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state in TERMINAL_STATES:
                return
            kind = status.get("status")
            if kind == "downloading":
                if job.state == JobState.QUEUED:
                    job.state = JobState.DOWNLOADING
                job.retrying = False
                if job.state == JobState.DOWNLOADING:
                    job.phase = _download_phase(status)
                job.downloaded_bytes = int(status.get("downloaded_bytes") or 0)
                total = status.get("total_bytes") or status.get("total_bytes_estimate")
                job.total_bytes = int(total) if total else job.total_bytes
                job.speed = status.get("speed")
                job.eta = status.get("eta")
                job.filename = _basename(status.get("filename")) or job.filename
            elif kind == "finished":
                job.finished_bytes += int(status.get("total_bytes")
                                          or status.get("downloaded_bytes") or 0)
                job.downloaded_bytes = 0
            elif kind == "retrying":
                # The transfer is stalled, not dead. Freeze the bar where it
                # is and say so, rather than leaving it looking hung.
                if job.state != JobState.CANCELLING:
                    job.retrying = True
                    job.phase = (f"No connection — retrying "
                                 f"({status.get('attempt')}/{status.get('total')})")
                job.speed = None
                job.eta = None
            elif kind == "postprocessing":
                name = (status.get("postprocessor") or "").lower()
                if job.state != JobState.CANCELLING:
                    job.state = (JobState.CONVERTING if "extractaudio" in name
                                 else JobState.MERGING)
                    job.phase = ("Converting to MP3" if "extractaudio" in name
                                 else "Merging video and audio")
                job.speed = None
                job.eta = None

    def _set_phase(self, job_id: str, state: JobState, phase: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state in TERMINAL_STATES:
                return
            if job.state == JobState.CANCELLING:
                return  # a cancel in flight owns the label
            job.state = state
            job.phase = phase

    def _finish(self, job_id: str, state: JobState, phase: str, *,
                output: Path | None = None, error: dict | None = None,
                resumable: bool = False) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.state = state
                job.phase = phase
                job.error = error
                job.retrying = False
                job.resumable = resumable
                job.finished_at = time.time()
                if output is not None:
                    job.output_path = str(output)
                    job.filename = Path(output).name
            if self._active_id == job_id:
                self._active_id = None
            self._cancels.pop(job_id, None)
            self._evict_locked()

    def _evict_locked(self) -> None:
        terminal = [jid for jid, j in self._jobs.items() if j.state in TERMINAL_STATES]
        while len(terminal) > self.history_max:
            self._jobs.pop(terminal.pop(0), None)

    def _snapshot_locked(self, job: Job) -> dict:
        return {
            "id": job.id,
            # url and format_key let a reloaded page rebuild the format list
            # and light up the row the download actually belongs to.
            "url": job.url,
            "format_key": job.format_key,
            "state": job.state,
            "phase": job.phase,
            "retrying": job.retrying,
            "resumable": job.resumable,
            "resume_key": job.resume_key,
            "percent": _percent(job),
            "downloaded_bytes": job.downloaded_bytes,
            "total_bytes": job.total_bytes,
            "speed": job.speed,
            "eta": job.eta,
            "title": job.title,
            "filename": job.filename,
            "output_path": job.output_path,
            "error": job.error,
            "started_at": job.started_at,
            "elapsed": (job.finished_at or time.time()) - job.started_at,
        }


def _percent(job: Job) -> float:
    if job.state == JobState.COMPLETED:
        return 100.0
    denominator = job.expected_total or job.total_bytes
    if not denominator:
        return 0.0
    done = job.finished_bytes + job.downloaded_bytes
    return round(min(99.9, max(0.0, done / denominator * 100)), 1)


def _download_phase(status: dict) -> str:
    info = status.get("info_dict") or {}
    vcodec = (info.get("vcodec") or "").lower()
    acodec = (info.get("acodec") or "").lower()
    if vcodec and vcodec != "none":
        return "Downloading video"
    if acodec and acodec != "none":
        return "Downloading audio"
    return "Downloading"


def _basename(path: str | None) -> str | None:
    return Path(path).name if path else None
