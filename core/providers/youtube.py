"""YouTube provider: URL normalisation, format probing, and downloading."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yt_dlp
from yt_dlp.utils import DownloadError as YtDlpDownloadError

from core.errors import (
    DownloadCancelled, LiveStreamNotSupportedError, PlaylistNotSupportedError,
    PremiereNotStartedError, ProbeTimeoutError, StorageError, UnsupportedUrlError,
    classify_ytdlp_error,
)
from core.formats import curate, summarize_raw
from core.models import DownloadContext, FormatOption, MediaInfo
from core.retry import RetryWatcher

log = logging.getLogger(__name__)


class _QuietLogger:
    """Keeps yt-dlp's own reporting out of the console.

    A failure already comes back as a raised DownloadError, which is where
    the English message is decided. Letting yt-dlp also print its raw text
    means the same failure appears twice — once readable and once not.
    """

    def debug(self, message: str) -> None:
        log.debug("yt-dlp: %s", message)

    info = debug
    warning = debug
    error = debug


_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be",
    "youtube-nocookie.com", "www.youtube-nocookie.com",
}
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PATH_PREFIXES = ("shorts", "embed", "live", "v")
_COLLECTION_PREFIXES = ("playlist", "channel", "c", "user", "feed", "results", "hashtag")
_MAX_URL_LEN = 2048


def _clean(url: str) -> str:
    return (url or "").strip().strip("<>").strip("'\"").strip()


def _host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _clean_terms(values) -> tuple[str, ...]:
    """Tidy a tag or category list: trimmed, no blanks, no case-duplicates.

    Uploaders routinely repeat the same keyword in several casings to game
    search, which would otherwise show up as visible duplicates.
    """
    seen: dict[str, str] = {}
    for value in values or ():
        term = str(value).strip()
        if term and term.lower() not in seen:
            seen[term.lower()] = term
    return tuple(seen.values())


class YouTubeProvider:
    name = "youtube"

    # ---------------- urls ----------------

    def matches(self, url: str) -> bool:
        cleaned = _clean(url)
        if not cleaned:
            return False
        if "://" not in cleaned:
            cleaned = "https://" + cleaned
        return _host_of(cleaned) in _HOSTS

    def normalize(self, url: str) -> str:
        cleaned = _clean(url)
        if not cleaned or len(cleaned) > _MAX_URL_LEN:
            raise UnsupportedUrlError("That doesn't look like a usable link.")
        if "://" not in cleaned:
            cleaned = "https://" + cleaned

        parsed = urlparse(cleaned)
        if parsed.scheme not in ("http", "https"):
            raise UnsupportedUrlError("That isn't a web link.")
        host = (parsed.hostname or "").lower()
        if host not in _HOSTS:
            raise UnsupportedUrlError(f"{host or 'That link'} isn't supported yet.")

        segments = [s for s in parsed.path.split("/") if s]
        video_id: str | None = None

        if host in ("youtu.be", "www.youtu.be"):
            video_id = segments[0] if segments else None
        elif segments and segments[0] == "watch":
            video_id = (parse_qs(parsed.query).get("v") or [None])[0]
        elif segments and segments[0] in _PATH_PREFIXES:
            video_id = segments[1] if len(segments) > 1 else None
        elif segments and (segments[0].startswith("@") or segments[0] in _COLLECTION_PREFIXES):
            raise PlaylistNotSupportedError(
                "Playlists and channels aren't supported yet — only single videos."
            )
        elif not segments:
            raise UnsupportedUrlError("That link has no video in it.")

        if not video_id or not _VIDEO_ID_RE.match(video_id):
            if (parse_qs(parsed.query).get("list") or [None])[0]:
                raise PlaylistNotSupportedError(
                    "That's a playlist link. Open one video and paste its link instead."
                )
            raise UnsupportedUrlError("That link doesn't point to a video.")

        return f"https://www.youtube.com/watch?v={video_id}"

    # ---------------- probe ----------------

    def probe(self, url: str, ctx: DownloadContext | None = None, *,
              ffmpeg_available: bool = True, timeout: int = 45) -> MediaInfo:
        canonical = self.normalize(url)
        opts = self._base_opts(ctx) | {"skip_download": True}

        def _extract():
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(canonical, download=False)

        # socket_timeout bounds each socket; this bounds the whole extraction.
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_extract)
            try:
                raw = future.result(timeout=timeout)
            except FuturesTimeout:
                raise ProbeTimeoutError(
                    f"YouTube didn't respond within {timeout} seconds."
                ) from None
            except YtDlpDownloadError as exc:
                raise classify_ytdlp_error(str(exc)) from exc

        return self._build_info(raw, ffmpeg_available=ffmpeg_available)

    def _build_info(self, raw: dict, *, ffmpeg_available: bool = True) -> MediaInfo:
        live_status = raw.get("live_status")
        if raw.get("is_live") or live_status == "is_live":
            raise LiveStreamNotSupportedError(
                "This is a live stream. Live capture isn't supported yet."
            )
        if live_status == "is_upcoming":
            when = raw.get("release_timestamp")
            when_text = (
                datetime.fromtimestamp(when, tz=timezone.utc).strftime("%d %b %Y, %H:%M UTC")
                if when else "an unannounced time"
            )
            raise PremiereNotStartedError(f"This premieres at {when_text}.")

        raw_formats = list(raw.get("formats") or [])
        duration = raw.get("duration")
        options = curate(raw_formats, ffmpeg_available=ffmpeg_available,
                         duration=duration)

        warnings: list[str] = []
        if not ffmpeg_available:
            warnings.append(
                "Only the options that already have sound are listed. The "
                "higher-quality ones need a piece this app can't find right now."
            )
        if live_status == "post_live":
            warnings.append(
                "This stream only just ended, so YouTube may not have every "
                "quality ready yet."
            )
        if duration and duration > 3 * 3600:
            warnings.append(
                f"That's a long video ({duration // 3600}h+). Expect a large file "
                "and a long download."
            )
        if not options:
            warnings.append("There's nothing here that can be downloaded.")

        return MediaInfo(
            id=raw.get("id") or "",
            title=raw.get("title") or raw.get("id") or "video",
            webpage_url=raw.get("webpage_url") or "",
            uploader=raw.get("uploader") or raw.get("channel"),
            duration=duration,
            thumbnail=raw.get("thumbnail"),
            is_live=bool(raw.get("is_live")),
            formats=tuple(options),
            raw_formats=tuple(summarize_raw(raw_formats)),
            warnings=tuple(warnings),
            description=raw.get("description") or "",
            tags=_clean_terms(raw.get("tags")),
            categories=_clean_terms(raw.get("categories")),
            view_count=raw.get("view_count"),
            like_count=raw.get("like_count"),
            upload_date=raw.get("upload_date"),
            channel_url=raw.get("channel_url") or raw.get("uploader_url"),
        )

    # ---------------- download ----------------

    def download(self, url: str, fmt: FormatOption, ctx: DownloadContext) -> Path:
        canonical = self.normalize(url)

        def progress_hook(status: dict) -> None:
            if ctx.cancel.is_set():
                raise DownloadCancelled()
            ctx.on_progress(status)

        # Retries are invisible to progress_hooks, so the watcher doubles as
        # yt-dlp's logger and as the backoff it sleeps for.
        watcher = RetryWatcher(ctx.on_progress, ctx.cancel)

        def postprocessor_hook(status: dict) -> None:
            ctx.on_progress({
                "status": "postprocessing",
                "postprocessor": status.get("postprocessor"),
                "pp_status": status.get("status"),
            })

        opts = self._base_opts(ctx) | {
            "format": fmt.selector,
            "outtmpl": {"default": str(ctx.temp_dir / "download.%(ext)s")},
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "overwrites": True,
            "noprogress": True,
            "logger": watcher,
            "retries": ctx.network_retries,
            "fragment_retries": ctx.network_retries,
            "extractor_retries": ctx.network_retries,
            # Without these yt-dlp's retry delay is None, so every attempt
            # fires back to back and a two-second blip exhausts the lot.
            "retry_sleep_functions": {
                "http": watcher.sleep,
                "fragment": watcher.sleep,
                "extractor": watcher.sleep,
            },
            "continuedl": True,
        }
        if fmt.merge_container:
            opts["merge_output_format"] = fmt.merge_container
        if fmt.postprocess == "mp3-320":
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "320",
            }]

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(canonical, download=True)
        except YtDlpDownloadError as exc:
            # yt-dlp wraps whatever a hook raised, so ask the event directly.
            if ctx.cancel.is_set():
                raise DownloadCancelled() from exc
            raise classify_ytdlp_error(str(exc)) from exc

        return self._produced_file(info, ctx.temp_dir)

    @staticmethod
    def _produced_file(info: dict, temp_dir: Path) -> Path:
        requested = (info or {}).get("requested_downloads") or []
        for entry in requested:
            path = entry.get("filepath")
            if path and Path(path).exists():
                return Path(path)
        candidates = [p for p in temp_dir.iterdir()
                      if p.is_file() and not p.name.endswith(".part")]
        if not candidates:
            raise StorageError("The download finished but produced no file.")
        return max(candidates, key=lambda p: p.stat().st_size)

    @staticmethod
    def _base_opts(ctx: DownloadContext | None) -> dict:
        opts: dict = {
            "logger": _QuietLogger(),
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "noprogress": True,
            "socket_timeout": ctx.socket_timeout if ctx else 20,
        }
        if ctx:
            if ctx.ffmpeg_location:
                opts["ffmpeg_location"] = ctx.ffmpeg_location
            if ctx.cookies_file:
                opts["cookiefile"] = ctx.cookies_file
            elif ctx.cookies_from_browser:
                opts["cookiesfrombrowser"] = (ctx.cookies_from_browser,)
            if ctx.proxy:
                opts["proxy"] = ctx.proxy
        return opts
