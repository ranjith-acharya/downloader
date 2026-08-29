# YouTube Downloader Phase 1 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local Flask web utility where the user pastes a YouTube URL, sees a curated list of real video/audio formats, picks one, and gets the merged file on disk with live progress and cancel.

**Architecture:** Four layers. `core/` holds pure, Flask-free logic (errors, naming, format curation, job state machine, storage sink) — this is where the tests live. `core/providers/` holds a thin `Provider` protocol with `YouTubeProvider` as its only implementation, so later platforms are additive. `app.py` is a thin HTTP shell that validates, delegates, and serialises. A vanilla-JS page polls a job endpoint every 750 ms.

**Tech Stack:** Python 3.12, Flask 3, yt-dlp (library, not subprocess), ffmpeg 8.1 (already on PATH), python-dotenv, pytest. No frontend framework, no build step, no database.

**Spec:** `docs/superpowers/specs/2026-08-29-youtube-downloader-design.md`

## Global Constraints

Every task's requirements implicitly include these.

- **Python 3.12.** Use `from __future__ import annotations` and PEP 604 unions (`int | None`).
- **Dependencies are exactly:** `Flask`, `yt-dlp`, `python-dotenv`, `pytest`. Adding any other dependency is a spec violation.
- **`core/` must never import Flask.** Every module under `core/` is importable and testable standalone. Violating this breaks the whole test strategy.
- **`FormatOption.selector` is never serialised to a client.** The client sends back an opaque `key`; the server resolves key → selector from its own probe result. This is a security boundary, not a style preference.
- **No persistence.** No database, no ORM, no files written outside `DOWNLOAD_DIR` and its `.incomplete/` subdirectory.
- **Bind `127.0.0.1` only.** Never `0.0.0.0`.
- **Unit tests must not touch the network.** The only networked test is marked `@pytest.mark.network` and skipped by default.
- **All downloads land in `DOWNLOAD_DIR/.incomplete/<job_id>/` first** and move to the final path only on success.
- **Path length limit is 240 characters**, not 260.
- **Codec preference is compatibility-first:** H.264 → VP9 → AV1.

---

## File Structure

| File | Responsibility |
|------|----------------|
| `run.py` | Entrypoint. UTF-8 console, startup checks, temp sweep, `use_reloader=False` |
| `app.py` | Flask factory, 6 routes, Origin guard, error envelope. No business logic |
| `config.py` | Settings from environment with defaults |
| `core/errors.py` | Exception taxonomy + yt-dlp message classification |
| `core/naming.py` | Filename sanitisation, path fitting, collisions, retrying move |
| `core/providers/base.py` | `FormatOption`, `MediaInfo`, `DownloadContext`, `Provider` protocol |
| `core/formats.py` | Raw yt-dlp formats → curated `FormatOption` list |
| `core/providers/youtube.py` | URL normalisation, probe, download |
| `core/providers/__init__.py` | Provider registry, `resolve(url)` |
| `core/sinks.py` | `StorageSink` protocol, `LocalDiskSink` |
| `core/probe_cache.py` | TTL dict for probe results |
| `core/jobs.py` | `Job`, `JobRegistry`, state machine, cancellation |
| `templates/index.html`, `static/app.js`, `static/style.css` | The page |

Dependency direction is strictly downward: `run.py` → `app.py` → `core/*`. Nothing in `core/` imports upward.

---

### Task 1: Project scaffolding

**Files:**
- Create: `requirements.txt`, `pytest.ini`, `.gitignore`, `.env.example`, `core/__init__.py`, `core/providers/__init__.py`, `tests/__init__.py`

**Interfaces:**
- Consumes: nothing
- Produces: a working venv at `.venv/`, `pytest` runnable, `import yt_dlp` and `import flask` succeed

> **Note on git:** the project owner plans to set up `main`/`dev`/`feature/*` branches after phase 1. This task runs a plain local `git init` only, so the phase-1 work is committed as it is built. No remote, no branch strategy — that comes later and is unaffected.

- [ ] **Step 1: Create the virtual environment and install dependencies**

```bash
cd /d/Python/yt_downloader
python -m venv .venv
.venv/Scripts/python.exe -m pip install --upgrade pip
```

- [ ] **Step 2: Write `requirements.txt`**

```
Flask>=3.0,<4.0
yt-dlp>=2025.1.1
python-dotenv>=1.0
pytest>=8.0
```

- [ ] **Step 3: Install and verify**

```bash
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -c "import flask, yt_dlp, dotenv, pytest; print(flask.__version__, yt_dlp.version.__version__)"
```

Expected: two version strings printed, no ImportError.

- [ ] **Step 4: Write `pytest.ini`**

```ini
[pytest]
testpaths = tests
markers =
    network: hits the real network; deselected by default
addopts = -q -m "not network"
```

- [ ] **Step 5: Write `.gitignore`**

```
.venv/
__pycache__/
*.pyc
.env
.pytest_cache/
downloads/
.code-review-graph/
```

- [ ] **Step 6: Write `.env.example`**

```
# Copy to .env and edit. All values are optional; defaults shown.
# DOWNLOAD_DIR=D:/Downloads/yt_downloader
# HOST=127.0.0.1
# PORT=5000
# FFMPEG_LOCATION=
# COOKIES_FROM_BROWSER=
# COOKIES_FILE=
# PROXY=
# PROBE_TIMEOUT=45
```

- [ ] **Step 7: Create empty package files**

```bash
mkdir -p core/providers tests/fixtures static templates
touch core/__init__.py core/providers/__init__.py tests/__init__.py
```

- [ ] **Step 8: Verify pytest runs**

Run: `.venv/Scripts/python.exe -m pytest`
Expected: `no tests ran` — exit code 5, not an error.

- [ ] **Step 9: Initialise git and commit**

```bash
git init
git add .
git commit -m "chore: scaffold project, pin dependencies"
```

---

### Task 2: Error taxonomy

**Files:**
- Create: `core/errors.py`
- Test: `tests/test_errors.py`

**Interfaces:**
- Consumes: nothing
- Produces:
  - `DownloaderError(message, hint=None)` base with class attrs `code: str`, `http_status: int`, `hint: str | None`, instance attr `user_message: str`, method `to_dict() -> dict`
  - Subclasses: `UnsupportedUrlError`, `PlaylistNotSupportedError`, `LiveStreamNotSupportedError`, `PremiereNotStartedError`, `VideoUnavailableError`, `AuthRequiredError`, `GeoBlockedError`, `RateLimitedError`, `NetworkError`, `ProbeTimeoutError`, `FFmpegMissingError`, `DiskFullError`, `StorageError`, `PathTooLongError`, `JobConflictError`, `ExtractionFailedError`
  - `DownloadCancelled(Exception)` — internal, not a `DownloaderError`
  - `classify_ytdlp_error(raw: str) -> DownloaderError`

> `ExtractionFailedError` (`EXTRACTION_FAILED`, 502) is not in the spec's status table but is required by the spec's rule that unmatched messages surface verbatim. It is the fallthrough case.

- [ ] **Step 1: Write the failing tests**

`tests/test_errors.py`:

```python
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
    assert "cookies" in (err.hint or "").lower()


def test_unmatched_surfaces_verbatim():
    err = classify_ytdlp_error("ERROR: something nobody has ever seen")
    assert isinstance(err, ExtractionFailedError)
    assert "something nobody has ever seen" in err.user_message
    assert "yt-dlp" in (err.hint or "")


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_errors.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'core.errors'`

- [ ] **Step 3: Write `core/errors.py`**

```python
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
    code = "AUTH_REQUIRED"
    http_status = 403
    hint = "Set COOKIES_FROM_BROWSER=chrome (or edge/firefox/brave) in .env and restart."


class GeoBlockedError(DownloaderError):
    code = "GEO_BLOCKED"
    http_status = 403
    hint = "Set PROXY in .env to a proxy in a permitted region."


class RateLimitedError(DownloaderError):
    code = "RATE_LIMITED"
    http_status = 429
    hint = "Wait a few minutes. If it persists, set PROXY or COOKIES_FROM_BROWSER in .env."


class NetworkError(DownloaderError):
    code = "NETWORK_ERROR"
    http_status = 502
    hint = "Check your internet connection, then try again."


class ProbeTimeoutError(DownloaderError):
    code = "PROBE_TIMEOUT"
    http_status = 504
    hint = "YouTube was too slow to respond. Try again."


class FFmpegMissingError(DownloaderError):
    code = "FFMPEG_MISSING"
    http_status = 500
    hint = "Install ffmpeg and put it on PATH, or set FFMPEG_LOCATION in .env."


class DiskFullError(DownloaderError):
    code = "DISK_FULL"
    http_status = 507
    hint = "Free up space on the download drive, or change DOWNLOAD_DIR."


class StorageError(DownloaderError):
    code = "STORAGE_ERROR"
    http_status = 500
    hint = "Check that the download folder exists and is writable."


class PathTooLongError(DownloaderError):
    code = "PATH_TOO_LONG"
    http_status = 500
    hint = "Choose a shorter DOWNLOAD_DIR path in .env."


class JobConflictError(DownloaderError):
    code = "JOB_CONFLICT"
    http_status = 409
    hint = "Cancel the running download, or wait for it to finish."


class ExtractionFailedError(DownloaderError):
    code = "EXTRACTION_FAILED"
    http_status = 502
    hint = "YouTube may have changed. Run: pip install -U yt-dlp"


# Ordered most-specific first. A yt-dlp wording change is a one-line fix here.
_PATTERNS: list[tuple[tuple[str, ...], type[DownloaderError], str]] = [
    (("not a bot",), AuthRequiredError,
     "YouTube is asking this download to prove it isn't a bot."),
    (("confirm your age", "age-restricted", "age restricted"), AuthRequiredError,
     "This video is age-restricted and needs a signed-in account."),
    (("members-only", "members only", "channel's members"), AuthRequiredError,
     "This video is for channel members only."),
    (("private video",), VideoUnavailableError,
     "This video is private."),
    (("has been removed", "account associated with this video has been terminated"),
     VideoUnavailableError, "This video has been removed."),
    (("video unavailable", "this video is not available"), VideoUnavailableError,
     "This video is unavailable."),
    (("in your country", "blocked it on copyright grounds"), GeoBlockedError,
     "This video is blocked in your region."),
    (("http error 429", "too many requests"), RateLimitedError,
     "YouTube is rate-limiting you right now."),
    (("live event will begin", "premieres in", "is not currently live"),
     PremiereNotStartedError, "This hasn't started yet."),
    (("urlopen error", "unable to download webpage", "temporary failure in name resolution",
      "timed out", "connection reset", "connection refused"), NetworkError,
     "Couldn't reach YouTube."),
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_errors.py -v`
Expected: PASS, 18 tests.

- [ ] **Step 5: Commit**

```bash
git add core/errors.py tests/test_errors.py
git commit -m "feat(core): error taxonomy and yt-dlp message classification"
```

---

### Task 3: Filenames and paths

**Files:**
- Create: `core/naming.py`
- Test: `tests/test_naming.py`

**Interfaces:**
- Consumes: `core.errors.PathTooLongError`, `core.errors.DiskFullError`, `core.errors.StorageError`
- Produces:
  - `sanitize_stem(title: str) -> str`
  - `fit_stem(directory: Path, stem: str, ext: str, limit: int = 240) -> str`
  - `unique_path(directory: Path, stem: str, ext: str) -> Path`
  - `move_with_retry(src: Path, dst: Path, attempts: int = 5) -> Path`

- [ ] **Step 1: Write the failing tests**

`tests/test_naming.py`:

