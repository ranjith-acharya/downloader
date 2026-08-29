"""The one place tkinter is touched.

Isolated behind a single function so the rest of the app stays testable: the
API passes this in, and tests pass a stub instead.

The dialog opens on the machine running the server. For this local tool that
is the same machine as the browser, which is what makes it work at all — a
hosted deployment would have to replace this with something browser-side.
"""
from __future__ import annotations

import threading
from pathlib import Path

from core.errors import StorageError

_dialog_lock = threading.Lock()


def choose_folder(initial: Path | None = None) -> Path | None:
    """Open a native folder picker. Returns None when the user cancels."""
    if not _dialog_lock.acquire(blocking=False):
        raise StorageError(
            "A folder picker is already open. Finish with that one first."
        )
    try:
        return _run_dialog(initial)
    finally:
        _dialog_lock.release()


def _run_dialog(initial: Path | None) -> Path | None:
    result: dict = {}

    def target() -> None:
        root = None
        try:
            import tkinter
            from tkinter import filedialog

            # Tk must be created and used on one thread; this one.
            root = tkinter.Tk()
            root.withdraw()
            # Without this the dialog opens behind the browser window.
            root.attributes("-topmost", True)
            options = {"parent": root, "title": "Choose where to save downloads"}
            if initial and Path(initial).is_dir():
                options["initialdir"] = str(initial)
            result["path"] = filedialog.askdirectory(**options)
        except Exception as exc:  # tkinter missing, no display, Tcl error
            result["error"] = exc
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass

    thread = threading.Thread(target=target, daemon=True, name="folder-dialog")
    thread.start()
    thread.join()

    if "error" in result:
        raise StorageError(
            "Couldn't open the folder picker on this machine. "
            "Set DOWNLOAD_DIR in .env instead."
        ) from result["error"]

    chosen = result.get("path")
    return Path(chosen) if chosen else None
