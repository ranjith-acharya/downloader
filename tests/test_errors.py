import pytest
from core.errors import (
    DownloaderError, AuthRequiredError, VideoUnavailableError, GeoBlockedError,
    RateLimitedError, NetworkError, PremiereNotStartedError, FFmpegMissingError,
    ExtractionFailedError, classify_ytdlp_error,
)
from core.errors import _PATTERNS
from tests.plain_language import offenders


def test_to_dict_shape():
    err = AuthRequiredError("nope", hint="do this")
    assert err.to_dict() == {"code": "AUTH_REQUIRED", "message": "nope", "hint": "do this"}


def test_status_codes():
    assert AuthRequiredError("x").http_status == 403
    assert VideoUnavailableError("x").http_status == 404
    assert RateLimitedError("x").http_status == 429
    assert ExtractionFailedError("x").http_status == 502


@pytest.mark.parametrize("raw,expected", [
    ("ERROR: Sign in to confirm you're not a bot", AuthRequiredError),
    ("ERROR: Sign in to confirm your age", AuthRequiredError),
    ("This video is age-restricted", AuthRequiredError),
    ("Join this channel to get access to members-only content", AuthRequiredError),
    ("ERROR: Private video. Sign in if you've been granted access", VideoUnavailableError),
    ("ERROR: Video unavailable", VideoUnavailableError),
    ("This video has been removed by the uploader", VideoUnavailableError),
    ("The uploader has not made this video available in your country", GeoBlockedError),
    ("ERROR: unable to download video data: HTTP Error 429: Too Many Requests", RateLimitedError),
    ("This live event will begin in 3 hours", PremiereNotStartedError),
    ("ERROR: Unable to download webpage: <urlopen error [Errno 11001]>", NetworkError),
    ("ffmpeg is not installed", FFmpegMissingError),
])
def test_classification(raw, expected):
    assert isinstance(classify_ytdlp_error(raw), expected)


def test_bot_check_beats_generic_signin():
    # "Sign in to confirm you're not a bot" must not be classified as an age gate.
    err = classify_ytdlp_error("ERROR: Sign in to confirm you're not a bot")
    assert isinstance(err, AuthRequiredError)
    assert "real person" in err.user_message.lower()
    # Unlike an age gate, this one lifts by itself — so say so.
    assert "try again" in (err.hint or "").lower()


def test_an_age_gate_still_offers_nothing_because_nothing_helps():
    err = classify_ytdlp_error("ERROR: Sign in to confirm your age")
    assert isinstance(err, AuthRequiredError)
    assert err.hint is None


def test_unmatched_is_explained_in_english_and_logged_verbatim(caplog):
    raw = "ERROR: unable to extract yt initial data; [Errno 11001] getaddrinfo"
    with caplog.at_level("WARNING"):
        err = classify_ytdlp_error(raw)

    assert isinstance(err, ExtractionFailedError)
    assert raw not in err.user_message, "yt-dlp's own words are not for the user"
    assert err.detail == raw, "but they must survive for whoever debugs this"
    assert raw in caplog.text


def test_all_subclasses_have_distinct_codes():
    subs = _all_subclasses(DownloaderError)
    codes = [c.code for c in subs]
    assert len(codes) == len(set(codes)), f"duplicate codes: {codes}"


def _all_subclasses(cls):
    out = []
    for sub in cls.__subclasses__():
        out.append(sub)
        out.extend(_all_subclasses(sub))
    return out


@pytest.mark.parametrize("raw", [
    # yt-dlp's real wording, with "is" in the middle. An earlier needle of
    # "video unavailable" silently missed this, the most common failure of all.
    "ERROR: [youtube] aaaaaaaaaaa: This video is unavailable",
    "ERROR: [youtube] xxx: Video unavailable",
    "ERROR: [youtube] xxx: This video is no longer available",
])
def test_unavailable_wordings_all_classify(raw):
    assert isinstance(classify_ytdlp_error(raw), VideoUnavailableError)


