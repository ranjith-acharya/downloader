"""The core vocabulary: the types formats, jobs and providers all speak.

These live outside core/providers so that core.formats can import them
without pulling in the provider package (which imports core.formats).
"""
from __future__ import annotations

import threading
from datetime import datetime
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Literal


def format_duration(seconds: int | None) -> str:
    if not seconds:
        return "—"
    hours, rem = divmod(int(seconds), 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


@dataclass(frozen=True)
class FormatOption:
    key: str
    kind: Literal["video", "audio"]
    label: str
    ext: str
    selector: str          # SERVER SIDE ONLY — never reaches a client
    height: int | None = None
    fps: int | None = None
    vcodec: str | None = None
    acodec: str | None = None
    abr: float | None = None
    filesize: int | None = None
    filesize_is_estimate: bool = False
    # Bytes actually pulled over the network, when that differs from the size
    # of the finished file. MP3 is re-encoded upward from ~130 kbps source
    # audio, so billing progress against the 320 kbps result would park the
    # bar around 40% and then jump. SERVER SIDE ONLY.
    source_filesize: int | None = None
    needs_merge: bool = False
    note: str | None = None
    merge_container: str | None = None
    postprocess: str | None = None

    @property
    def transfer_size(self) -> int | None:
        """What to measure download progress against."""
        return self.source_filesize or self.filesize

    def to_public_dict(self) -> dict:
        data = asdict(self)
        data.pop("selector")
        data.pop("source_filesize")
        return data


def format_bytes(value: int | None) -> str:
    """Sizes for humans. Megabytes until it gets silly, then gigabytes."""
    if not value:
        return "an unknown amount"
    mb = value / 1e6
    return f"{mb / 1000:.1f} GB" if mb >= 1000 else f"{mb:.0f} MB"


def format_upload_date(raw: str | None) -> str | None:
    """yt-dlp gives YYYYMMDD. Anything else is not worth guessing at."""
    if not raw or len(raw) != 8 or not raw.isdigit():
        return None
    try:
        return datetime.strptime(raw, "%Y%m%d").strftime("%d %b %Y")
    except ValueError:
        return None


def format_count(value: int | None) -> str | None:
    """1600000000 -> '1.6B'. Long numbers are noise at a glance."""
    if value is None:
        return None
    for limit, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if value >= limit:
            scaled = value / limit
            return f"{scaled:.1f}".rstrip("0").rstrip(".") + suffix
    return str(value)


@dataclass(frozen=True)
class MediaInfo:
    id: str
    title: str
    webpage_url: str
    uploader: str | None = None
    duration: int | None = None
    thumbnail: str | None = None
    is_live: bool = False
    formats: tuple[FormatOption, ...] = ()
    raw_formats: tuple[dict, ...] = ()
    warnings: tuple[str, ...] = ()
    # Everything below is descriptive only — never used to pick a format.
    description: str = ""
    tags: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    view_count: int | None = None
    like_count: int | None = None
    upload_date: str | None = None      # YYYYMMDD, as yt-dlp reports it
    channel_url: str | None = None

    def format_by_key(self, key: str) -> FormatOption | None:
        return next((f for f in self.formats if f.key == key), None)

    def to_public_dict(self) -> dict:
        return {
            "media": {
                "id": self.id,
                "title": self.title,
                "uploader": self.uploader,
                "duration": self.duration,
                "duration_text": format_duration(self.duration),
                "thumbnail": self.thumbnail,
                "webpage_url": self.webpage_url,
                "is_live": self.is_live,
                "description": self.description,
                "tags": list(self.tags),
                "categories": list(self.categories),
                "view_count": self.view_count,
                "view_count_text": format_count(self.view_count),
                "like_count": self.like_count,
                "like_count_text": format_count(self.like_count),
                "upload_date": self.upload_date,
                "upload_date_text": format_upload_date(self.upload_date),
                "channel_url": self.channel_url,
            },
            "formats": [f.to_public_dict() for f in self.formats],
            "raw_formats": list(self.raw_formats),
            "warnings": list(self.warnings),
        }


@dataclass
class DownloadContext:
    """Everything a provider needs for one network operation.

    A probe uses only the connection fields; the download fields carry
    defaults so a probe can be given the same cookie and proxy settings a
    download would get. Age restriction is rejected at probe time, so a
    context that only reached downloads would never help.
    """
    temp_dir: Path | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    on_progress: Callable[[dict], None] = lambda _status: None
    ffmpeg_location: str | None = None
    cookies_from_browser: str | None = None
    cookies_file: str | None = None
    proxy: str | None = None
    socket_timeout: int = 20
    network_retries: int = 30