```python
from pathlib import Path
import pytest
from core.errors import PathTooLongError
from core.naming import sanitize_stem, fit_stem, unique_path, move_with_retry


@pytest.mark.parametrize("raw,expected", [
    ("Normal Title", "Normal Title"),
    ('bad<>:"/\\|?*chars', "bad---------chars"),
    ("trailing dots...", "trailing dots"),
    ("trailing spaces   ", "trailing spaces"),
    ("multiple   inner   spaces", "multiple inner spaces"),
    ("", "video"),
    ("...", "video"),
    ("   ", "video"),
])
def test_sanitize_basic(raw, expected):
    assert sanitize_stem(raw) == expected


@pytest.mark.parametrize("raw", ["CON", "con", "PRN", "NUL", "COM1", "LPT9", "COM0"])
def test_reserved_names_are_prefixed(raw):
    assert sanitize_stem(raw) == "_" + raw


def test_reserved_name_with_extension_in_title():
    # CON.mp4 is also a reserved device name on Windows.
    assert sanitize_stem("CON.mp4") == "_CON.mp4"


def test_not_reserved_when_merely_prefixed():
    assert sanitize_stem("CONCERT") == "CONCERT"


def test_control_characters_removed():
    assert sanitize_stem("a\x00b\x1fc\x7fd") == "abcd"


def test_bidi_overrides_removed():
    # U+202E can make "exe.mp4" render as "4pm.exe".
    assert sanitize_stem("clip\u202egpj.mp4") == "clipgpj.mp4"


def test_emoji_survives():
    assert sanitize_stem("Best song 🔥 ever") == "Best song 🔥 ever"


def test_fit_stem_leaves_short_names_alone():
    assert fit_stem(Path("D:/dl"), "short", ".mp4") == "short"


def test_fit_stem_truncates_long_names_preserving_extension():
    stem = "x" * 400
    out = fit_stem(Path("D:/dl"), stem, ".mp4", limit=100)
    assert len(str(Path("D:/dl") / (out + ".mp4"))) <= 100
    assert set(out) == {"x"}


def test_fit_stem_strips_trailing_dot_left_by_the_cut():
    stem = "y" * 50 + "." + "y" * 50
    out = fit_stem(Path("D:/dl"), stem, ".mp4", limit=len("D:\\dl") + 1 + 52 + 4)
    assert not out.endswith(".")


def test_fit_stem_raises_when_directory_leaves_no_room():
    with pytest.raises(PathTooLongError):
        fit_stem(Path("D:/" + "d" * 230), "name", ".mp4", limit=240)


def test_unique_path_returns_plain_name_when_free(tmp_path):
    assert unique_path(tmp_path, "clip", ".mp4") == tmp_path / "clip.mp4"


def test_unique_path_increments_on_collision(tmp_path):
    (tmp_path / "clip.mp4").write_text("a")
    (tmp_path / "clip (1).mp4").write_text("a")
    assert unique_path(tmp_path, "clip", ".mp4") == tmp_path / "clip (2).mp4"


def test_move_with_retry_moves(tmp_path):
    src = tmp_path / "src.bin"
    src.write_text("payload")
    dst = tmp_path / "out" / "dst.bin"
    dst.parent.mkdir()
    assert move_with_retry(src, dst) == dst
    assert dst.read_text() == "payload"
    assert not src.exists()


def test_move_with_retry_recovers_from_transient_lock(tmp_path, monkeypatch):
    import core.naming as naming
    src = tmp_path / "src.bin"
    src.write_text("payload")
    dst = tmp_path / "dst.bin"
    calls = {"n": 0}
    real_move = naming.shutil.move

    def flaky(a, b):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("locked by antivirus")
        return real_move(a, b)

    monkeypatch.setattr(naming.shutil, "move", flaky)
    monkeypatch.setattr(naming.time, "sleep", lambda _s: None)
    assert move_with_retry(src, dst) == dst
    assert calls["n"] == 3
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_naming.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'core.naming'`

- [ ] **Step 3: Write `core/naming.py`**

```python
"""Turning a video title into a filename that Windows will actually accept.

Every function here is pure except move_with_retry, which touches the disk.
"""
from __future__ import annotations

import errno
import re
import shutil
import time
import unicodedata
import uuid
from pathlib import Path

from core.errors import DiskFullError, PathTooLongError, StorageError

_ILLEGAL_RE = re.compile(r'[<>:"/\\|?*]')
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_BIDI_RE = re.compile("[\u202a-\u202e\u2066-\u2069\u200e\u200f]")
_WS_RE = re.compile(r"\s+")

_RESERVED = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(10)}
    | {f"LPT{i}" for i in range(10)}
)

_COLLISION_HEADROOM = 5  # room for " (12)"


def sanitize_stem(title: str) -> str:
    s = unicodedata.normalize("NFC", title or "")
    s = _BIDI_RE.sub("", s)
    s = _CONTROL_RE.sub("", s)
    s = _ILLEGAL_RE.sub("-", s)
    s = _WS_RE.sub(" ", s).strip()
    s = s.rstrip(". ")
    if not s:
        return "video"
    # CON.mp4 is reserved too: Windows looks at the part before the first dot.
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    return s


def fit_stem(directory: Path, stem: str, ext: str, limit: int = 240) -> str:
    prefix_len = len(str(Path(directory))) + 1 + len(ext)
    budget = limit - prefix_len - _COLLISION_HEADROOM
    if budget < 8:
        raise PathTooLongError(
            f"The download folder path is too long to fit a filename: {directory}"
        )
    if len(stem) <= budget:
        return stem
    return stem[:budget].rstrip(". ") or "video"


def unique_path(directory: Path, stem: str, ext: str) -> Path:
    candidate = directory / f"{stem}{ext}"
    if not candidate.exists():
        return candidate
    for i in range(1, 1000):
        candidate = directory / f"{stem} ({i}){ext}"
        if not candidate.exists():
            return candidate
    return directory / f"{stem} {uuid.uuid4().hex[:8]}{ext}"


def move_with_retry(src: Path, dst: Path, attempts: int = 5) -> Path:
    """Antivirus and Windows Search hold freshly written files open. Retry."""
    delay = 0.2
    last: Exception | None = None
    for _ in range(attempts):
        try:
            shutil.move(str(src), str(dst))
            return dst
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise DiskFullError(
                    f"The drive holding {dst.parent} ran out of space."
                ) from exc
            last = exc
            time.sleep(delay)
            delay = min(delay * 2, 3.0)
    raise StorageError(
        f"Couldn't move the finished file into {dst.parent} after {attempts} attempts."
    ) from last
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_naming.py -v`
Expected: PASS, 26 tests.

- [ ] **Step 5: Commit**

```bash
git add core/naming.py tests/test_naming.py
git commit -m "feat(core): Windows-safe filename handling"
```

---

### Task 4: Core data types

**Files:**
- Create: `core/providers/base.py`
- Test: `tests/test_base_types.py`

**Interfaces:**
- Consumes: nothing
- Produces:
  - `FormatOption` frozen dataclass with fields `key, kind, label, ext, selector, height, fps, vcodec, acodec, abr, filesize, filesize_is_estimate, needs_merge, note, merge_container, postprocess`, and method `to_public_dict() -> dict` which **omits `selector`**
  - `MediaInfo` frozen dataclass with fields `id, title, webpage_url, uploader, duration, thumbnail, is_live, formats, raw_formats, warnings`, methods `format_by_key(key) -> FormatOption | None` and `to_public_dict() -> dict`
  - `format_duration(seconds: int | None) -> str`
  - `DownloadContext` mutable dataclass: `temp_dir, cancel, on_progress, ffmpeg_location, cookies_from_browser, cookies_file, proxy, socket_timeout, fragment_retries`
  - `Provider` protocol: `name`, `matches(url)`, `normalize(url)`, `probe(url, ctx)`, `download(url, fmt, ctx)`

- [ ] **Step 1: Write the failing tests**

`tests/test_base_types.py`:

```python
import pytest
from core.providers.base import FormatOption, MediaInfo, format_duration


def make_fmt(key="v-1080-30", **kw):
    base = dict(key=key, kind="video", label="1080p · MP4 (H.264)", ext="mp4",
                selector="137+bestaudio[ext=m4a]/137+bestaudio")
    base.update(kw)
    return FormatOption(**base)


def test_selector_never_serialised():
    # Security boundary: a client-supplied selector is an injection into
    # yt-dlp's format language.
    public = make_fmt().to_public_dict()
    assert "selector" not in public
    assert public["key"] == "v-1080-30"


def test_public_dict_keeps_display_fields():
    public = make_fmt(filesize=1234, needs_merge=True, note="video only").to_public_dict()
    assert public["filesize"] == 1234
    assert public["needs_merge"] is True
    assert public["note"] == "video only"


def test_format_option_is_immutable():
    with pytest.raises(Exception):
        make_fmt().key = "hacked"


def test_format_by_key():
    a, b = make_fmt("a"), make_fmt("b")
    info = MediaInfo(id="x", title="t", webpage_url="u", formats=(a, b))
    assert info.format_by_key("b") is b
    assert info.format_by_key("nope") is None


def test_media_public_dict_strips_selectors_and_adds_duration_text():
    info = MediaInfo(id="x", title="t", webpage_url="u", duration=213,
                     formats=(make_fmt(),))
    pub = info.to_public_dict()
    assert pub["media"]["duration_text"] == "3:33"
    assert all("selector" not in f for f in pub["formats"])


@pytest.mark.parametrize("secs,text", [
    (None, "—"), (0, "—"), (59, "0:59"), (213, "3:33"),
    (3600, "1:00:00"), (36061, "10:01:01"),
])
def test_format_duration(secs, text):
    assert format_duration(secs) == text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_base_types.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'core.providers.base'`

- [ ] **Step 3: Write `core/providers/base.py`**

```python
"""Types every provider speaks. No provider-specific logic lives here."""
from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_base_types.py -v`
Expected: PASS, 12 tests.

- [ ] **Step 5: Commit**

```bash
git add core/providers/base.py tests/test_base_types.py
git commit -m "feat(core): shared provider data types"
```

---

### Task 5: Format curation

**Files:**
- Create: `core/formats.py`, `tests/fixtures/formats_normal.json`, `tests/fixtures/formats_progressive_only.json`, `tests/fixtures/formats_no_sizes.json`
- Test: `tests/test_formats.py`

**Interfaces:**
- Consumes: `core.providers.base.FormatOption`
- Produces:
  - `curate(raw_formats: list[dict], *, ffmpeg_available: bool = True) -> list[FormatOption]`
  - `summarize_raw(raw_formats: list[dict]) -> list[dict]` — the "Show all" table rows

- [ ] **Step 1: Write the fixtures**

`tests/fixtures/formats_normal.json` — a realistic slice of yt-dlp output: the same 1080p in three codecs, a 720p progressive, audio tracks, and a storyboard that must be dropped.

```json
[
  {"format_id":"sb0","ext":"mhtml","vcodec":"none","acodec":"none","height":90},
  {"format_id":"137","ext":"mp4","vcodec":"avc1.640028","acodec":"none","height":1080,"fps":30,"tbr":4500,"filesize":150000000,"protocol":"https"},
  {"format_id":"248","ext":"webm","vcodec":"vp9","acodec":"none","height":1080,"fps":30,"tbr":3800,"filesize":120000000,"protocol":"https"},
  {"format_id":"399","ext":"mp4","vcodec":"av01.0.08M.08","acodec":"none","height":1080,"fps":30,"tbr":3000,"filesize":95000000,"protocol":"https"},
  {"format_id":"303","ext":"webm","vcodec":"vp9","acodec":"none","height":1080,"fps":60,"tbr":5200,"filesize":170000000,"protocol":"https"},
  {"format_id":"22","ext":"mp4","vcodec":"avc1.64001F","acodec":"mp4a.40.2","height":720,"fps":30,"tbr":1500,"filesize":50000000,"protocol":"https"},
  {"format_id":"140","ext":"m4a","vcodec":"none","acodec":"mp4a.40.2","abr":128,"filesize":3400000,"protocol":"https"},
  {"format_id":"251","ext":"webm","vcodec":"none","acodec":"opus","abr":160,"filesize":4200000,"protocol":"https"}
]
```

`tests/fixtures/formats_progressive_only.json` — an ancient upload with no DASH streams:

```json
[
  {"format_id":"18","ext":"mp4","vcodec":"avc1.42001E","acodec":"mp4a.40.2","height":360,"fps":30,"tbr":600,"filesize":12000000,"protocol":"https"},
  {"format_id":"5","ext":"flv","vcodec":"h263","acodec":"mp3","height":240,"fps":30,"tbr":250,"filesize":5000000,"protocol":"https"}
]
```

`tests/fixtures/formats_no_sizes.json` — nothing reports a size:

```json
[
  {"format_id":"137","ext":"mp4","vcodec":"avc1.640028","acodec":"none","height":1080,"fps":30,"tbr":4500,"protocol":"https"},
  {"format_id":"140","ext":"m4a","vcodec":"none","acodec":"mp4a.40.2","abr":128,"filesize_approx":3300000,"protocol":"https"}
]
```

- [ ] **Step 2: Write the failing tests**

`tests/test_formats.py`:

```python
import json
from pathlib import Path
import pytest
from core.formats import curate, summarize_raw

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture
def normal():
    return load("formats_normal")


def test_storyboards_are_dropped(normal):
    assert all("sb" not in f.key for f in curate(normal))


def test_one_row_per_quality_bucket(normal):
    video = [f for f in curate(normal) if f.kind == "video"]
    labels = [f.label for f in video]
    assert len(labels) == len(set(labels))
    # 1080p30, 1080p60, 720p30
    assert len(video) == 3


def test_h264_wins_over_vp9_and_av1_at_the_same_quality(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 30)
    assert row.vcodec.startswith("avc1"), "compatibility-first ranking violated"
    assert "H.264" in row.label


def test_vp9_only_bucket_falls_through_to_vp9(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 60)
    assert row.vcodec.startswith("vp9")
    assert row.merge_container == "webm/mkv"


def test_merge_rows_are_flagged_and_carry_a_note(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 30)
    assert row.needs_merge is True
    assert "merged" in (row.note or "")
    assert row.selector == "137+bestaudio[ext=m4a]/137+bestaudio"
    assert row.merge_container == "mp4/mkv"


def test_progressive_row_needs_no_merge(normal):
    row = next(f for f in curate(normal) if f.height == 720)
    assert row.needs_merge is False
    assert row.selector == "22"
    assert row.note is None


def test_merge_row_size_includes_the_audio_track(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 30)
    assert row.filesize == 150000000 + 3400000


def test_audio_rows(normal):
    audio = [f for f in curate(normal) if f.kind == "audio"]
    exts = [f.ext for f in audio]
    assert "m4a" in exts and "opus" in exts and "mp3" in exts
    mp3 = next(f for f in audio if f.ext == "mp3")
    assert mp3.postprocess == "mp3-320"
    assert mp3.selector == "bestaudio/best"


def test_mp3_row_omitted_without_ffmpeg(normal):
    audio = [f for f in curate(normal, ffmpeg_available=False) if f.kind == "audio"]
    assert all(f.ext != "mp3" for f in audio)


def test_without_ffmpeg_only_progressive_video_offered(normal):
    video = [f for f in curate(normal, ffmpeg_available=False) if f.kind == "video"]
    assert [f.height for f in video] == [720]
    assert all(not f.needs_merge for f in video)


def test_ordering_is_best_video_first_then_audio_mp3_last(normal):
    rows = curate(normal)
    kinds = [f.kind for f in rows]
    assert kinds == sorted(kinds, key=lambda k: 0 if k == "video" else 1)
    heights = [f.height for f in rows if f.kind == "video"]
    assert heights == sorted(heights, reverse=True)
    assert rows[-1].ext == "mp3"


def test_progressive_only_video_still_produces_rows():
    rows = curate(load("formats_progressive_only"))
    assert [f.height for f in rows if f.kind == "video"] == [360, 240]
    assert all(not f.needs_merge for f in rows if f.kind == "video")


def test_unknown_size_is_never_fabricated():
    rows = curate(load("formats_no_sizes"))
    video = next(f for f in rows if f.kind == "video")
    assert video.filesize is None
    m4a = next(f for f in rows if f.ext == "m4a")
    assert m4a.filesize == 3300000
    assert m4a.filesize_is_estimate is True


def test_empty_input_yields_no_rows():
    assert curate([]) == []


def test_keys_are_unique(normal):
    keys = [f.key for f in curate(normal)]
    assert len(keys) == len(set(keys))


def test_summarize_raw_shape(normal):
    rows = summarize_raw(normal)
    assert len(rows) == len(normal)
    assert set(rows[0]) == {"format_id", "ext", "resolution", "fps", "vcodec",
                            "acodec", "tbr", "filesize", "protocol", "note"}
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_formats.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'core.formats'`

