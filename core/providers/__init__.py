"""Provider registry. Adding a platform is a new module plus one line here."""
from __future__ import annotations

from urllib.parse import urlparse

from core.errors import UnsupportedUrlError
from core.providers.base import DownloadContext, FormatOption, MediaInfo, Provider
from core.providers.youtube import YouTubeProvider

PROVIDERS: list[Provider] = [YouTubeProvider()]

__all__ = ["PROVIDERS", "resolve", "Provider", "MediaInfo", "FormatOption",
           "DownloadContext"]


def resolve(url: str) -> Provider:
    for provider in PROVIDERS:
        if provider.matches(url):
            return provider
    host = (urlparse((url or "").strip()).hostname or "").lower().removeprefix("www.")
    name = host.split(".")[0] if host else "that link"
    raise UnsupportedUrlError(
        f"{name.title() if host else 'That link'} isn't supported yet — YouTube only for now."
    )
