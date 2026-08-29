"""The Provider protocol. Shared data types live in core.models."""
from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from core.models import (
    DownloadContext, FormatOption, MediaInfo, format_duration,
)

__all__ = ["Provider", "DownloadContext", "FormatOption", "MediaInfo",
           "format_duration"]


@runtime_checkable
class Provider(Protocol):
    name: str

    def matches(self, url: str) -> bool: ...
    def normalize(self, url: str) -> str: ...
    def probe(self, url: str, ctx: DownloadContext | None = None) -> MediaInfo: ...
    def download(self, url: str, fmt: FormatOption, ctx: DownloadContext) -> Path: ...