- [ ] **Step 4: Write `core/formats.py`**

```python
"""Turning yt-dlp's 40-60 raw formats into a list a human can choose from.

The ranking is compatibility-first on purpose: AV1 gives smaller files, but a
large share of TVs, phones and editing software will not play it, and nothing
in a raw format list tells the user that.
"""
from __future__ import annotations

from core.providers.base import FormatOption

_MERGE_NOTE = "video only — audio is merged in automatically"


def _vcodec_rank(vcodec: str | None) -> int:
    v = (vcodec or "").lower()
    if v.startswith(("avc1", "h264")):
        return 0
    if v.startswith(("vp9", "vp09")):
        return 1
    if v.startswith(("av01", "av1")):
        return 2
    return 9


_CODEC_LABELS = {0: "H.264", 1: "VP9", 2: "AV1"}


def _vcodec_label(vcodec: str | None) -> str:
    rank = _vcodec_rank(vcodec)
    if rank in _CODEC_LABELS:
        return _CODEC_LABELS[rank]
    return (vcodec or "?").split(".")[0]


def _container_for(vcodec: str | None) -> str:
    """yt-dlp accepts a '/'-separated preference list and picks the first that fits."""
    rank = _vcodec_rank(vcodec)
    if rank == 0:
        return "mp4/mkv"
    if rank in (1, 2):
        return "webm/mkv"
    return "mkv"


def _audio_pref_for(vcodec: str | None) -> str:
    return "m4a" if _vcodec_rank(vcodec) == 0 else "webm"


def _size_of(fmt: dict) -> tuple[int | None, bool]:
    if fmt.get("filesize"):
        return int(fmt["filesize"]), False
    if fmt.get("filesize_approx"):
        return int(fmt["filesize_approx"]), True
    return None, False


def _human_size(size: int | None) -> str:
    if not size:
        return "size unknown"
    mb = size / 1_000_000
    return f"{mb / 1000:.2f} GB" if mb >= 1000 else f"{mb:.0f} MB"


def _is_video(fmt: dict) -> bool:
    return (fmt.get("vcodec") or "none") != "none" and bool(fmt.get("height"))


def _is_audio(fmt: dict) -> bool:
    return (fmt.get("vcodec") or "none") == "none" and (fmt.get("acodec") or "none") != "none"


def curate(raw_formats: list[dict], *, ffmpeg_available: bool = True) -> list[FormatOption]:
    usable = [f for f in raw_formats if f.get("ext") != "mhtml" and f.get("format_id")]
    videos = [f for f in usable if _is_video(f)]
    audios = [f for f in usable if _is_audio(f)]

    if not ffmpeg_available:
        # Without ffmpeg we cannot merge, so only self-contained streams work.
        videos = [f for f in videos if (f.get("acodec") or "none") != "none"]

    best_m4a = max((f for f in audios if f.get("ext") == "m4a"),
                   key=lambda f: f.get("abr") or 0, default=None)
    best_opus = max((f for f in audios if f.get("ext") in ("webm", "opus")),
                    key=lambda f: f.get("abr") or 0, default=None)

    options: list[FormatOption] = []
    options.extend(_video_options(videos, best_m4a, best_opus))
    options.extend(_audio_options(audios, best_m4a, best_opus, ffmpeg_available))
    return options


def _video_options(videos, best_m4a, best_opus) -> list[FormatOption]:
    groups: dict[tuple[int, int], list[dict]] = {}
    for fmt in videos:
        fps = fmt.get("fps") or 0
        bucket = 60 if fps >= 50 else 30
        groups.setdefault((int(fmt["height"]), bucket), []).append(fmt)

    rows: list[FormatOption] = []
    for (height, bucket), items in groups.items():
        items.sort(key=lambda f: (_vcodec_rank(f.get("vcodec")),
                                  -(f.get("tbr") or 0),
                                  -(_size_of(f)[0] or 0)))
        best = items[0]
        vcodec = best.get("vcodec")
        needs_merge = (best.get("acodec") or "none") == "none"
        size, estimated = _size_of(best)

        if needs_merge:
            pref = _audio_pref_for(vcodec)
            selector = f"{best['format_id']}+bestaudio[ext={pref}]/{best['format_id']}+bestaudio"
            container = _container_for(vcodec)
            partner = best_m4a if pref == "m4a" else best_opus
            partner = partner or best_opus or best_m4a
            if size is not None and partner:
                a_size, a_est = _size_of(partner)
                if a_size:
                    size += a_size
                    estimated = estimated or a_est
        else:
            selector = str(best["format_id"])
            container = None

        ext = (container or best.get("ext") or "mp4").split("/")[0]
        quality = f"{height}p60" if bucket == 60 else f"{height}p"
        rows.append(FormatOption(
            key=f"v-{height}-{bucket}",
            kind="video",
            label=f"{quality} · {ext.upper()} ({_vcodec_label(vcodec)})",
            ext=ext,
            selector=selector,
            height=height,
            fps=best.get("fps"),
            vcodec=vcodec,
            acodec=best.get("acodec") if not needs_merge else None,
            filesize=size,
            filesize_is_estimate=estimated,
            needs_merge=needs_merge,
            note=_MERGE_NOTE if needs_merge else None,
            merge_container=container,
        ))

    rows.sort(key=lambda r: (-(r.height or 0), -(r.fps or 0)))
    return rows


def _audio_options(audios, best_m4a, best_opus, ffmpeg_available) -> list[FormatOption]:
    rows: list[FormatOption] = []
    for fmt, ext, name in ((best_m4a, "m4a", "AAC"), (best_opus, "opus", "Opus")):
        if not fmt:
            continue
        size, estimated = _size_of(fmt)
        abr = fmt.get("abr")
        rows.append(FormatOption(
            key=f"a-{ext}",
            kind="audio",
            label=f"Audio only · {ext.upper()} ({name}{f', {abr:.0f} kbps' if abr else ''})",
            ext=ext,
            selector=str(fmt["format_id"]),
            acodec=fmt.get("acodec"),
            abr=abr,
            filesize=size,
            filesize_is_estimate=estimated,
        ))
    rows.sort(key=lambda r: -(r.abr or 0))

    if audios and ffmpeg_available:
        rows.append(FormatOption(
            key="a-mp3-320",
            kind="audio",
            label="Audio only · MP3 (320 kbps, converted)",
            ext="mp3",
            selector="bestaudio/best",
            abr=320,
            postprocess="mp3-320",
            note="re-encoded from YouTube's audio — plays anywhere",
        ))
    return rows


def summarize_raw(raw_formats: list[dict]) -> list[dict]:
    """Rows for the 'Show all formats' table. Straight passthrough, no judgement."""
    out = []
    for fmt in raw_formats:
        height, width = fmt.get("height"), fmt.get("width")
        resolution = fmt.get("resolution") or (
            f"{width}x{height}" if width and height else ("audio only" if _is_audio(fmt) else "—")
        )
        size, estimated = _size_of(fmt)
        out.append({
            "format_id": fmt.get("format_id"),
            "ext": fmt.get("ext"),
            "resolution": resolution,
            "fps": fmt.get("fps"),
            "vcodec": fmt.get("vcodec"),
            "acodec": fmt.get("acodec"),
            "tbr": fmt.get("tbr"),
            "filesize": size,
            "protocol": fmt.get("protocol"),
            "note": ("~" + _human_size(size)) if estimated else _human_size(size),
        })
    return out
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_formats.py -v`
Expected: PASS, 16 tests.

- [ ] **Step 6: Commit**

```bash
git add core/formats.py tests/test_formats.py tests/fixtures/
git commit -m "feat(core): compatibility-first format curation"
```

---

### Task 6: Configuration and storage sink

**Files:**
- Create: `config.py`, `core/sinks.py`, `core/probe_cache.py`
- Test: `tests/test_sinks.py`, `tests/test_probe_cache.py`

**Interfaces:**
- Consumes: `core.naming.*`, `core.errors.*`
- Produces:
  - `config.Settings` dataclass + `config.load_settings() -> Settings` with fields `download_dir: Path, host: str, port: int, ffmpeg_location: str | None, cookies_from_browser, cookies_file, proxy, probe_timeout, socket_timeout, fragment_retries, max_path_len, temp_sweep_hours, job_history_max`
  - `config.detect_ffmpeg(explicit: str | None) -> tuple[bool, str | None, str | None]` → `(available, location, version)`
  - `core.sinks.LocalDiskSink(download_dir, max_path_len=240)` with `ensure_writable()`, `temp_dir_for(job_id) -> Path`, `commit(temp_file, title) -> Path`, `discard(job_id)`, `sweep(hours)`
  - `core.probe_cache.ProbeCache(ttl_seconds=600, max_entries=100)` with `get(url)`, `put(url, info)`

- [ ] **Step 1: Write the failing tests**

`tests/test_sinks.py`:

```python
import time
from pathlib import Path
import pytest
from core.errors import StorageError
from core.sinks import LocalDiskSink


def test_ensure_writable_creates_the_directory(tmp_path):
    target = tmp_path / "does" / "not" / "exist"
    LocalDiskSink(target).ensure_writable()
    assert target.is_dir()


def test_ensure_writable_raises_on_a_file_in_the_way(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("i am a file")
    with pytest.raises(StorageError):
        LocalDiskSink(blocker).ensure_writable()


def test_temp_dir_is_isolated_per_job(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    a, b = sink.temp_dir_for("job-a"), sink.temp_dir_for("job-b")
    assert a != b and a.is_dir() and b.is_dir()
    assert a.parent.name == ".incomplete"


def test_commit_moves_and_names_the_file(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    temp = sink.temp_dir_for("j1")
    src = temp / "download.mp4"
    src.write_text("data")
    out = sink.commit(src, 'My: Video <Title>')
    assert out.parent == tmp_path
    assert out.name == "My- Video -Title-.mp4"
    assert out.read_text() == "data"


def test_commit_never_leaves_a_partial_in_the_download_dir(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    temp = sink.temp_dir_for("j1")
    (temp / "download.part").write_text("half")
    assert list(tmp_path.glob("*.part")) == []


def test_discard_removes_the_whole_temp_dir(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    temp = sink.temp_dir_for("j1")
    (temp / "download.part").write_text("half")
    sink.discard("j1")
    assert not temp.exists()


def test_sweep_removes_only_stale_temp_dirs(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    fresh = sink.temp_dir_for("fresh")
    stale = sink.temp_dir_for("stale")
    old = time.time() - 60 * 60 * 48
    import os
    os.utime(stale, (old, old))
    removed = sink.sweep(hours=24)
    assert removed == 1
    assert fresh.exists() and not stale.exists()
```

`tests/test_probe_cache.py`:

