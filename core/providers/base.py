"""Types every provider speaks. No provider-specific logic lives here."""
from __future__ import annotations

import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Literal, Protocol, runtime_checkable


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
    """Everything a provider needs to run one download, and nothing more."""
    temp_dir: Path
    cancel: threading.Event
    on_progress: Callable[[dict], None]
    ffmpeg_location: str | None = None
    cookies_from_browser: str | None = None
    cookies_file: str | None = None
    proxy: str | None = None
    socket_timeout: int = 20
    fragment_retries: int = 10


@runtime_checkable
class Provider(Protocol):
    name: str

    def matches(self, url: str) -> bool: ...
    def normalize(self, url: str) -> str: ...
    def probe(self, url: str, ctx: DownloadContext | None = None) -> MediaInfo: ...
    def download(self, url: str, fmt: FormatOption, ctx: DownloadContext) -> Path: ...
