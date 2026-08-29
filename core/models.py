"""The core vocabulary: the types formats, jobs and providers all speak.

These live outside core/providers so that core.formats can import them
without pulling in the provider package (which imports core.formats).
"""
from __future__ import annotations

import threading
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
    needs_merge: bool = False
    note: str | None = None
    merge_container: str | None = None
    postprocess: str | None = None

    def to_public_dict(self) -> dict:
        data = asdict(self)
        data.pop("selector")
        return data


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
    fragment_retries: int = 10