```python
from core.probe_cache import ProbeCache


def test_put_then_get():
    cache = ProbeCache()
    cache.put("u", "value")
    assert cache.get("u") == "value"


def test_miss_returns_none():
    assert ProbeCache().get("nothing") is None


def test_entries_expire(monkeypatch):
    import core.probe_cache as mod
    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    cache = ProbeCache(ttl_seconds=10)
    cache.put("u", "value")
    now[0] += 9
    assert cache.get("u") == "value"
    now[0] += 2
    assert cache.get("u") is None


def test_oldest_entry_is_evicted_at_capacity():
    cache = ProbeCache(max_entries=2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("c", 3)
    assert cache.get("a") is None
    assert cache.get("b") == 2 and cache.get("c") == 3
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_sinks.py tests/test_probe_cache.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Write `config.py`**

```python
"""Settings, read from the environment with sane defaults."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _str(name: str) -> str | None:
    value = (os.environ.get(name) or "").strip()
    return value or None


@dataclass(frozen=True)
class Settings:
    download_dir: Path
    host: str = "127.0.0.1"
    port: int = 5000
    ffmpeg_location: str | None = None
    cookies_from_browser: str | None = None
    cookies_file: str | None = None
    proxy: str | None = None
    probe_timeout: int = 45
    socket_timeout: int = 20
    fragment_retries: int = 10
    max_path_len: int = 240
    temp_sweep_hours: int = 24
    job_history_max: int = 20


def load_settings() -> Settings:
    default_dir = Path.home() / "Downloads" / "yt_downloader"
    return Settings(
        download_dir=Path(os.environ.get("DOWNLOAD_DIR") or default_dir).expanduser(),
        host="127.0.0.1",  # never configurable: see the spec's security section
        port=_int("PORT", 5000),
        ffmpeg_location=_str("FFMPEG_LOCATION"),
        cookies_from_browser=_str("COOKIES_FROM_BROWSER"),
        cookies_file=_str("COOKIES_FILE"),
        proxy=_str("PROXY"),
        probe_timeout=_int("PROBE_TIMEOUT", 45),
        socket_timeout=_int("SOCKET_TIMEOUT", 20),
        fragment_retries=_int("FRAGMENT_RETRIES", 10),
        max_path_len=_int("MAX_PATH_LEN", 240),
        temp_sweep_hours=_int("TEMP_SWEEP_HOURS", 24),
        job_history_max=_int("JOB_HISTORY_MAX", 20),
    )


def detect_ffmpeg(explicit: str | None = None) -> tuple[bool, str | None, str | None]:
    """Returns (available, location, version)."""
    binary = None
    if explicit:
        candidate = Path(explicit)
        binary = str(candidate / "ffmpeg.exe") if candidate.is_dir() else explicit
    else:
        binary = shutil.which("ffmpeg")
    if not binary or not Path(binary).exists():
        return False, None, None
    try:
        out = subprocess.run([binary, "-version"], capture_output=True, text=True,
                             timeout=10).stdout
        match = re.search(r"ffmpeg version (\S+)", out)
        return True, str(Path(binary).parent), (match.group(1) if match else "unknown")
    except (OSError, subprocess.SubprocessError):
        return False, None, None
```

- [ ] **Step 4: Write `core/sinks.py`**

```python
"""Where finished files go. Swapping this class is how hosted mode arrives."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Protocol

from core.errors import StorageError
from core.naming import fit_stem, move_with_retry, sanitize_stem, unique_path

TEMP_DIRNAME = ".incomplete"


class StorageSink(Protocol):
    def ensure_writable(self) -> None: ...
    def temp_dir_for(self, job_id: str) -> Path: ...
    def commit(self, temp_file: Path, title: str) -> Path: ...
    def discard(self, job_id: str) -> None: ...


class LocalDiskSink:
    def __init__(self, download_dir: Path, max_path_len: int = 240) -> None:
        self.download_dir = Path(download_dir)
        self.max_path_len = max_path_len

    @property
    def temp_root(self) -> Path:
        return self.download_dir / TEMP_DIRNAME

    def ensure_writable(self) -> None:
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            self.temp_root.mkdir(parents=True, exist_ok=True)
            probe = self.download_dir / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise StorageError(
                f"The download folder isn't usable: {self.download_dir} ({exc.strerror or exc})"
            ) from exc

    def temp_dir_for(self, job_id: str) -> Path:
        path = self.temp_root / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def commit(self, temp_file: Path, title: str) -> Path:
        ext = temp_file.suffix or ".bin"
        stem = fit_stem(self.download_dir, sanitize_stem(title), ext, self.max_path_len)
        destination = unique_path(self.download_dir, stem, ext)
        return move_with_retry(temp_file, destination)

    def discard(self, job_id: str) -> None:
        shutil.rmtree(self.temp_root / job_id, ignore_errors=True)

    def sweep(self, hours: int = 24) -> int:
        """Remove temp dirs orphaned by a crash or a kill. Returns how many."""
        if not self.temp_root.is_dir():
            return 0
        cutoff = time.time() - hours * 3600
        removed = 0
        for child in self.temp_root.iterdir():
            try:
                if child.is_dir() and child.stat().st_mtime < cutoff:
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed
```

- [ ] **Step 5: Write `core/probe_cache.py`**

```python
"""A dict with a clock. Explicitly not a database."""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any


class ProbeCache:
    def __init__(self, ttl_seconds: int = 600, max_entries: int = 100) -> None:
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            stored_at, value = entry
            if time.monotonic() - stored_at > self.ttl:
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return value

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = (time.monotonic(), value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_sinks.py tests/test_probe_cache.py -v`
Expected: PASS, 11 tests.

- [ ] **Step 7: Commit**

```bash
git add config.py core/sinks.py core/probe_cache.py tests/test_sinks.py tests/test_probe_cache.py
git commit -m "feat(core): settings, local disk sink, probe cache"
```

---

### Task 7: YouTube URL normalisation

**Files:**
- Create: `core/providers/youtube.py` (URL half only), `core/providers/__init__.py`
- Test: `tests/test_youtube_urls.py`

**Interfaces:**
- Consumes: `core.errors.*`, `core.providers.base.Provider`
- Produces:
  - `YouTubeProvider.name = "youtube"`
  - `YouTubeProvider.matches(url) -> bool`
  - `YouTubeProvider.normalize(url) -> str` — canonical `https://www.youtube.com/watch?v=<id>`, raising `PlaylistNotSupportedError` / `UnsupportedUrlError`
  - `core.providers.resolve(url) -> Provider` — raises `UnsupportedUrlError` naming the host

- [ ] **Step 1: Write the failing tests**

`tests/test_youtube_urls.py`:

```python
import pytest
from core.errors import PlaylistNotSupportedError, UnsupportedUrlError
from core.providers import resolve
from core.providers.youtube import YouTubeProvider

P = YouTubeProvider()
CANON = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "http://youtube.com/watch?v=dQw4w9WgXcQ",
    "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://music.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtu.be/dQw4w9WgXcQ",
    "https://www.youtube.com/shorts/dQw4w9WgXcQ",
    "https://www.youtube.com/embed/dQw4w9WgXcQ",
    "https://www.youtube.com/live/dQw4w9WgXcQ",
    "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
    "www.youtube.com/watch?v=dQw4w9WgXcQ",
    "  https://youtu.be/dQw4w9WgXcQ  ",
    "<https://youtu.be/dQw4w9WgXcQ>",
    '"https://youtu.be/dQw4w9WgXcQ"',
])
def test_all_shapes_normalise_to_canonical(url):
    assert P.normalize(url) == CANON


def test_playlist_parameter_on_a_watch_url_is_ignored():
    # The most common paste in the world: copied from the player mid-playlist.
    assert P.normalize(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabc123&index=4"
    ) == CANON


def test_timestamp_is_ignored():
    assert P.normalize("https://youtu.be/dQw4w9WgXcQ?t=120") == CANON


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/playlist?list=PLabc123",
    "https://www.youtube.com/@SomeChannel",
    "https://www.youtube.com/@SomeChannel/videos",
    "https://www.youtube.com/channel/UCabc123",
    "https://www.youtube.com/c/SomeChannel",
    "https://www.youtube.com/user/SomeUser",
])
def test_playlists_and_channels_are_rejected_specifically(url):
    with pytest.raises(PlaylistNotSupportedError):
        P.normalize(url)


@pytest.mark.parametrize("url", [
    "https://vimeo.com/12345",
    "https://www.instagram.com/reel/abc/",
    "not a url at all",
    "",
    "https://www.youtube.com/watch?v=tooshort",
    "https://www.youtube.com/watch",
    "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
])
def test_bad_input_is_rejected(url):
    with pytest.raises(UnsupportedUrlError):
        P.normalize(url)


def test_absurdly_long_input_is_rejected():
    with pytest.raises(UnsupportedUrlError):
        P.normalize("https://youtu.be/dQw4w9WgXcQ?x=" + "a" * 3000)


def test_matches_is_consistent_with_normalize():
    assert P.matches("https://youtu.be/dQw4w9WgXcQ")
    assert P.matches("https://www.youtube.com/playlist?list=PLabc")  # ours to reject
    assert not P.matches("https://vimeo.com/12345")


def test_resolve_returns_the_youtube_provider():
    assert resolve("https://youtu.be/dQw4w9WgXcQ").name == "youtube"


def test_resolve_names_the_unsupported_host():
    with pytest.raises(UnsupportedUrlError) as exc:
        resolve("https://www.tiktok.com/@someone/video/123")
    assert "tiktok" in str(exc.value).lower()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_youtube_urls.py -v`
Expected: FAIL — `ImportError: cannot import name 'YouTubeProvider'`

- [ ] **Step 3: Write the URL half of `core/providers/youtube.py`**

```python
"""YouTube provider. URL handling first; probe and download follow in Task 8."""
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
```

- [ ] **Step 4: Write `core/providers/__init__.py`**

```python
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_youtube_urls.py -v`
Expected: PASS, 32 tests.

- [ ] **Step 6: Commit**

```bash
git add core/providers/youtube.py core/providers/__init__.py tests/test_youtube_urls.py
git commit -m "feat(providers): YouTube URL normalisation and provider registry"
```

---

### Task 8: YouTube probe and download

**Files:**
- Modify: `core/providers/youtube.py` (append `probe` and `download`)
- Test: `tests/test_youtube_probe.py`

**Interfaces:**
- Consumes: `core.formats.curate`, `core.formats.summarize_raw`, `core.providers.base.{MediaInfo, DownloadContext, FormatOption}`, `core.errors.*`
- Produces:
  - `YouTubeProvider.probe(url, ctx=None, *, ffmpeg_available=True, timeout=45) -> MediaInfo`
  - `YouTubeProvider.download(url, fmt, ctx) -> Path`
  - `YouTubeProvider._build_info(raw_info, ffmpeg_available) -> MediaInfo` — the pure part, which is what the tests exercise

- [ ] **Step 1: Write the failing tests**

`tests/test_youtube_probe.py`:

```python
import json
from pathlib import Path
import pytest
from core.errors import LiveStreamNotSupportedError, PremiereNotStartedError
from core.providers.youtube import YouTubeProvider

P = YouTubeProvider()
FIXTURES = Path(__file__).parent / "fixtures"


def raw_info(**overrides):
    info = {
        "id": "dQw4w9WgXcQ",
        "title": "Never Gonna Give You Up",
        "uploader": "Rick Astley",
        "duration": 213,
        "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hq.jpg",
        "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "is_live": False,
        "live_status": "not_live",
        "formats": json.loads((FIXTURES / "formats_normal.json").read_text()),
    }
    info.update(overrides)
    return info


def test_build_info_maps_metadata():
    info = P._build_info(raw_info(), ffmpeg_available=True)
    assert info.id == "dQw4w9WgXcQ"
    assert info.title == "Never Gonna Give You Up"
    assert info.uploader == "Rick Astley"
    assert info.duration == 213
    assert info.is_live is False


def test_build_info_curates_and_keeps_raw():
    info = P._build_info(raw_info(), ffmpeg_available=True)
    assert len(info.formats) > 0
    assert len(info.raw_formats) == 8
    assert info.format_by_key("v-1080-30") is not None


def test_live_stream_is_rejected():
    with pytest.raises(LiveStreamNotSupportedError):
        P._build_info(raw_info(is_live=True, live_status="is_live"), ffmpeg_available=True)


def test_upcoming_premiere_is_rejected_with_the_time():
    with pytest.raises(PremiereNotStartedError) as exc:
        P._build_info(
            raw_info(live_status="is_upcoming", release_timestamp=1735689600),
            ffmpeg_available=True,
        )
    assert "2025" in str(exc.value)


def test_post_live_video_warns_about_partial_formats():
    info = P._build_info(raw_info(live_status="post_live"), ffmpeg_available=True)
    assert any("still processing" in w for w in info.warnings)


def test_missing_ffmpeg_produces_a_warning_and_progressive_only():
    info = P._build_info(raw_info(), ffmpeg_available=False)
    assert any("ffmpeg" in w.lower() for w in info.warnings)
    assert all(not f.needs_merge for f in info.formats)


def test_long_video_warns_about_size():
    info = P._build_info(raw_info(duration=36000), ffmpeg_available=True)
    assert any("long video" in w.lower() for w in info.warnings)


def test_no_usable_formats_warns():
    info = P._build_info(raw_info(formats=[]), ffmpeg_available=True)
    assert info.formats == ()
    assert any("no downloadable" in w.lower() for w in info.warnings)


def test_missing_title_falls_back():
    info = P._build_info(raw_info(title=None), ffmpeg_available=True)
    assert info.title == "dQw4w9WgXcQ"


@pytest.mark.network
def test_real_probe_against_a_stable_video():
    # Blender Foundation's "Big Buck Bunny" mirror — Creative Commons, long-lived.
    info = P.probe("https://www.youtube.com/watch?v=YE7VzlLtp-4")
    assert info.formats
    assert info.duration and info.duration > 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_youtube_probe.py -v`
Expected: FAIL — `AttributeError: 'YouTubeProvider' object has no attribute '_build_info'`

- [ ] **Step 3: Append to `core/providers/youtube.py`**

Add these imports at the top of the file:

```python
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timezone
from pathlib import Path

import yt_dlp
from yt_dlp.utils import DownloadError as YtDlpDownloadError

from core.errors import (
    DownloadCancelled, LiveStreamNotSupportedError, PremiereNotStartedError,
    ProbeTimeoutError, classify_ytdlp_error,
)
from core.formats import curate, summarize_raw
from core.providers.base import DownloadContext, FormatOption, MediaInfo
```

Add these methods to `YouTubeProvider`:

```python
    # ---------------- probe ----------------

    def probe(self, url: str, ctx: DownloadContext | None = None, *,
              ffmpeg_available: bool = True, timeout: int = 45) -> MediaInfo:
        canonical = self.normalize(url)
        opts = self._base_opts(ctx) | {"skip_download": True}

        def _extract():
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(canonical, download=False)

        # socket_timeout bounds each socket; this bounds the whole extraction.
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_extract)
            try:
                raw = future.result(timeout=timeout)
            except FuturesTimeout:
                raise ProbeTimeoutError(
                    f"YouTube didn't respond within {timeout} seconds."
                ) from None
            except YtDlpDownloadError as exc:
                raise classify_ytdlp_error(str(exc)) from exc

        return self._build_info(raw, ffmpeg_available=ffmpeg_available)

    def _build_info(self, raw: dict, *, ffmpeg_available: bool = True) -> MediaInfo:
        live_status = raw.get("live_status")
        if raw.get("is_live") or live_status == "is_live":
            raise LiveStreamNotSupportedError(
                "This is a live stream. Live capture isn't supported yet."
            )
        if live_status == "is_upcoming":
            when = raw.get("release_timestamp")
            when_text = (
                datetime.fromtimestamp(when, tz=timezone.utc).strftime("%d %b %Y, %H:%M UTC")
                if when else "an unannounced time"
            )
            raise PremiereNotStartedError(f"This premieres at {when_text}.")

        raw_formats = list(raw.get("formats") or [])
        options = curate(raw_formats, ffmpeg_available=ffmpeg_available)

        warnings: list[str] = []
        if not ffmpeg_available:
            warnings.append(
                "ffmpeg wasn't found, so only formats that already contain both "
                "video and audio are listed. Install ffmpeg for 1080p and above."
            )
        if live_status == "post_live":
            warnings.append(
                "This stream just ended and YouTube is still processing it — "
                "the format list may be incomplete."
            )
        duration = raw.get("duration")
        if duration and duration > 3 * 3600:
            warnings.append(
                f"That's a long video ({duration // 3600}h+). Expect a large file "
                "and a long download."
            )
        if not options:
            warnings.append("No downloadable formats were found for this video.")

        return MediaInfo(
            id=raw.get("id") or "",
            title=raw.get("title") or raw.get("id") or "video",
            webpage_url=raw.get("webpage_url") or "",
            uploader=raw.get("uploader") or raw.get("channel"),
            duration=duration,
            thumbnail=raw.get("thumbnail"),
            is_live=bool(raw.get("is_live")),
            formats=tuple(options),
            raw_formats=tuple(summarize_raw(raw_formats)),
            warnings=tuple(warnings),
        )

    # ---------------- download ----------------

    def download(self, url: str, fmt: FormatOption, ctx: DownloadContext) -> Path:
        canonical = self.normalize(url)

        def progress_hook(status: dict) -> None:
            if ctx.cancel.is_set():
                raise DownloadCancelled()
            ctx.on_progress(status)

        def postprocessor_hook(status: dict) -> None:
            ctx.on_progress({
                "status": "postprocessing",
                "postprocessor": status.get("postprocessor"),
                "pp_status": status.get("status"),
            })

        opts = self._base_opts(ctx) | {
            "format": fmt.selector,
            "outtmpl": {"default": str(ctx.temp_dir / "download.%(ext)s")},
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "overwrites": True,
            "noprogress": True,
            "retries": ctx.fragment_retries,
            "fragment_retries": ctx.fragment_retries,
            "continuedl": True,
        }
        if fmt.merge_container:
            opts["merge_output_format"] = fmt.merge_container
        if fmt.postprocess == "mp3-320":
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "320",
            }]

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(canonical, download=True)
        except YtDlpDownloadError as exc:
            # yt-dlp wraps whatever a hook raised, so ask the event directly.
            if ctx.cancel.is_set():
                raise DownloadCancelled() from exc
            raise classify_ytdlp_error(str(exc)) from exc

        return self._produced_file(info, ctx.temp_dir)

    @staticmethod
    def _produced_file(info: dict, temp_dir: Path) -> Path:
        requested = (info or {}).get("requested_downloads") or []
        for entry in requested:
            path = entry.get("filepath")
            if path and Path(path).exists():
                return Path(path)
        candidates = [p for p in temp_dir.iterdir()
                      if p.is_file() and not p.name.endswith(".part")]
        if not candidates:
            raise StorageError("The download finished but produced no file.")
        return max(candidates, key=lambda p: p.stat().st_size)

    @staticmethod
    def _base_opts(ctx: DownloadContext | None) -> dict:
        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "noprogress": True,
            "socket_timeout": ctx.socket_timeout if ctx else 20,
        }
        if ctx:
            if ctx.ffmpeg_location:
                opts["ffmpeg_location"] = ctx.ffmpeg_location
            if ctx.cookies_file:
                opts["cookiefile"] = ctx.cookies_file
            elif ctx.cookies_from_browser:
                opts["cookiesfrombrowser"] = (ctx.cookies_from_browser,)
            if ctx.proxy:
                opts["proxy"] = ctx.proxy
        return opts
```

Also add `StorageError` to the imports from `core.errors`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_youtube_probe.py -v`
Expected: PASS, 9 tests (the `network` one is deselected).

- [ ] **Step 5: Verify the networked path once, by hand**

Run: `.venv/Scripts/python.exe -m pytest tests/test_youtube_probe.py -m network -v`
Expected: PASS. If it fails with a bot check, that is itself informative — note it and continue; the unit tests are the gate.

- [ ] **Step 6: Commit**

```bash
git add core/providers/youtube.py tests/test_youtube_probe.py
git commit -m "feat(providers): YouTube probe and download with cancellable hooks"
```

---

### Task 9: Job registry

**Files:**
- Create: `core/jobs.py`
- Test: `tests/test_jobs.py`

**Interfaces:**
- Consumes: `core.errors.{JobConflictError, DownloadCancelled, DownloaderError}`
- Produces:
  - `JobState` str-enum: `QUEUED, PROBING, DOWNLOADING, MERGING, CONVERTING, FINALIZING, COMPLETED, CANCELLING, CANCELLED, FAILED`
  - `TERMINAL_STATES: frozenset[JobState]`
  - `JobRegistry(history_max=20)` with `start(url, format_key, title, expected_total, runner) -> str`, `snapshot(job_id) -> dict | None`, `active_snapshot() -> dict | None`, `cancel(job_id) -> dict | None`, `wait(job_id, timeout)` (test helper)
  - `runner` signature: `runner(reporter: JobReporter) -> Path`
  - `JobReporter` with `.cancel: threading.Event`, `.on_progress(status: dict)`, `.set_phase(state, phase)`

- [ ] **Step 1: Write the failing tests**

`tests/test_jobs.py`:

```python
import threading
import time
from pathlib import Path
import pytest
from core.errors import DownloadCancelled, JobConflictError, NetworkError
from core.jobs import JobRegistry, JobState


def make_registry():
    return JobRegistry(history_max=3)


def test_successful_job_reaches_completed(tmp_path):
    reg = make_registry()
    out = tmp_path / "done.mp4"
    out.write_text("x")

    def runner(rep):
        rep.on_progress({"status": "downloading", "downloaded_bytes": 50,
                         "total_bytes": 100, "speed": 1000.0, "eta": 3})
        return out

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=100, runner=runner)
    reg.wait(job_id, timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["state"] == JobState.COMPLETED
    assert snap["percent"] == 100.0
    assert snap["output_path"] == str(out)
    assert snap["error"] is None


def test_second_job_is_rejected_with_conflict():
    reg = make_registry()
    gate = threading.Event()

    def slow(rep):
        gate.wait(timeout=5)
        return Path("x")

    first = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=slow)
    with pytest.raises(JobConflictError):
        reg.start(url="u2", format_key="k", title="T2", expected_total=1, runner=slow)
    gate.set()
    reg.wait(first, timeout=5)


