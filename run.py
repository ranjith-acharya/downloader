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
