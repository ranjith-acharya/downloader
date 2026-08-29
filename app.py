"""HTTP shell. Validates, delegates to core, serialises. No business logic."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib.parse import urlparse, urlsplit

import yt_dlp
from flask import Flask, jsonify, render_template, request

from config import (
    Settings, detect_ffmpeg, load_settings, save_cookie_browser,
    save_download_dir,
)
from core.errors import (
    AuthRequiredError, CookieAccessError, DownloaderError, JobConflictError,
    StorageError, UnsupportedUrlError,
)
from core.cookies import (
    SIGN_IN_ORDER, SUPPORTED_BROWSERS, load_browser_cookies,
    short_reason, summarise_attempts,
)
from core.folder_dialog import choose_folder
from core.jobs import JobRegistry, JobReporter, JobState
from core.models import DownloadContext
from core.probe_cache import ProbeCache
from core.providers import resolve
from core.sinks import LocalDiskSink

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, provider_override=None,
               folder_chooser=None, cookie_loader=None) -> Flask:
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
        "cookie_loader": cookie_loader or load_browser_cookies,
        "cookies_from_browser": settings.cookies_from_browser,
        "cookie_scan_failed_at": None,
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

    @app.get("/api/cookies")
    def get_cookies():
        state = app.extensions["ytdl"]
        return jsonify({
            "browser": state["cookies_from_browser"],
            "browsers": list(SUPPORTED_BROWSERS),
        })

    @app.post("/api/cookies")
    def set_cookies():
        state = app.extensions["ytdl"]
        browser = ((request.get_json(silent=True) or {}).get("browser") or "").strip()
        if not browser:
            state["cookies_from_browser"] = None
            save_cookie_browser(None)
            return jsonify({"browser": None, "cookies": 0})
        count = state["cookie_loader"](browser)   # raises CookieAccessError
        state["cookies_from_browser"] = browser.lower()
        save_cookie_browser(browser.lower())
        # A stale probe was cached without the sign-in; drop it so the retry
        # actually re-extracts.
        state["cache"] = ProbeCache()
        return jsonify({"browser": browser.lower(), "cookies": count})

    @app.post("/api/probe")
    def probe():
        url = (request.get_json(silent=True) or {}).get("url", "")
        info = _probe(app, url)
        return jsonify(info.to_public_dict())

    @app.post("/api/download")
    def download():
        payload = request.get_json(silent=True) or {}
        url = payload.get("url", "")
        format_key = payload.get("format_key", "")

        state = app.extensions["ytdl"]
        provider = _provider_for(app, url)
        canonical = provider.normalize(url)
        info = state["cache"].get(canonical) or _probe(app, url)
        fmt = info.format_by_key(format_key)
        if fmt is None:
            raise UnsupportedUrlError(
                "That format is no longer available. Refresh the format list.")

        sink = state["sink"]
        sink.ensure_writable()
        _ffmpeg_ok, ffmpeg_location, _version = state["ffmpeg"]

        def runner(reporter: JobReporter) -> Path:
            temp_dir = sink.temp_dir_for(reporter.job_id)
            ctx = DownloadContext(
                temp_dir=temp_dir,
                cancel=reporter.cancel,
                on_progress=reporter.on_progress,
                ffmpeg_location=ffmpeg_location,
                cookies_from_browser=state["cookies_from_browser"],
                cookies_file=settings.cookies_file,
                proxy=settings.proxy,
                socket_timeout=settings.socket_timeout,
                fragment_retries=settings.fragment_retries,
            )
            try:
                produced = provider.download(canonical, fmt, ctx)
                reporter.set_phase(JobState.FINALIZING,
                                   "Saving to your downloads folder")
                return sink.commit(produced, info.title)
            finally:
                sink.discard(reporter.job_id)

        job_id = state["registry"].start(
            url=canonical, format_key=format_key, title=info.title,
            expected_total=fmt.filesize, runner=runner,
        )
        return jsonify({"job_id": job_id}), 202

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
        cookies_from_browser=state["cookies_from_browser"],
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


def _provider_for(app: Flask, url: str):
    override = app.extensions["ytdl"]["provider_override"]
    if override is not None and override.matches(url):
        return override
    return resolve(url)


COOKIE_RESCAN_SECONDS = 60


def _probe(app: Flask, url: str):
    """Probe, silently borrowing a browser sign-in if the video demands one."""
    state = app.extensions["ytdl"]
    try:
        return _run_probe(app, url)
    except AuthRequiredError:
        # A sign-in is already chosen and still wasn't enough, or we scanned
        # recently and found nothing. Either way, don't scan again.
        if state["cookies_from_browser"] or _scanned_recently(state):
            raise
        return _probe_with_auto_sign_in(app, url)


def _run_probe(app: Flask, url: str):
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


def _scanned_recently(state: dict) -> bool:
    last = state["cookie_scan_failed_at"]
    return last is not None and (time.monotonic() - last) < COOKIE_RESCAN_SECONDS


def _probe_with_auto_sign_in(app: Flask, url: str):
    """Try each browser in turn until one actually satisfies YouTube.

    Reading cookies is not proof of a usable session — a browser can hand over
    cookies while being signed out of YouTube — so each candidate is confirmed
    by re-running the probe, and a browser that doesn't work is not kept.
    """
    state = app.extensions["ytdl"]
    attempts: list[tuple[str, str]] = []

    for browser in SIGN_IN_ORDER:
        try:
            state["cookie_loader"](browser)
        except CookieAccessError as exc:
            attempts.append((browser, short_reason(browser, exc)))
            continue

        state["cookies_from_browser"] = browser
        try:
            info = _run_probe(app, url)
        except AuthRequiredError:
            state["cookies_from_browser"] = None
            attempts.append((browser, "not signed in to YouTube"))
            continue

        log.info("Using the YouTube sign-in from %s.", browser)
        save_cookie_browser(browser)
        state["cookie_scan_failed_at"] = None
        return info

    state["cookies_from_browser"] = None
    state["cookie_scan_failed_at"] = time.monotonic()
    raise AuthRequiredError(
        "This video needs a YouTube sign-in.",
        hint=summarise_attempts(attempts),
    )


def _error_response(exc: DownloaderError, status: int):
    return jsonify(error=exc.to_dict()), status