def test_job_can_start_after_the_previous_one_finishes(tmp_path):
    reg = make_registry()
    out = tmp_path / "a.mp4"
    out.write_text("x")
    first = reg.start(url="u", format_key="k", title="T", expected_total=1,
                      runner=lambda rep: out)
    reg.wait(first, timeout=5)
    second = reg.start(url="u", format_key="k", title="T2", expected_total=1,
                       runner=lambda rep: out)
    reg.wait(second, timeout=5)
    assert reg.snapshot(second)["state"] == JobState.COMPLETED


def test_progress_is_reported():
    reg = make_registry()
    seen = threading.Event()

    def runner(rep):
        rep.on_progress({"status": "downloading", "downloaded_bytes": 25,
                         "total_bytes": 100, "speed": 2048.0, "eta": 10})
        seen.set()
        time.sleep(0.05)
        return Path("x")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=100, runner=runner)
    seen.wait(timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["downloaded_bytes"] == 25
    assert snap["percent"] == pytest.approx(25.0)
    assert snap["speed"] == 2048.0
    reg.wait(job_id, timeout=5)


def test_cancel_sets_the_event_and_ends_cancelled():
    reg = make_registry()
    started = threading.Event()

    def runner(rep):
        started.set()
        for _ in range(200):
            if rep.cancel.is_set():
                raise DownloadCancelled()
            time.sleep(0.01)
        return Path("x")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    started.wait(timeout=5)
    reg.cancel(job_id)
    reg.wait(job_id, timeout=5)
    assert reg.snapshot(job_id)["state"] == JobState.CANCELLED


def test_cancel_during_postprocessing_reports_cancelling_then_cancelled():
    reg = make_registry()
    in_pp = threading.Event()
    release = threading.Event()

    def runner(rep):
        rep.set_phase(JobState.MERGING, "Merging video and audio")
        in_pp.set()
        release.wait(timeout=5)
        if rep.cancel.is_set():
            raise DownloadCancelled()
        return Path("x")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    in_pp.wait(timeout=5)
    reg.cancel(job_id)
    assert reg.snapshot(job_id)["state"] == JobState.CANCELLING
    assert "cancel" in reg.snapshot(job_id)["phase"].lower()
    release.set()
    reg.wait(job_id, timeout=5)
    assert reg.snapshot(job_id)["state"] == JobState.CANCELLED


def test_failure_records_the_typed_error():
    reg = make_registry()

    def runner(rep):
        raise NetworkError("Couldn't reach YouTube.")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    reg.wait(job_id, timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["state"] == JobState.FAILED
    assert snap["error"]["code"] == "NETWORK_ERROR"
    assert snap["error"]["hint"]


def test_unexpected_exception_is_still_reported():
    reg = make_registry()

    def runner(rep):
        raise ZeroDivisionError("boom")

    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1, runner=runner)
    reg.wait(job_id, timeout=5)
    snap = reg.snapshot(job_id)
    assert snap["state"] == JobState.FAILED
    assert "boom" in snap["error"]["message"]


def test_active_snapshot_is_none_when_idle(tmp_path):
    reg = make_registry()
    assert reg.active_snapshot() is None
    out = tmp_path / "a.mp4"
    out.write_text("x")
    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1,
                       runner=lambda rep: out)
    reg.wait(job_id, timeout=5)
    assert reg.active_snapshot() is None


def test_history_is_capped(tmp_path):
    reg = make_registry()  # history_max=3
    out = tmp_path / "a.mp4"
    out.write_text("x")
    ids = []
    for _ in range(5):
        job_id = reg.start(url="u", format_key="k", title="T", expected_total=1,
                           runner=lambda rep: out)
        reg.wait(job_id, timeout=5)
        ids.append(job_id)
    assert reg.snapshot(ids[0]) is None
    assert reg.snapshot(ids[-1]) is not None


def test_cancelling_a_finished_job_is_a_noop(tmp_path):
    reg = make_registry()
    out = tmp_path / "a.mp4"
    out.write_text("x")
    job_id = reg.start(url="u", format_key="k", title="T", expected_total=1,
                       runner=lambda rep: out)
    reg.wait(job_id, timeout=5)
    assert reg.cancel(job_id)["state"] == JobState.COMPLETED


