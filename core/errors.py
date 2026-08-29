"""Exception taxonomy and yt-dlp error classification.

Every user-visible failure is a DownloaderError carrying a code, a message
written for a human, and a hint naming the fix.
"""
from __future__ import annotations


class DownloaderError(Exception):
    code = "ERROR"
    http_status = 500
    hint: str | None = None

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.user_message = message
        if hint is not None:
            self.hint = hint

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.user_message, "hint": self.hint}


class DownloadCancelled(Exception):
    """Internal signal. Never reaches the client as an error."""


class UnsupportedUrlError(DownloaderError):
    code = "UNSUPPORTED_URL"
    http_status = 400
    hint = "Paste a YouTube video link, e.g. https://www.youtube.com/watch?v=..."


class PlaylistNotSupportedError(DownloaderError):
    code = "PLAYLIST_UNSUPPORTED"
    http_status = 400
    hint = "Open one video from the playlist and paste that link instead."


class LiveStreamNotSupportedError(DownloaderError):
    code = "LIVE_UNSUPPORTED"
    http_status = 400
    hint = "Wait until the stream ends, then download the recording."


class PremiereNotStartedError(DownloaderError):
    code = "PREMIERE_PENDING"
    http_status = 400
    hint = "Try again once the premiere has started."


class VideoUnavailableError(DownloaderError):
    code = "VIDEO_UNAVAILABLE"
    http_status = 404


class AuthRequiredError(DownloaderError):
    """Videos behind a YouTube sign-in.

    Deliberately a dead end. Modern Chrome seals its cookies with App-Bound
    Encryption, which no third-party tool can read, so there is no honest
    workaround to offer — saying so once beats sending the user on a hunt.
    """
    code = "AUTH_REQUIRED"
    http_status = 403
    hint = None      # there is no action to offer, so don't pad the message


class GeoBlockedError(DownloaderError):
    code = "GEO_BLOCKED"
    http_status = 403
    hint = "The block is on YouTube's side, so there's nothing this app can do about it."


class RateLimitedError(DownloaderError):
    code = "RATE_LIMITED"
    http_status = 429
    hint = "Wait a few minutes and try again — YouTube is asking you to slow down."


class NetworkError(DownloaderError):
    """The transfer stopped because the network did, not because the video
    is unusable. Whatever was already downloaded is kept and can be resumed."""
    code = "NETWORK_ERROR"
    http_status = 502
    hint = "Reconnect and pick up where it left off."


class ProbeTimeoutError(DownloaderError):
    code = "PROBE_TIMEOUT"
    http_status = 504
    hint = "YouTube was too slow to respond. Try again."


class FFmpegMissingError(DownloaderError):
    code = "FFMPEG_MISSING"
    http_status = 500
    hint = ("A component called ffmpeg is missing. Without it only the lower-quality "
            "formats can be downloaded.")


class DiskFullError(DownloaderError):
    code = "DISK_FULL"
    http_status = 507
    hint = "Free up some space, or use Change… to pick a folder on another drive."


class StorageError(DownloaderError):
    code = "STORAGE_ERROR"
    http_status = 500
    hint = "Use Change… to pick a folder this app can write to."


class PathTooLongError(DownloaderError):
    code = "PATH_TOO_LONG"
    http_status = 500
    hint = "Use Change… to pick a folder with a shorter path."


class JobConflictError(DownloaderError):
    code = "JOB_CONFLICT"
    http_status = 409
    hint = "Cancel the running download, or wait for it to finish."


class ExtractionFailedError(DownloaderError):
    code = "EXTRACTION_FAILED"
    http_status = 502
    hint = ("YouTube changed something this app hasn't caught up with yet. "
            "An update is needed — see the README.")


# Ordered most-specific first. A yt-dlp wording change is a one-line fix here.
_PATTERNS: list[tuple[tuple[str, ...], type[DownloaderError], str]] = [
    (("not a bot",), AuthRequiredError,
     "YouTube is asking this download to prove it isn't a bot."),
    (("confirm your age", "age-restricted", "age restricted"), AuthRequiredError,
     "This video is age-restricted."),
    (("members-only", "members only", "channel's members"), AuthRequiredError,
     "This video is for channel members only."),
    (("private video",), VideoUnavailableError,
     "This video is private."),
    (("has been removed", "account associated with this video has been terminated"),
     VideoUnavailableError, "This video has been removed."),
    # yt-dlp's wording varies: "Video unavailable", "This video is unavailable",
    # "This video is no longer available". Match the shared tail, not a phrase
    # that only one of them contains.
    (("unavailable", "no longer available", "is not available"),
     VideoUnavailableError, "This video is unavailable."),
    (("in your country", "blocked it on copyright grounds"), GeoBlockedError,
     "This video is blocked in your region."),
    (("http error 429", "too many requests"), RateLimitedError,
     "YouTube is rate-limiting you right now."),
    (("live event will begin", "premieres in", "is not currently live"),
     PremiereNotStartedError, "This hasn't started yet."),
    # A dropped connection surfaces under a lot of different wordings, and
    # Windows contributes bare WinError codes with no English at all. Missing
    # one here costs the user their partial file, so the net is cast wide.
    (("urlopen error", "unable to download webpage", "temporary failure in name resolution",
      "timed out", "timeout", "connection reset", "connection refused",
      "connection aborted", "connection broken", "remote end closed",
      "network is unreachable", "no route to host", "getaddrinfo failed",
      "failed to resolve", "incompleteread", "unable to connect to proxy",
      "winerror 10053", "winerror 10054", "winerror 10060", "winerror 10061",
      "winerror 11001", "giving up after"), NetworkError,
     "The connection dropped."),
    (("ffmpeg is not installed", "ffmpeg not found", "ffprobe and ffmpeg not found"),
     FFmpegMissingError, "ffmpeg is required to merge or convert this format."),
]


def classify_ytdlp_error(raw: str) -> DownloaderError:
    """Turn a yt-dlp DownloadError message into a typed, explainable error."""
    low = (raw or "").lower()
    for needles, cls, message in _PATTERNS:
        if any(n in low for n in needles):
            return cls(message)
    cleaned = (raw or "").strip().removeprefix("ERROR: ").strip()
    return ExtractionFailedError(cleaned or "Extraction failed.")
