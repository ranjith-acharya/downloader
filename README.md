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
| `COOKIES_FILE` | A Netscape `cookies.txt`, if you have one |
| `PROXY` | For region-blocked videos or rate limiting |
| `FFMPEG_LOCATION` | Only if ffmpeg isn't on PATH |
| `NETWORK_RETRIES` | How many times a stalled transfer retries. Default 30 |

## "YouTube wants to check that a real person is asking for this"

YouTube's anti-automation check. It is aimed at the request, not the video —
the same link works again once it lifts, usually within a few minutes to a few
hours. It tends to appear after a burst of downloads from one connection.

There is no automatic way around it. Passing `--extractor-args
player_client=android` is the usual advice and it is a trap: the request goes
through, but that client only returns one real stream (640x360), so you would
silently get a 360p file where 2160p was on offer. This app does not do that.

If you need a gated video immediately, export a `cookies.txt` from a browser
you are signed into and point `COOKIES_FILE` at it.

## Age-restricted videos

Age-restricted videos can't be downloaded. The app says just that — one line,
no suggested fixes, because there aren't any.

This isn't a gap waiting to be filled. Chrome 127+ seals its cookies with
App-Bound Encryption, whose key is released only to Chrome's own signed
executable; yt-dlp's decryptor handles `v10` and DPAPI, and has no `v20` path.
Chrome also holds an exclusive lock on the cookie database while running, so it
can't even be read. Both walls are deliberate, and getting past them means
impersonating Chrome — which is what credential-stealing malware does.

If you have cookies from somewhere you trust, `COOKIES_FILE` still accepts a
Netscape `cookies.txt`.

## Video details

Probing a URL also pulls out the description, tags, categories, view and like
counts, and the upload date. The panel is collapsed by default so the format
list stays the first thing you see, and description and tags each have a copy
button.

## When the connection drops

Downloads survive a flaky network. If the transfer stalls, the bar freezes
where it is and turns amber — *No connection — retrying (3/30)* — while it
waits out a backoff of 1, 2, 4, 8 then 15 seconds per attempt. That is about
six minutes of grace, and it recovers on its own without losing a byte.

If the network is still gone after that, the download stops but **keeps what
it already has**. The row offers **Resume**, which continues from the exact
byte it stopped at rather than starting the file again. Cancel stays instant
throughout, including in the middle of a backoff wait.

Partial downloads live in a hidden `.incomplete` folder inside your download
folder, one subfolder per job. It is created only while something is actually
downloading and removed the moment nothing is staged in it, so you should
never see it. Anything abandoned by a crash is swept after 24 hours.

## What the user sees when something fails

Every failure is shown as one plain sentence, and where there is something
useful to do about it, one more. yt-dlp's own text never reaches the screen —
it names socket error numbers, Python exceptions and internal extractor steps,
none of which a person can act on. It goes to the server log instead, where it
is worth reading. An error with no matching pattern still gets an English
sentence rather than being passed through raw.

Guarded by tests: `tests/plain_language.py` holds the vocabulary, and
`test_no_raw_yt_dlp_text_ever_reaches_the_user` runs a corpus of real yt-dlp
failures through the classifier to check none of it leaks.

## When YouTube breaks it

YouTube changes things and yt-dlp catches up. If downloads start failing:

    .venv/Scripts/python.exe -m pip install -U yt-dlp

The installed version is reported by `http://127.0.0.1:5000/api/health`.

## Finished files

A completed row shows **✓ Saved** and an **Open folder** button, which opens
the file selected in Explorer. Nothing is ever written to your download folder
until it is complete, so a half-finished file can't be mistaken for a real one.

Before a download starts, the app checks there is room for it — a merge peaks
at roughly double the finished size — and refuses with the actual numbers
rather than failing at 100%.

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
