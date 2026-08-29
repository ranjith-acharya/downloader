import pytest
from core.errors import (
    DownloaderError, AuthRequiredError, VideoUnavailableError, GeoBlockedError,
    RateLimitedError, NetworkError, PremiereNotStartedError, FFmpegMissingError,
    ExtractionFailedError, classify_ytdlp_error,
)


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
    assert "bot" in err.user_message.lower()
    assert "can't be downloaded" in (err.hint or "").lower()


def test_unmatched_surfaces_verbatim():
    err = classify_ytdlp_error("ERROR: something nobody has ever seen")
    assert isinstance(err, ExtractionFailedError)
    assert "something nobody has ever seen" in err.user_message
    assert "update" in (err.hint or "").lower()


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