def test_snapshot_of_unknown_job_is_none():
    assert make_registry().snapshot("nope") is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_jobs.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'core.jobs'`

- [ ] **Step 3: Write `core/jobs.py`**

```python
"""One download at a time, with honest progress and a cancel that works.

Nothing here knows about yt-dlp: the caller supplies a runner. That is what
makes this file testable in milliseconds with no network.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from core.errors import DownloadCancelled, DownloaderError, JobConflictError


class JobState(str, Enum):
    QUEUED = "queued"
    PROBING = "probing"
    DOWNLOADING = "downloading"
    MERGING = "merging"
    CONVERTING = "converting"
    FINALIZING = "finalizing"
    COMPLETED = "completed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    FAILED = "failed"


TERMINAL_STATES = frozenset({JobState.COMPLETED, JobState.CANCELLED, JobState.FAILED})
_POSTPROCESS_STATES = frozenset({JobState.MERGING, JobState.CONVERTING, JobState.FINALIZING})


@dataclass
class Job:
    id: str
    url: str
    format_key: str
    title: str
    expected_total: int | None
    state: JobState = JobState.QUEUED
    phase: str = "Starting"
    downloaded_bytes: int = 0
    finished_bytes: int = 0
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | None = None
    output_path: str | None = None
    filename: str | None = None
    error: dict | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None


class JobReporter:
    """The handle a runner gets. Deliberately tiny."""

    def __init__(self, registry: "JobRegistry", job_id: str, cancel: threading.Event) -> None:
        self._registry = registry
        self._job_id = job_id
        self.cancel = cancel

    def on_progress(self, status: dict) -> None:
        self._registry._apply_progress(self._job_id, status)

    def set_phase(self, state: JobState, phase: str) -> None:
        self._registry._set_phase(self._job_id, state, phase)


class JobRegistry:
    def __init__(self, history_max: int = 20) -> None:
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._active_id: str | None = None
        self._cancels: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        self.history_max = history_max

    # ---------- public ----------

    def start(self, *, url: str, format_key: str, title: str,
              expected_total: int | None, runner: Callable[[JobReporter], Path]) -> str:
        with self._lock:
            if self._active_id is not None:
                active = self._jobs[self._active_id]
                raise JobConflictError(
                    f'Already downloading "{active.title}". '
                    "Only one download runs at a time."
                )
            job_id = uuid.uuid4().hex[:12]
            self._jobs[job_id] = Job(id=job_id, url=url, format_key=format_key,
                                     title=title, expected_total=expected_total)
            self._active_id = job_id
            cancel = threading.Event()
            self._cancels[job_id] = cancel

        thread = threading.Thread(target=self._run, args=(job_id, runner, cancel),
                                  name=f"download-{job_id}", daemon=True)
        self._threads[job_id] = thread
        thread.start()
        return job_id

    def snapshot(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return self._snapshot_locked(job) if job else None

    def active_snapshot(self) -> dict | None:
        with self._lock:
            if self._active_id is None:
                return None
            return self._snapshot_locked(self._jobs[self._active_id])

    def cancel(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.state in TERMINAL_STATES:
                return self._snapshot_locked(job)
            event = self._cancels.get(job_id)
            if job.state in _POSTPROCESS_STATES:
                job.state = JobState.CANCELLING
                job.phase = "Cancelling — finishing the merge first"
            else:
                job.state = JobState.CANCELLING
                job.phase = "Cancelling"
            snap = self._snapshot_locked(job)
        if event:
            event.set()
        return snap

    def wait(self, job_id: str, timeout: float = 10.0) -> None:
        """Test helper. Not used by the web layer."""
        thread = self._threads.get(job_id)
        if thread:
            thread.join(timeout)

    # ---------- internals ----------

    def _run(self, job_id: str, runner: Callable[[JobReporter], Path],
             cancel: threading.Event) -> None:
        reporter = JobReporter(self, job_id, cancel)
        self._set_phase(job_id, JobState.DOWNLOADING, "Starting download")
        try:
            path = runner(reporter)
        except DownloadCancelled:
            self._finish(job_id, JobState.CANCELLED, "Cancelled")
        except DownloaderError as exc:
            self._finish(job_id, JobState.FAILED, exc.user_message, error=exc.to_dict())
        except Exception as exc:  # never let a worker die silently
            self._finish(job_id, JobState.FAILED, "Unexpected failure", error={
                "code": "INTERNAL_ERROR",
                "message": f"{type(exc).__name__}: {exc}",
                "hint": "This is a bug. The server log has the traceback.",
            })
        else:
            if cancel.is_set():
                self._finish(job_id, JobState.CANCELLED, "Cancelled")
            else:
                self._finish(job_id, JobState.COMPLETED, "Done", output=path)

    def _apply_progress(self, job_id: str, status: dict) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state in TERMINAL_STATES:
                return
            kind = status.get("status")
            if kind == "downloading":
                if job.state == JobState.QUEUED:
                    job.state = JobState.DOWNLOADING
                if job.state == JobState.DOWNLOADING:
                    job.phase = _download_phase(status)
                job.downloaded_bytes = int(status.get("downloaded_bytes") or 0)
                total = status.get("total_bytes") or status.get("total_bytes_estimate")
                job.total_bytes = int(total) if total else job.total_bytes
                job.speed = status.get("speed")
                job.eta = status.get("eta")
                job.filename = _basename(status.get("filename")) or job.filename
            elif kind == "finished":
                job.finished_bytes += int(status.get("total_bytes")
                                          or status.get("downloaded_bytes") or 0)
                job.downloaded_bytes = 0
            elif kind == "postprocessing":
                name = (status.get("postprocessor") or "").lower()
                if job.state not in (JobState.CANCELLING,):
                    job.state = (JobState.CONVERTING if "extractaudio" in name
                                 else JobState.MERGING)
                    job.phase = ("Converting to MP3" if "extractaudio" in name
                                 else "Merging video and audio")
                job.speed = None
                job.eta = None

    def _set_phase(self, job_id: str, state: JobState, phase: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state in TERMINAL_STATES:
                return
            if job.state == JobState.CANCELLING:
                return  # a cancel in flight owns the label
            job.state = state
            job.phase = phase

    def _finish(self, job_id: str, state: JobState, phase: str, *,
                output: Path | None = None, error: dict | None = None) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.state = state
                job.phase = phase
                job.error = error
                job.finished_at = time.time()
                if output is not None:
                    job.output_path = str(output)
                    job.filename = Path(output).name
            if self._active_id == job_id:
                self._active_id = None
            self._cancels.pop(job_id, None)
            self._evict_locked()

    def _evict_locked(self) -> None:
        terminal = [jid for jid, j in self._jobs.items() if j.state in TERMINAL_STATES]
        while len(terminal) > self.history_max:
            self._jobs.pop(terminal.pop(0), None)

    def _snapshot_locked(self, job: Job) -> dict:
        return {
            "id": job.id,
            "state": job.state,
            "phase": job.phase,
            "percent": _percent(job),
            "downloaded_bytes": job.downloaded_bytes,
            "total_bytes": job.total_bytes,
            "speed": job.speed,
            "eta": job.eta,
            "title": job.title,
            "filename": job.filename,
            "output_path": job.output_path,
            "error": job.error,
            "started_at": job.started_at,
            "elapsed": (job.finished_at or time.time()) - job.started_at,
        }


def _percent(job: Job) -> float:
    if job.state == JobState.COMPLETED:
        return 100.0
    denominator = job.expected_total or job.total_bytes
    if not denominator:
        return 0.0
    done = job.finished_bytes + job.downloaded_bytes
    return round(min(99.9, max(0.0, done / denominator * 100)), 1)


def _download_phase(status: dict) -> str:
    info = status.get("info_dict") or {}
    vcodec = (info.get("vcodec") or "").lower()
    acodec = (info.get("acodec") or "").lower()
    if vcodec and vcodec != "none":
        return "Downloading video"
    if acodec and acodec != "none":
        return "Downloading audio"
    return "Downloading"


def _basename(path: str | None) -> str | None:
    return Path(path).name if path else None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_jobs.py -v`
Expected: PASS, 12 tests.

- [ ] **Step 5: Commit**

```bash
git add core/jobs.py tests/test_jobs.py
git commit -m "feat(core): single-slot job registry with cancellation"
```

---

### Task 10: Flask API

**Files:**
- Create: `app.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: everything from Tasks 2–9
- Produces:
  - `create_app(settings=None, provider_override=None) -> Flask`
  - Routes: `GET /`, `POST /api/probe`, `POST /api/download`, `GET /api/jobs/<id>`, `DELETE /api/jobs/<id>`, `GET /api/jobs/active`, `GET /api/health`
  - `app.extensions["ytdl"]` holding `{"settings", "sink", "registry", "cache", "ffmpeg"}` so tests can reach in

- [ ] **Step 1: Write the failing tests**

`tests/test_api.py`:

```python
import json
import threading
from pathlib import Path
import pytest

from app import create_app
from config import Settings
from core.errors import AuthRequiredError
from core.formats import curate
from core.providers.base import MediaInfo

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


class FakeProvider:
    name = "youtube"

    def __init__(self):
        self.raise_on_probe = None
        self.downloaded = []
        self.block = None

    def matches(self, url):
        return "youtube.com" in url or "youtu.be" in url

    def normalize(self, url):
        from core.providers.youtube import YouTubeProvider
        return YouTubeProvider().normalize(url)

    def probe(self, url, ctx=None, *, ffmpeg_available=True, timeout=45):
        if self.raise_on_probe:
            raise self.raise_on_probe
        raw = json.loads((FIXTURES / "formats_normal.json").read_text())
        return MediaInfo(
            id="dQw4w9WgXcQ", title="Never Gonna Give You Up",
            webpage_url=url, uploader="Rick Astley", duration=213,
            formats=tuple(curate(raw, ffmpeg_available=ffmpeg_available)),
            raw_formats=tuple(raw),
        )

    def download(self, url, fmt, ctx):
        if self.block:
            self.block.wait(timeout=5)
        self.downloaded.append(fmt.key)
        out = ctx.temp_dir / "download.mp4"
        out.write_text("video bytes")
        return out


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def client(tmp_path, provider):
    settings = Settings(download_dir=tmp_path / "dl", port=5000)
    app = create_app(settings=settings, provider_override=provider)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def post(client, path, payload, **kw):
    return client.post(path, data=json.dumps(payload),
                       content_type="application/json", **kw)


def test_index_renders(client):
    assert client.get("/").status_code == 200


def test_health_reports_versions(client):
    body = client.get("/api/health").get_json()
    assert set(body) >= {"ffmpeg", "yt_dlp_version", "download_dir",
                         "download_dir_writable"}


def test_probe_returns_curated_formats(client):
    body = post(client, "/api/probe", {"url": URL}).get_json()
    assert body["media"]["title"] == "Never Gonna Give You Up"
    assert body["media"]["duration_text"] == "3:33"
    assert len(body["formats"]) > 0
    assert len(body["raw_formats"]) == 8


def test_probe_never_leaks_the_selector(client):
    body = post(client, "/api/probe", {"url": URL}).get_json()
    assert all("selector" not in f for f in body["formats"])
    assert "selector" not in json.dumps(body)


def test_probe_rejects_a_bad_url(client):
    res = post(client, "/api/probe", {"url": "https://vimeo.com/1"})
    assert res.status_code == 400
    assert res.get_json()["error"]["code"] == "UNSUPPORTED_URL"


def test_probe_surfaces_a_typed_provider_error(client, provider):
    provider.raise_on_probe = AuthRequiredError("Age-restricted.")
    res = post(client, "/api/probe", {"url": URL})
    assert res.status_code == 403
    body = res.get_json()["error"]
    assert body["code"] == "AUTH_REQUIRED"
    assert "cookies" in body["hint"].lower()


def test_probe_requires_json(client):
    assert client.post("/api/probe", data="url=x",
                       content_type="application/x-www-form-urlencoded").status_code == 415


def test_probe_rejects_a_foreign_origin(client):
    res = post(client, "/api/probe", {"url": URL},
               headers={"Origin": "https://evil.example"})
    assert res.status_code == 403


def test_probe_accepts_its_own_origin(client):
    res = post(client, "/api/probe", {"url": URL},
               headers={"Origin": "http://127.0.0.1:5000"})
    assert res.status_code == 200


def test_download_runs_to_completion_and_files_land(client, tmp_path):
    post(client, "/api/probe", {"url": URL})
    res = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert res.status_code == 202
    job_id = res.get_json()["job_id"]
    _wait_terminal(client, job_id)
    snap = client.get(f"/api/jobs/{job_id}").get_json()
    assert snap["state"] == "completed"
    produced = list((tmp_path / "dl").glob("*.mp4"))
    assert len(produced) == 1
    assert produced[0].name == "Never Gonna Give You Up.mp4"
    assert not list((tmp_path / "dl" / ".incomplete").iterdir())


def test_download_with_an_unknown_format_key_is_rejected(client):
    post(client, "/api/probe", {"url": URL})
    res = post(client, "/api/download", {"url": URL, "format_key": "v-9999-30"})
    assert res.status_code == 400


def test_download_reprobes_on_a_cold_cache(client):
    # No probe first: the server must re-probe rather than 400.
    res = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert res.status_code == 202
    _wait_terminal(client, res.get_json()["job_id"])


def test_second_download_conflicts(client, provider):
    provider.block = threading.Event()
    first = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert first.status_code == 202
    second = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert second.status_code == 409
    assert second.get_json()["error"]["code"] == "JOB_CONFLICT"
    provider.block.set()
    _wait_terminal(client, first.get_json()["job_id"])


def test_active_job_endpoint_supports_reattaching(client, provider):
    provider.block = threading.Event()
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    active = client.get("/api/jobs/active")
    assert active.status_code == 200
    assert active.get_json()["id"] == job_id
    provider.block.set()
    _wait_terminal(client, job_id)
    assert client.get("/api/jobs/active").status_code == 204


def test_unknown_job_is_404(client):
    assert client.get("/api/jobs/nope").status_code == 404


def test_cancel_returns_a_state(client, provider):
    provider.block = threading.Event()
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    res = client.delete(f"/api/jobs/{job_id}")
    assert res.status_code in (200, 202)
    assert res.get_json()["state"] in ("cancelling", "cancelled")
    provider.block.set()
    _wait_terminal(client, job_id)


def _wait_terminal(client, job_id, tries=200):
    import time
    for _ in range(tries):
        snap = client.get(f"/api/jobs/{job_id}").get_json()
        if snap and snap["state"] in ("completed", "failed", "cancelled"):
            return snap
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} never reached a terminal state")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/test_api.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app'`

- [ ] **Step 3: Write `app.py`**

```python
"""HTTP shell. Validates, delegates to core, serialises. No business logic."""
from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from flask import Flask, jsonify, render_template, request

from config import Settings, detect_ffmpeg, load_settings
from core.errors import DownloaderError, UnsupportedUrlError
from core.jobs import JobRegistry, JobReporter
from core.probe_cache import ProbeCache
from core.providers import resolve
from core.providers.base import DownloadContext
from core.sinks import LocalDiskSink

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, provider_override=None) -> Flask:
    settings = settings or load_settings()
    ffmpeg_ok, ffmpeg_location, ffmpeg_version = detect_ffmpeg(settings.ffmpeg_location)

    sink = LocalDiskSink(settings.download_dir, settings.max_path_len)
    sink.ensure_writable()

    app = Flask(__name__)
    app.extensions["ytdl"] = {
        "settings": settings,
        "sink": sink,
        "registry": JobRegistry(history_max=settings.job_history_max),
        "cache": ProbeCache(),
        "ffmpeg": (ffmpeg_ok, ffmpeg_location, ffmpeg_version),
        "provider_override": provider_override,
    }

    allowed_hosts = {f"127.0.0.1:{settings.port}", f"localhost:{settings.port}"}

    # ---------- guards ----------

    @app.before_request
    def _guard():
        if not request.path.startswith("/api/"):
            return None
        if request.host not in allowed_hosts:
            return _error_response(
                UnsupportedUrlError("Requests must come from localhost."), 403)
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).netloc not in allowed_hosts:
            return _error_response(
                UnsupportedUrlError("Cross-origin requests are not allowed."), 403)
        if request.method == "POST" and not request.is_json:
            return jsonify(error={
                "code": "BAD_CONTENT_TYPE",
                "message": "Send application/json.",
                "hint": None,
            }), 415
        return None

    @app.errorhandler(DownloaderError)
    def _handle_downloader_error(exc: DownloaderError):
        return _error_response(exc, exc.http_status)

    # ---------- routes ----------

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        ok, _location, version = app.extensions["ytdl"]["ffmpeg"]
        return jsonify({
            "ffmpeg": ok,
            "ffmpeg_version": version,
            "yt_dlp_version": yt_dlp.version.__version__,
            "download_dir": str(settings.download_dir),
            "download_dir_writable": settings.download_dir.is_dir(),
        })

    @app.post("/api/probe")
    def probe():
        url = (request.get_json(silent=True) or {}).get("url", "")
        info = _probe(app, url)
        return jsonify(info.to_public_dict())

    @app.post("/api/download")
    def download():
        payload = request.get_json(silent=True) or {}
        url = payload.get("url", "")
        format_key = payload.get("format_key", "")

        state = app.extensions["ytdl"]
        canonical = _provider_for(app, url).normalize(url)
        info = state["cache"].get(canonical) or _probe(app, url)
        fmt = info.format_by_key(format_key)
        if fmt is None:
            raise UnsupportedUrlError(
                "That format is no longer available. Refresh the format list.")

        provider = _provider_for(app, url)
        sink = state["sink"]
        sink.ensure_writable()
        ffmpeg_ok, ffmpeg_location, _version = state["ffmpeg"]

        def runner(reporter: JobReporter) -> Path:
            job_id = reporter._job_id  # the registry owns the id; the sink needs it
            temp_dir = sink.temp_dir_for(job_id)
            ctx = DownloadContext(
                temp_dir=temp_dir,
                cancel=reporter.cancel,
                on_progress=reporter.on_progress,
                ffmpeg_location=ffmpeg_location,
                cookies_from_browser=settings.cookies_from_browser,
                cookies_file=settings.cookies_file,
                proxy=settings.proxy,
                socket_timeout=settings.socket_timeout,
                fragment_retries=settings.fragment_retries,
            )
            try:
                produced = provider.download(canonical, fmt, ctx)
                from core.jobs import JobState
                reporter.set_phase(JobState.FINALIZING, "Saving to your downloads folder")
                return sink.commit(produced, info.title)
            finally:
                sink.discard(job_id)

        job_id = state["registry"].start(
            url=canonical, format_key=format_key, title=info.title,
            expected_total=fmt.filesize, runner=runner,
        )
        return jsonify({"job_id": job_id}), 202

    @app.get("/api/jobs/active")
    def active_job():
        snap = app.extensions["ytdl"]["registry"].active_snapshot()
        return (jsonify(snap), 200) if snap else ("", 204)

    @app.get("/api/jobs/<job_id>")
    def job(job_id: str):
        snap = app.extensions["ytdl"]["registry"].snapshot(job_id)
        if snap is None:
            return jsonify(error={"code": "NOT_FOUND",
                                  "message": "No such job.", "hint": None}), 404
        return jsonify(snap)

    @app.delete("/api/jobs/<job_id>")
    def cancel_job(job_id: str):
        snap = app.extensions["ytdl"]["registry"].cancel(job_id)
        if snap is None:
            return jsonify(error={"code": "NOT_FOUND",
                                  "message": "No such job.", "hint": None}), 404
        return jsonify(snap), (202 if snap["state"] == "cancelling" else 200)

    return app


# ---------- helpers ----------

def _provider_for(app: Flask, url: str):
    override = app.extensions["ytdl"]["provider_override"]
    if override is not None:
        if not override.matches(url):
            return resolve(url)  # let the registry produce the right message
        return override
    return resolve(url)


def _probe(app: Flask, url: str):
    state = app.extensions["ytdl"]
    settings: Settings = state["settings"]
    provider = _provider_for(app, url)
    canonical = provider.normalize(url)
    ffmpeg_ok, _location, _version = state["ffmpeg"]
    info = provider.probe(canonical, ffmpeg_available=ffmpeg_ok,
                          timeout=settings.probe_timeout)
    state["cache"].put(canonical, info)
    return info


def _error_response(exc: DownloaderError, status: int):
    return jsonify(error=exc.to_dict()), status
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/test_api.py -v`
Expected: PASS, 17 tests.

- [ ] **Step 5: Run the whole suite**

Run: `.venv/Scripts/python.exe -m pytest -v`
Expected: PASS, ~120 tests, 0 failures.

- [ ] **Step 6: Commit**

```bash
git add app.py tests/test_api.py
git commit -m "feat(api): probe, download, job and health endpoints with origin guard"
```

---

### Task 11: The page

**Files:**
- Create: `templates/index.html`, `static/style.css`, `static/app.js`

**Interfaces:**
- Consumes: the HTTP API from Task 10
- Produces: a working single-page UI. No tests — this task is verified by Task 12's manual run.

- [ ] **Step 1: Write `templates/index.html`**

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>YouTube Downloader</title>
<link rel="stylesheet" href="/static/style.css">
</head>
<body>
<main class="shell">
  <header>
    <h1>YouTube Downloader</h1>
    <p class="sub">Paste a link. Pick a real format. Get the file.</p>
  </header>

  <div id="banner" class="banner" hidden></div>

  <form id="probe-form" class="url-row" autocomplete="off">
    <input id="url" type="text" placeholder="https://www.youtube.com/watch?v=..." required>
    <button id="probe-btn" type="submit">Get formats</button>
  </form>

  <div id="error" class="error" hidden></div>

  <section id="media" class="media" hidden>
    <img id="thumb" alt="">
    <div class="meta">
      <h2 id="title"></h2>
      <p id="byline"></p>
    </div>
  </section>

  <section id="warnings" class="warnings" hidden></section>

  <section id="formats" hidden>
    <div class="formats-head">
      <h3>Available formats</h3>
      <label class="toggle"><input type="checkbox" id="show-all"> Show all formats</label>
    </div>
    <ul id="format-list" class="format-list"></ul>
    <div id="raw-wrap" hidden>
      <table id="raw-table" class="raw"><thead><tr>
        <th>ID</th><th>Ext</th><th>Resolution</th><th>FPS</th>
        <th>Video</th><th>Audio</th><th>Bitrate</th><th>Size</th><th>Protocol</th>
      </tr></thead><tbody></tbody></table>
    </div>
  </section>

  <section id="job" class="job" hidden>
    <div class="job-head">
      <span id="job-phase">Starting</span>
      <button id="cancel-btn" type="button">Cancel</button>
    </div>
    <div class="bar"><div id="bar-fill"></div></div>
    <p id="job-stats"></p>
    <p id="job-result" class="result" hidden></p>
  </section>

  <footer id="footer"></footer>
</main>
<script src="/static/app.js"></script>
</body>
</html>
```

- [ ] **Step 2: Write `static/style.css`**

```css
:root {
  --bg: #0f1115; --panel: #171a21; --line: #262b36;
  --text: #e7e9ee; --muted: #939aa8; --accent: #ff4d4f;
  --ok: #2ecc71; --warn: #f5a623;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font: 15px/1.5 "Segoe UI", system-ui, sans-serif;
}
.shell { max-width: 860px; margin: 0 auto; padding: 40px 20px 80px; }
header h1 { margin: 0; font-size: 26px; letter-spacing: -0.02em; }
.sub { margin: 4px 0 28px; color: var(--muted); }

.url-row { display: flex; gap: 10px; }
.url-row input {
  flex: 1; padding: 13px 15px; border-radius: 9px;
  border: 1px solid var(--line); background: var(--panel); color: var(--text);
  font-size: 15px;
}
.url-row input:focus { outline: 2px solid var(--accent); outline-offset: -1px; }
button {
  padding: 13px 20px; border: 0; border-radius: 9px; cursor: pointer;
  background: var(--accent); color: #fff; font-size: 15px; font-weight: 600;
}
button:disabled { opacity: .5; cursor: default; }

.banner, .error, .warnings {
  margin: 18px 0; padding: 12px 15px; border-radius: 9px; font-size: 14px;
}
.banner { background: #2a2313; border: 1px solid #5a4a1a; color: #f0d9a0; }
.error { background: #2a1416; border: 1px solid #5a1e22; color: #ffb4b6; }
.error strong { display: block; margin-bottom: 3px; }
.error span { color: #d99; }
.warnings { background: #14202a; border: 1px solid #1e3a4a; color: #a8cfe0; }
.warnings p { margin: 4px 0; }

.media { display: flex; gap: 16px; margin: 26px 0 10px; align-items: center; }
.media img { width: 168px; border-radius: 8px; background: var(--panel); }
.media h2 { margin: 0 0 4px; font-size: 18px; }
.media p { margin: 0; color: var(--muted); font-size: 14px; }

.formats-head { display: flex; justify-content: space-between; align-items: baseline; }
.formats-head h3 { font-size: 15px; text-transform: uppercase;
  letter-spacing: .08em; color: var(--muted); }
.toggle { color: var(--muted); font-size: 13px; cursor: pointer; }

.format-list { list-style: none; margin: 0; padding: 0; }
.format-list li {
  display: flex; align-items: center; gap: 14px;
  padding: 13px 15px; margin-bottom: 8px;
  background: var(--panel); border: 1px solid var(--line); border-radius: 9px;
}
.format-list .label { font-weight: 600; }
.format-list .note { color: var(--muted); font-size: 13px; }
.format-list .size { margin-left: auto; color: var(--muted);
  font-variant-numeric: tabular-nums; }
.format-list button { padding: 9px 16px; font-size: 14px; }

.raw { width: 100%; border-collapse: collapse; margin-top: 14px; font-size: 12.5px; }
.raw th, .raw td { text-align: left; padding: 6px 8px;
  border-bottom: 1px solid var(--line); white-space: nowrap; }
.raw th { color: var(--muted); font-weight: 600; }
#raw-wrap { overflow-x: auto; }

.job { margin-top: 30px; padding: 18px; background: var(--panel);
  border: 1px solid var(--line); border-radius: 11px; }
.job-head { display: flex; justify-content: space-between; align-items: center; }
.job-head span { font-weight: 600; }
.job-head button { background: #2a2f3a; padding: 8px 14px; font-size: 13px; }
.bar { height: 9px; background: #0c0e12; border-radius: 99px;
  overflow: hidden; margin: 14px 0 10px; }
#bar-fill { height: 100%; width: 0; background: var(--accent);
  transition: width .3s ease; }
#job-stats { margin: 0; color: var(--muted); font-size: 13px;
  font-variant-numeric: tabular-nums; }
.result { margin: 10px 0 0; color: var(--ok); font-size: 14px; word-break: break-all; }

footer { margin-top: 44px; color: #5d6472; font-size: 12px; }
```

- [ ] **Step 3: Write `static/app.js`**

```js
"use strict";

const $ = (id) => document.getElementById(id);
const POLL_MS = 750;

let current = null;   // { url, formats: [] }
let pollTimer = null;
let activeJobId = null;

// ---------- helpers ----------

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (res.status === 204) return null;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const err = (body && body.error) || { message: `Request failed (${res.status})` };
    throw err;
  }
  return body;
}

const postJSON = (path, payload) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload) });

function showError(err) {
  const box = $("error");
  box.innerHTML = "";
  const strong = document.createElement("strong");
  strong.textContent = err.message || "Something went wrong.";
  box.appendChild(strong);
  if (err.hint) {
    const span = document.createElement("span");
    span.textContent = err.hint;
    box.appendChild(span);
  }
  box.hidden = false;
}

const clearError = () => { $("error").hidden = true; };

function humanSize(bytes) {
  if (!bytes) return "size unknown";
  const mb = bytes / 1e6;
  return mb >= 1000 ? `${(mb / 1000).toFixed(2)} GB` : `${mb.toFixed(0)} MB`;
}

function humanSpeed(bytesPerSec) {
  if (!bytesPerSec) return "—";
  const mb = bytesPerSec / 1e6;
  return mb >= 1 ? `${mb.toFixed(1)} MB/s` : `${(bytesPerSec / 1e3).toFixed(0)} KB/s`;
}

function humanEta(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const m = Math.floor(seconds / 60), s = Math.floor(seconds % 60);
  return m ? `${m}m ${s}s` : `${s}s`;
}

// ---------- probe ----------

$("probe-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  const url = $("url").value.trim();
  if (!url) return;
  $("probe-btn").disabled = true;
  $("probe-btn").textContent = "Reading…";
  try {
    const data = await postJSON("/api/probe", { url });
    current = { url, formats: data.formats };
    renderMedia(data.media);
    renderWarnings(data.warnings);
    renderFormats(data.formats);
    renderRaw(data.raw_formats);
  } catch (err) {
    showError(err);
    $("media").hidden = $("formats").hidden = $("warnings").hidden = true;
  } finally {
    $("probe-btn").disabled = false;
    $("probe-btn").textContent = "Get formats";
  }
});

function renderMedia(media) {
  $("thumb").src = media.thumbnail || "";
  $("title").textContent = media.title;
  $("byline").textContent =
    [media.uploader, media.duration_text].filter(Boolean).join(" · ");
  $("media").hidden = false;
}

function renderWarnings(warnings) {
  const box = $("warnings");
  box.innerHTML = "";
  if (!warnings || !warnings.length) { box.hidden = true; return; }
  for (const text of warnings) {
    const p = document.createElement("p");
    p.textContent = text;
    box.appendChild(p);
  }
  box.hidden = false;
}

function renderFormats(formats) {
  const list = $("format-list");
  list.innerHTML = "";
  for (const fmt of formats) {
    const li = document.createElement("li");

    const main = document.createElement("div");
    const label = document.createElement("div");
    label.className = "label";
    label.textContent = fmt.label;
    main.appendChild(label);
    if (fmt.note) {
      const note = document.createElement("div");
      note.className = "note";
      note.textContent = fmt.note;
      main.appendChild(note);
    }
    li.appendChild(main);

    const size = document.createElement("span");
    size.className = "size";
    size.textContent = (fmt.filesize_is_estimate ? "~" : "") + humanSize(fmt.filesize);
    li.appendChild(size);

    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Download";
    button.addEventListener("click", () => startDownload(fmt.key, button));
    li.appendChild(button);

    list.appendChild(li);
  }
  $("formats").hidden = false;
}

function renderRaw(rows) {
  const body = $("raw-table").querySelector("tbody");
  body.innerHTML = "";
  for (const row of rows) {
    const tr = document.createElement("tr");
    for (const value of [row.format_id, row.ext, row.resolution, row.fps,
                         row.vcodec, row.acodec, row.tbr, row.note, row.protocol]) {
      const td = document.createElement("td");
      td.textContent = value === null || value === undefined ? "—" : String(value);
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
}

$("show-all").addEventListener("change", (event) => {
  $("raw-wrap").hidden = !event.target.checked;
});

// ---------- download ----------

async function startDownload(formatKey, button) {
  clearError();
  setAllDownloadButtons(true);
  button.textContent = "Starting…";
  try {
    const { job_id } = await postJSON("/api/download",
      { url: current.url, format_key: formatKey });
    attachToJob(job_id);
  } catch (err) {
    showError(err);
    setAllDownloadButtons(false);
  } finally {
    button.textContent = "Download";
  }
}

function setAllDownloadButtons(disabled) {
  for (const b of $("format-list").querySelectorAll("button")) b.disabled = disabled;
}

function attachToJob(jobId) {
  activeJobId = jobId;
  $("job").hidden = false;
  $("job-result").hidden = true;
  $("cancel-btn").disabled = false;
  poll();
}

async function poll() {
  clearTimeout(pollTimer);
  if (!activeJobId) return;
  try {
    const snap = await api(`/api/jobs/${activeJobId}`);
    renderJob(snap);
    if (["completed", "failed", "cancelled"].includes(snap.state)) {
      activeJobId = null;
      setAllDownloadButtons(false);
      return;
    }
  } catch (err) {
    showError(err);
    activeJobId = null;
    setAllDownloadButtons(false);
    return;
  }
  pollTimer = setTimeout(poll, POLL_MS);
}

function renderJob(snap) {
  $("job-phase").textContent = snap.phase;
  $("bar-fill").style.width = `${snap.percent}%`;
  $("job-stats").textContent = snap.state === "downloading"
    ? `${snap.percent}% · ${humanSize(snap.downloaded_bytes)} · ` +
      `${humanSpeed(snap.speed)} · ${humanEta(snap.eta)} left`
    : `${snap.percent}%`;

  const result = $("job-result");
  if (snap.state === "completed") {
    result.textContent = `Saved: ${snap.filename}`;
    result.style.color = "var(--ok)";
    result.hidden = false;
    $("cancel-btn").disabled = true;
  } else if (snap.state === "failed") {
    result.hidden = true;
    showError(snap.error || { message: "Download failed." });
    $("cancel-btn").disabled = true;
  } else if (snap.state === "cancelled") {
    result.textContent = "Cancelled. Nothing was saved.";
    result.style.color = "var(--muted)";
    result.hidden = false;
    $("cancel-btn").disabled = true;
  }
}

$("cancel-btn").addEventListener("click", async () => {
  if (!activeJobId) return;
  $("cancel-btn").disabled = true;
  try {
    renderJob(await api(`/api/jobs/${activeJobId}`, { method: "DELETE" }));
  } catch (err) {
    showError(err);
  }
});

// ---------- startup ----------

(async function init() {
  try {
    const health = await api("/api/health");
    $("footer").textContent =
      `yt-dlp ${health.yt_dlp_version} · ffmpeg ${health.ffmpeg_version || "missing"}` +
      ` · saving to ${health.download_dir}`;
    if (!health.ffmpeg) {
      const banner = $("banner");
      banner.textContent =
        "ffmpeg wasn't found, so 1080p and above can't be merged and MP3 " +
        "conversion is off. Install ffmpeg and put it on PATH, then restart.";
      banner.hidden = false;
    }
  } catch { /* the footer is a nicety, not a requirement */ }

  // Re-attach to a download still running from a previous page load.
  try {
    const active = await api("/api/jobs/active");
    if (active) {
      $("url").value = active.title ? "" : $("url").value;
      attachToJob(active.id);
      setAllDownloadButtons(true);
    }
  } catch { /* nothing running */ }
})();
```

- [ ] **Step 4: Confirm the app still boots and tests pass**

Run: `.venv/Scripts/python.exe -m pytest -v`
Expected: PASS. `test_index_renders` now renders the real template.

- [ ] **Step 5: Commit**

```bash
git add templates/index.html static/style.css static/app.js
git commit -m "feat(ui): single-page interface with live progress and raw format table"
```

---

### Task 12: Entrypoint and end-to-end verification

**Files:**
- Create: `run.py`, `README.md`

**Interfaces:**
- Consumes: `app.create_app`, `config.load_settings`, `core.sinks.LocalDiskSink`
- Produces: `python run.py` starts the server on `127.0.0.1:5000` with no reloader

- [ ] **Step 1: Write `run.py`**

```python
"""Start the downloader.

