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
_BIDI_RE = re.compile("[‪-‮⁦-⁩‎‏]")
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
