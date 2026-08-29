"""YouTube provider. URL handling first; probe and download follow."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from core.errors import PlaylistNotSupportedError, UnsupportedUrlError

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


class YouTubeProvider:
    name = "youtube"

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
            raise UnsupportedUrlError(f"Unsupported link type: {parsed.scheme}://")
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
            raise UnsupportedUrlError("Couldn't find a video ID in that link.")

        return f"https://www.youtube.com/watch?v={video_id}"
