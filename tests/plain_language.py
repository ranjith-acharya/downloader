"""Shared vocabulary check: does this sentence talk to a user or a developer?

Used by several test modules so the standard is defined once. It scans
messages, hints and warnings — the text a person actually reads — not format
labels, where "H.264" and "320 kbps" are the useful part.
"""

# Case-insensitive. Plumbing, tool names and things only a developer has.
JARGON = (
    "errno", "winerror", "traceback", "stack trace", "stacktrace",
    "exception", "nonetype", "stderr", "stdout", "http error", "urlopen",
    "getaddrinfo", "socket", "yt-dlp", "yt_dlp", "ffmpeg", "ffprobe",
    "python", "flask", "readme", "pip install", ".env", "config file",
    "environment variable", "localhost", "127.0.0.1", "json", "api ",
    "codec", "transcode", "demux", "muxer", "extractor", "parse", "null",
    "command line", "terminal", "log file", "debug",
)
# Case-sensitive: these are variable names, not English words.
ENV_VARS = (
    "DOWNLOAD_DIR", "COOKIES_FROM_BROWSER", "COOKIES_FILE", "FFMPEG_LOCATION",
    "NETWORK_RETRIES", "PROBE_TIMEOUT", "SOCKET_TIMEOUT", "MAX_PATH_LEN",
)


def offenders(text: str | None) -> list[str]:
    """Every developer-facing term in `text`. Empty means it reads as English."""
    raw = text or ""
    low = raw.lower()
    return ([word for word in JARGON if word in low]
            + [name for name in ENV_VARS if name in raw])
