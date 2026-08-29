"""Provider registry. Adding a platform is a new module plus one line here."""
from __future__ import annotations

from urllib.parse import urlsplit

from core.errors import UnsupportedUrlError
from core.models import DownloadContext, FormatOption, MediaInfo
from core.providers.base import Provider
from core.providers.youtube import YouTubeProvider

PROVIDERS: list[Provider] = [YouTubeProvider()]

# Platforms on the roadmap, so the rejection can use their real name.
_KNOWN_PLATFORMS = {
    "instagram.com": "Instagram",
    "tiktok.com": "TikTok",
    "facebook.com": "Facebook",
    "twitter.com": "Twitter",
    "x.com": "X",
    "vimeo.com": "Vimeo",
    "reddit.com": "Reddit",
    "dailymotion.com": "Dailymotion",
    "twitch.tv": "Twitch",
}

__all__ = ["PROVIDERS", "resolve", "Provider", "MediaInfo", "FormatOption",
           "DownloadContext"]


def _hostname(url: str) -> str:
    candidate = (url or "").strip().strip("<>").strip("'\"").strip()
    if not candidate:
        return ""
    if "://" not in candidate:
        candidate = "https://" + candidate
    return (urlsplit(candidate).hostname or "").lower()


def resolve(url: str) -> Provider:
    for provider in PROVIDERS:
        if provider.matches(url):
            return provider

    hostname = _hostname(url)
    if not hostname or "." not in hostname:
        raise UnsupportedUrlError(
            "That doesn't look like a link. Paste a YouTube video URL."
        )

    # Use the registrable domain, not the first label: "youtube.com.evil.example"
    # must not be reported back to the user as "Youtube".
    registrable = ".".join(hostname.split(".")[-2:])
    name = _KNOWN_PLATFORMS.get(registrable, registrable)
    raise UnsupportedUrlError(f"{name} isn't supported yet — YouTube only for now.")
