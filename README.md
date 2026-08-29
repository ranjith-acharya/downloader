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
| `COOKIES_FILE` | A Netscape `cookies.txt`, if you prefer that to the in-app sign-in |
| `PROXY` | For region-blocked videos or rate limiting |
| `FFMPEG_LOCATION` | Only if ffmpeg isn't on PATH |

## Age-restricted videos and bot checks

Some videos need a signed-in YouTube account. When one does, the error offers to
borrow the sign-in from a browser you pick — no config files, no restart. The
choice is remembered, and **Sign out** clears it.

Chromium browsers (Chrome, Edge, Brave) lock their saved sign-ins while running,
so they only work if that browser is fully closed. Firefox has no such
restriction and is the reliable choice.

This hands the app your YouTube session, so it only ever happens when you click
a browser yourself.

## When YouTube breaks it

YouTube changes things and yt-dlp catches up. If extraction starts failing:

    .venv/Scripts/python.exe -m pip install -U yt-dlp

The installed version is reported by `http://127.0.0.1:5000/api/health`.

## How it picks a format

The curated list shows one row per quality, choosing **H.264 over VP9 over
AV1** at the same resolution. AV1 files are smaller, but a lot of TVs, phones
and editing software won't play them — and a raw format list gives you no way
to know that. Plain `https` streams are preferred over HLS ones (HLS reports
no filesize and downloads more slowly), and original audio is preferred over
YouTube's loudness-normalised `-drc` duplicates.

Tick **Show all formats** for the unfiltered table.

## Tests

    .venv/Scripts/python.exe -m pytest              # offline, fast
    .venv/Scripts/python.exe -m pytest -m network   # one real extraction

## Scope

Phase 1 is YouTube single videos only. Playlists, channels, live streams and
subtitles are deliberately out — see `docs/superpowers/specs/`.
