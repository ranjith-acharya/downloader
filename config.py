"""Settings, read from the environment with sane defaults."""
from __future__ import annotations

import json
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


# One key, written next to the app: the folder last chosen in the UI. Not a
# database — just enough that you don't re-pick your downloads folder every
# time the app starts.
STATE_FILE = Path(__file__).parent / "settings.json"


def _read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(**changes) -> None:
    state = _read_state() | changes
    try:
        STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass  # a preference that doesn't stick is worth less than a crash


def load_saved_download_dir() -> Path | None:
    saved = _read_state().get("download_dir")
    return Path(saved) if saved else None


def load_saved_cookie_browser() -> str | None:
    return _read_state().get("cookies_from_browser") or None


def save_download_dir(path: Path) -> None:
    _write_state(download_dir=str(path))


def save_cookie_browser(browser: str | None) -> None:
    _write_state(cookies_from_browser=browser)


def load_settings() -> Settings:
    default_dir = Path.home() / "Downloads" / "yt_downloader"
    # An explicit UI choice wins over the .env default: last action taken wins.
    chosen_dir = load_saved_download_dir() or os.environ.get("DOWNLOAD_DIR") or default_dir
    return Settings(
        download_dir=Path(chosen_dir).expanduser(),
        host="127.0.0.1",  # never configurable: see the spec's security section
        port=_int("PORT", 5000),
        ffmpeg_location=_str("FFMPEG_LOCATION"),
        cookies_from_browser=load_saved_cookie_browser() or _str("COOKIES_FROM_BROWSER"),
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
