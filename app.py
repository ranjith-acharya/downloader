"""HTTP shell. Validates, delegates to core, serialises. No business logic."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path
from urllib.parse import urlparse, urlsplit

import yt_dlp
from flask import Flask, jsonify, render_template, request

from config import Settings, detect_ffmpeg, load_settings, save_download_dir
from core.errors import (
    DiskFullError, DownloaderError, JobConflictError, NetworkError, StorageError,
    UnsupportedUrlError,
)
from core.folder_dialog import choose_folder
from core.jobs import JobRegistry, JobReporter, JobState
from core.models import DownloadContext, FormatOption, format_bytes
from core.probe_cache import ProbeCache
from core.providers import resolve
from core.reveal import reveal
from core.sinks import LocalDiskSink

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, provider_override=None,
               folder_chooser=None, revealer=None) -> Flask:
    settings = settings or load_settings()
    ffmpeg_ok, ffmpeg_location, ffmpeg_version = detect_ffmpeg(settings.ffmpeg_location)

    sink = LocalDiskSink(settings.download_dir, settings.max_path_len)
    sink.ensure_writable()

    app = Flask(__name__)
    app.extensions["ytdl"] = {
        "settings": settings,
        "sink": sink,
        "registry": JobRegistry(history_max=settings.job_history_max),
        "cache": ProbeCache(),
        "ffmpeg": (ffmpeg_ok, ffmpeg_location, ffmpeg_version),
        "provider_override": provider_override,
        "choose_folder": folder_chooser or choose_folder,
        "reveal": revealer or reveal,
    }

    # ---------- guards ----------

    @app.before_request
    def _guard():
        if not request.path.startswith("/api/"):
            return None
        # A Host header naming anything but loopback means the request arrived
        # through a rebound DNS name rather than the address the user typed.
        if not _is_loopback(request.host):
            return _error_response(
                UnsupportedUrlError("Requests must come from localhost."), 403)
        origin = request.headers.get("Origin")
        if origin and not _is_loopback(urlparse(origin).netloc):
            return _error_response(
                UnsupportedUrlError("Cross-origin requests are not allowed."), 403)
        if request.method == "POST" and not request.is_json:
            return jsonify(error={
                "code": "BAD_CONTENT_TYPE",
                "message": "Send application/json.",
                "hint": None,
            }), 415
        return None

    @app.errorhandler(DownloaderError)
    def _handle_downloader_error(exc: DownloaderError):
        return _error_response(exc, exc.http_status)

    # ---------- routes ----------

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        state = app.extensions["ytdl"]
        ok, _location, version = state["ffmpeg"]
        current = state["sink"].download_dir
        return jsonify({
            "ffmpeg": ok,
            "ffmpeg_version": version,
            "yt_dlp_version": yt_dlp.version.__version__,
            "download_dir": str(current),
            "download_dir_writable": current.is_dir(),
        })

    @app.get("/api/settings")
    def get_settings():
        state = app.extensions["ytdl"]
        ok, _location, version = state["ffmpeg"]
        return jsonify({
            "download_dir": str(state["sink"].download_dir),
            "ffmpeg": ok,
            "ffmpeg_version": version,
            "yt_dlp_version": yt_dlp.version.__version__,
        })

    @app.post("/api/settings")
    def set_settings():
        raw = ((request.get_json(silent=True) or {}).get("download_dir") or "").strip()
        if not raw:
            raise StorageError("No folder was given.")
        return _apply_download_dir(app, Path(raw))

    @app.post("/api/folder/browse")
    def browse_folder():
        state = app.extensions["ytdl"]
        _require_idle(state)
        chosen = state["choose_folder"](state["sink"].download_dir)
        if chosen is None:
            return jsonify({"cancelled": True})
        return _apply_download_dir(app, Path(chosen))

    @app.post("/api/probe")
    def probe():
        url = (request.get_json(silent=True) or {}).get("url", "")
        info = _probe(app, url)
        return jsonify(info.to_public_dict())

    @app.post("/api/download")
    def download():
        payload = request.get_json(silent=True) or {}
        return _start_job(app, payload.get("url", ""), payload.get("format_key", ""))

    @app.post("/api/jobs/<job_id>/resume")
    def resume_job(job_id: str):
        snap = app.extensions["ytdl"]["registry"].snapshot(job_id)
        if snap is None:
            return jsonify(error={"code": "NOT_FOUND",
                                  "message": "No such job.", "hint": None}), 404
        if not snap["resumable"]:
            raise JobConflictError("That download can't be resumed — start it again.")
        # Reusing the staging folder is the whole trick: yt-dlp finds the
        # part-file the failed attempt left there and continues from its end.
        return _start_job(app, snap["url"], snap["format_key"],
                          resume_key=snap["resume_key"])

    @app.post("/api/reveal")
    def reveal_download():
        state = app.extensions["ytdl"]
        job_id = (request.get_json(silent=True) or {}).get("job_id", "")
        snap = state["registry"].snapshot(job_id)
        if snap is None or not snap["output_path"]:
            raise StorageError("There's no saved file for that download.")
        # The path comes from our own registry, never from the request, so
        # this can only ever open a file this app itself wrote.
        path = Path(snap["output_path"])
        if not path.is_file():
            raise StorageError("That file has been moved or deleted since.")
        state["reveal"](path)
        return jsonify({"revealed": str(path)})

    @app.get("/api/jobs/active")
    def active_job():
        snap = app.extensions["ytdl"]["registry"].active_snapshot()
        return (jsonify(snap), 200) if snap else ("", 204)

    @app.get("/api/jobs/<job_id>")
    def job(job_id: str):
        snap = app.extensions["ytdl"]["registry"].snapshot(job_id)
        if snap is None:
            return jsonify(error={"code": "NOT_FOUND",
                                  "message": "No such job.", "hint": None}), 404
        return jsonify(snap)

    @app.delete("/api/jobs/<job_id>")
    def cancel_job(job_id: str):
        snap = app.extensions["ytdl"]["registry"].cancel(job_id)
        if snap is None:
            return jsonify(error={"code": "NOT_FOUND",
                                  "message": "No such job.", "hint": None}), 404
        return jsonify(snap), (202 if snap["state"] == JobState.CANCELLING else 200)

    return app


# ---------- helpers ----------

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_loopback(host_header: str) -> bool:
    """True when a Host/Origin netloc names the loopback interface.

    Parsed rather than string-matched so that "localhost", "localhost:5000"
    and "[::1]:5000" all resolve to the same answer.
    """
    if not host_header:
        return False
    hostname = (urlsplit(f"//{host_header}").hostname or "").lower()
    return hostname in _LOOPBACK_HOSTS


def _network_context(state: dict) -> DownloadContext:
    """Connection settings shared by probe and download."""
    settings: Settings = state["settings"]
    return DownloadContext(
        cookies_file=settings.cookies_file,
        proxy=settings.proxy,
        socket_timeout=settings.socket_timeout,
    )


def _require_idle(state: dict) -> None:
    """A running job already holds a sink. Moving the folder under it would
    have it commit somewhere the user no longer expects."""
    active = state["registry"].active_snapshot()
    if active is not None:
        raise JobConflictError(
            f'Can\'t change the folder while "{active["title"]}" is downloading.'
        )


def _apply_download_dir(app: Flask, path: Path):
    state = app.extensions["ytdl"]
    _require_idle(state)
    settings: Settings = state["settings"]
    sink = LocalDiskSink(path, settings.max_path_len)
    sink.ensure_writable()          # raises StorageError naming the problem
    state["sink"] = sink
    save_download_dir(sink.download_dir)
    return jsonify({"download_dir": str(sink.download_dir)})


def _ensure_space(directory: Path, fmt: FormatOption) -> None:
    """Fail in a second rather than at 100%.

    A merge stages both streams and then ffmpeg's output before anything
    moves, so its peak usage is roughly double the finished size.
    """
    needed = fmt.transfer_size
    if not needed:
        return
    required = int(needed * (2.2 if (fmt.needs_merge or fmt.postprocess) else 1.15))
    try:
        free = shutil.disk_usage(directory).free
    except OSError:
        return          # unmeasurable is not the same as full
    if free < required:
        raise DiskFullError(
            f"This needs about {format_bytes(required)} of free space, "
            f"but only {format_bytes(free)} is left on that drive."
        )


def _start_job(app: Flask, url: str, format_key: str, resume_key: str | None = None):
    state = app.extensions["ytdl"]
    settings: Settings = state["settings"]
    provider = _provider_for(app, url)
    canonical = provider.normalize(url)
    info = state["cache"].get(canonical) or _probe(app, url)
    fmt = info.format_by_key(format_key)
    if fmt is None:
        raise UnsupportedUrlError(
            "That format is no longer available. Refresh the format list.")

    sink = state["sink"]
    sink.ensure_writable()
    _ensure_space(sink.download_dir, fmt)
    _ffmpeg_ok, ffmpeg_location, _version = state["ffmpeg"]

    def runner(reporter: JobReporter) -> Path:
        key = resume_key or reporter.job_id
        temp_dir = sink.temp_dir_for(key)
        ctx = DownloadContext(
            temp_dir=temp_dir,
            cancel=reporter.cancel,
            on_progress=reporter.on_progress,
            ffmpeg_location=ffmpeg_location,
            cookies_file=settings.cookies_file,
            proxy=settings.proxy,
            socket_timeout=settings.socket_timeout,
            network_retries=settings.network_retries,
        )
        keep_partial = False
        try:
            produced = provider.download(canonical, fmt, ctx)
            reporter.set_phase(JobState.FINALIZING, "Saving to your downloads folder")
            return sink.commit(produced, info.title)
        except NetworkError:
            # The bytes already on disk are still good. Keeping them is what
            # lets Resume continue instead of starting the file over.
            keep_partial = True
            raise
        finally:
            if not keep_partial:
                sink.discard(key)

    job_id = state["registry"].start(
        url=canonical, format_key=format_key, title=info.title,
        expected_total=fmt.transfer_size, runner=runner, resume_key=resume_key,
    )
    return jsonify({"job_id": job_id}), 202


def _provider_for(app: Flask, url: str):
    override = app.extensions["ytdl"]["provider_override"]
    if override is not None and override.matches(url):
        return override
    return resolve(url)


def _probe(app: Flask, url: str):
    state = app.extensions["ytdl"]
    settings: Settings = state["settings"]
    provider = _provider_for(app, url)
    canonical = provider.normalize(url)
    ffmpeg_ok, _location, _version = state["ffmpeg"]
    info = provider.probe(canonical, _network_context(state),
                          ffmpeg_available=ffmpeg_ok,
                          timeout=settings.probe_timeout)
    state["cache"].put(canonical, info)
    return info


def _error_response(exc: DownloaderError, status: int):
    return jsonify(error=exc.to_dict()), status