def test_no_hint_talks_to_a_developer():
    """The app has a UI now. Nothing user-facing should name a config file,
    an environment variable, or a shell command."""
    forbidden = (".env", "pip install", "DOWNLOAD_DIR", "COOKIES_FROM_BROWSER",
                 "FFMPEG_LOCATION", "PROXY=", "PATH")
    offenders = []
    for cls in _all_subclasses(DownloaderError):
        hint = cls.hint or ""
        hit = [word for word in forbidden if word in hint]
        if hit:
            offenders.append((cls.code, hit))
    assert not offenders, f"developer-facing hints: {offenders}"


# ---------- a dropped connection must never look like a broken video ----------

@pytest.mark.parametrize("raw", [
    "ERROR: unable to download video data: [WinError 10053] An established "
    "connection was aborted by the software in your host machine",
    "ERROR: [download] Got error: [WinError 10054] An existing connection was "
    "forcibly closed by the remote host. Giving up after 30 retries",
    "ERROR: unable to download video data: <urlopen error [Errno 11001] getaddrinfo failed>",
    "ERROR: Unable to download webpage: The read operation timed out",
    "ERROR: unable to download video data: ('Connection aborted.', "
    "RemoteDisconnected('Remote end closed connection without response'))",
    "ERROR: unable to download video data: [Errno 101] Network is unreachable",
    "ERROR: Unable to connect to proxy",
])
def test_every_way_the_connection_can_drop_is_a_network_error(raw):
    err = classify_ytdlp_error(raw)
    assert isinstance(err, NetworkError), (
        "misclassifying this throws away the user's partial download")
    assert "winerror" not in err.user_message.lower()
    assert "errno" not in err.user_message.lower()


def test_a_genuinely_missing_video_is_still_not_a_network_error():
    err = classify_ytdlp_error("ERROR: [youtube] abc: Video unavailable")
    assert not isinstance(err, NetworkError)


# ---------- nothing on screen is written for a developer ----------

# Genuine yt-dlp output, including the one that reached a real user's screen.
RAW_YTDLP_ERRORS = [
    "ERROR: [download] Got error: [Errno 11001] getaddrinfo failed. "
    "Giving up after 10 retries",
    "ERROR: unable to extract yt initial data; please report this issue on "
    "https://github.com/yt-dlp/yt-dlp/issues",
    "ERROR: [youtube] xWHHNY6e_hA: Failed to extract any player response",
    "ERROR: Postprocessing: ffmpeg exited with code 1",
    "ERROR: 'NoneType' object has no attribute 'get'",
    "ERROR: [youtube] abc: Unable to extract video data; please report",
    "ERROR: unable to write data: [Errno 28] No space left on device",
    "ERROR: Traceback (most recent call last): KeyError: 'formats'",
    "ERROR: fragment 3 not found, unable to continue",
    "",
]


@pytest.mark.parametrize("raw", RAW_YTDLP_ERRORS)
def test_no_raw_yt_dlp_text_ever_reaches_the_user(raw):
    err = classify_ytdlp_error(raw)
    shown = f"{err.user_message} {err.hint or ''}"
    assert not offenders(shown), (
        f"this would be shown to a user: {shown!r} from {raw!r}")


def test_no_message_or_hint_talks_to_a_developer():
    """Every hint on every error class, and every classified message."""
    bad = []
    for cls in _all_subclasses(DownloaderError):
        for word in offenders(cls.hint):
            bad.append((cls.code, "hint", word))
    for _needles, cls, message in _PATTERNS:
        for word in offenders(message):
            bad.append((cls.code, "message", word))
    assert not bad, f"developer-facing text: {bad}"


def test_the_raw_text_is_still_kept_for_the_log():
    err = classify_ytdlp_error("ERROR: Sign in to confirm your age")
    assert err.detail == "ERROR: Sign in to confirm your age"
    assert "detail" not in err.to_dict(), "the log's copy must not be served"
