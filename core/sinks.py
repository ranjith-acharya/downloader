"""Where finished files go. Swapping this class is how hosted mode arrives."""
from __future__ import annotations

import ctypes
import os
import shutil
import time
from pathlib import Path
from typing import Protocol

from core.errors import StorageError
from core.naming import fit_stem, move_with_retry, sanitize_stem, unique_path

TEMP_DIRNAME = ".incomplete"
_FILE_ATTRIBUTE_HIDDEN = 0x02


def _hide(path: Path) -> None:
    """Keep the staging folder out of the way on Windows.

    Explorer ignores the leading dot that hides this everywhere else, so
    without the attribute the user sees a stray folder sitting next to
    their downloads and quite reasonably wonders what it is.
    """
    if os.name != "nt":
        return
    try:
        ctypes.windll.kernel32.SetFileAttributesW(str(path), _FILE_ATTRIBUTE_HIDDEN)
    except (OSError, AttributeError):
        pass  # cosmetic only — never worth failing a download over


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
            # The staging folder is created on first use, not here: probing
            # a folder shouldn't leave anything behind in it.
            self.download_dir.mkdir(parents=True, exist_ok=True)
            probe = self.download_dir / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise StorageError(
                f"The download folder isn't usable: {self.download_dir} "
                f"({exc.strerror or exc})"
            ) from exc

    def temp_dir_for(self, job_id: str) -> Path:
        self.temp_root.mkdir(parents=True, exist_ok=True)
        _hide(self.temp_root)
        path = self.temp_root / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def commit(self, temp_file: Path, title: str) -> Path:
        ext = temp_file.suffix or ".bin"
        stem = fit_stem(self.download_dir, sanitize_stem(title), ext, self.max_path_len)
        destination = unique_path(self.download_dir, stem, ext)
        return move_with_retry(temp_file, destination)

    def discard(self, job_id: str) -> None:
        """Remove a job's staging folder.

        Windows keeps a handle on the part-file for a moment after a failed
        transfer, and rmtree(ignore_errors=True) would swallow that and leave
        the folder behind for a day until the sweep noticed it.
        """
        target = self.temp_root / job_id
        for delay in (0, 0.2, 0.5, 1.0):
            time.sleep(delay)
            shutil.rmtree(target, ignore_errors=True)
            if not target.exists():
                break
        self.prune_temp_root()

    def prune_temp_root(self) -> None:
        """Remove the staging folder once nothing is staged in it."""
        try:
            self.temp_root.rmdir()      # only succeeds while it is empty
        except OSError:
            pass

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
        self.prune_temp_root()
        return removed