The reloader is off on purpose: restarting the process mid-download would
orphan the worker thread and leave a half-written file in the temp folder.
"""
from __future__ import annotations

import logging
import socket
import sys

from app import create_app
from config import load_settings
from core.errors import DownloaderError
from core.sinks import LocalDiskSink


def _force_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex((host, port)) != 0


def main() -> int:
    _force_utf8_console()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = load_settings()

    if not _port_is_free(settings.host, settings.port):
        print(f"Port {settings.port} is already in use. "
              f"Set PORT in .env to something else, or stop the other process.")
        return 1

    try:
        swept = LocalDiskSink(settings.download_dir).sweep(settings.temp_sweep_hours)
        if swept:
            logging.info("Cleaned up %d abandoned temp folder(s).", swept)
        app = create_app(settings)
    except DownloaderError as exc:
        print(f"{exc.user_message}\n{exc.hint or ''}")
        return 1

    print(f"\n  YouTube Downloader running at http://{settings.host}:{settings.port}")
    print(f"  Saving files to {settings.download_dir}\n")
    app.run(host=settings.host, port=settings.port,
            debug=False, use_reloader=False, threaded=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Write `README.md`**

```markdown
# YouTube Downloader

Paste a YouTube link, see the real format list, download one at a time.

## Setup

    python -m venv .venv
    .venv/Scripts/python.exe -m pip install -r requirements.txt

ffmpeg must be on PATH for 1080p and above (those streams are video-only and
need merging) and for MP3 conversion. Check with `ffmpeg -version`.

## Run

    .venv/Scripts/python.exe run.py

Then open http://127.0.0.1:5000

## Configuration

Copy `.env.example` to `.env`. Everything is optional.

| Variable | Purpose |
|---|---|
| `DOWNLOAD_DIR` | Where finished files go. Default `~/Downloads/yt_downloader` |
| `PORT` | Default 5000 |
| `COOKIES_FROM_BROWSER` | `chrome`, `edge`, `firefox`, `brave` — fixes age-restricted videos and bot checks |
| `COOKIES_FILE` | A Netscape `cookies.txt`, if you prefer that to browser cookies |
| `PROXY` | For region-blocked videos or rate limiting |
| `FFMPEG_LOCATION` | Only if ffmpeg isn't on PATH |

## When YouTube breaks it

YouTube changes things and yt-dlp catches up. If extraction starts failing:

    .venv/Scripts/python.exe -m pip install -U yt-dlp

The installed version is shown at the bottom of the page.

## Tests

    .venv/Scripts/python.exe -m pytest              # offline, fast
    .venv/Scripts/python.exe -m pytest -m network   # one real download

## Scope

Phase 1 is YouTube single videos only. Playlists, channels, live streams and
subtitles are deliberately out — see `docs/superpowers/specs/`.
```

- [ ] **Step 3: Run the full suite one final time**

Run: `.venv/Scripts/python.exe -m pytest -v`
Expected: PASS, 0 failures.

- [ ] **Step 4: Start the server and verify it boots**

Run: `.venv/Scripts/python.exe run.py`
Expected: prints the URL, no traceback. Confirm `http://127.0.0.1:5000` returns the page.

- [ ] **Step 5: End-to-end manual checklist**

Work through these against the running server. Each one exercises a specific edge case from the spec:

- [ ] Paste a normal watch URL → format list appears with sizes
- [ ] Paste a URL containing `&list=` → downloads the single video, no playlist
- [ ] Paste a `youtu.be` short link → same result
- [ ] Paste a `/shorts/` link → same result
- [ ] Paste a playlist URL → "Playlists and channels aren't supported yet"
- [ ] Paste an Instagram URL → "Instagram isn't supported yet"
- [ ] Paste gibberish → clear rejection, no traceback
- [ ] Download a 1080p format → progress bar moves, phase changes to "Merging", file lands with audio
- [ ] Download the MP3 option → phase shows "Converting to MP3", `.mp3` lands
- [ ] Click Download twice quickly → second attempt is refused, not queued
- [ ] Cancel mid-download → stops within a second, nothing left in the download folder
- [ ] Refresh the page mid-download → progress re-attaches
- [ ] Check the download folder → no `.part` files, no `.incomplete` leftovers
- [ ] Download the same video twice → second file is `Title (1).mp4`
- [ ] Toggle "Show all formats" → the raw table appears

- [ ] **Step 6: Commit**

```bash
git add run.py README.md
git commit -m "feat: entrypoint with startup checks, temp sweep and README"
```

---

## Self-Review

**Spec coverage.** Every numbered spec section maps to a task: §4 layout → Task 1; §5 data model → Task 4; §6 curation → Task 5; §7 API → Task 10; §8 job lifecycle → Task 9; §9 filenames → Task 3; §10 config → Task 6; §11 security → Task 10 (origin guard, `127.0.0.1` pinned in `load_settings`) and Task 4 (`selector` excluded from `to_public_dict`); §12 errors → Task 2; §13 edge cases → distributed, with the UI-level ones on Task 12's manual checklist; §14 testing → every task; §15 phase 2 → the provider registry in Task 7.

**Deviations from the spec, deliberate:**

1. `ExtractionFailedError` added — the spec's prose requires an unmatched-message fallthrough but its status table omits the class.
2. `merge_container` holds a yt-dlp preference list (`"mp4/mkv"`) rather than a single container. The spec's table gave one container per codec pair; a preference list is how yt-dlp actually expresses "mp4 if it fits, otherwise mkv", and it removes the case where a VP9+AAC fallback would be forced into an MP4.
3. `HOST` is not read from the environment. The spec lists it as configurable but also mandates `127.0.0.1`; pinning it in code makes the security property real rather than advisory.

**Placeholder scan.** No TBDs, no "add error handling", no "similar to Task N". Every code step carries runnable code.

**Type consistency.** `FormatOption` field names are identical in Tasks 4, 5, 8 and 10. `JobState` values match the spec's state list and the strings the frontend checks (`completed`/`failed`/`cancelled`). `runner(reporter) -> Path` has the same signature in Tasks 9 and 10. `sink.commit(temp_file, title)` and `sink.temp_dir_for(job_id)` match between Tasks 6 and 10. `provider.probe(url, ctx=None, *, ffmpeg_available, timeout)` matches between Tasks 8, 10 and the fake in `test_api.py`.

One known rough edge, flagged rather than hidden: `app.py`'s runner reaches `reporter._job_id` to name the temp directory. If that reads badly during implementation, promote it to a public `reporter.job_id` property on `JobReporter` — a one-line change in Task 9.
