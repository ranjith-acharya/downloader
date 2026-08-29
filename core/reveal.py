"""Show a finished download in the system file browser.

Kept behind its own function so the web layer never touches subprocess and
tests can swap it out without opening a window on someone's desktop.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from core.errors import StorageError


def reveal(path: Path) -> None:
    """Open the containing folder with `path` selected, where that's possible."""
    target = Path(path)
    try:
        if os.name == "nt":
            # /select, wants the path glued to the switch as a single argument;
            # passing them separately opens the user's Documents folder instead.
            # explorer.exe also exits 1 on success, so its code tells us nothing.
            subprocess.Popen(["explorer", f"/select,{target}"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent)])
    except OSError as exc:
        raise StorageError(
            f"Couldn't open the folder ({exc.strerror or exc})."
        ) from exc
