# YouTube Downloader

Paste a YouTube link, see a real list of qualities, download one at a time.

A small Flask app that runs on your own machine. No account, no database, no
telemetry, nothing uploaded anywhere — it fetches a video and writes a file to
a folder you choose.

- **A curated quality list**, not a wall of 40 format IDs. One row per quality,
  each with its actual file size.
- **Live progress** with a working cancel, in the row you clicked.
- **Survives a flaky connection** — it waits out the outage, and if the network
  stays gone it keeps what it downloaded and offers **Resume**.
- **Audio too**: native m4a/Opus, or MP3 320 kbps.
- **Plain-English errors.** yt-dlp's raw output never reaches the screen.

---

## Prerequisites

| | Needed | Why |
|---|---|---|
| **Python** | 3.10 or newer | Developed and tested on 3.12.10 |
| **ffmpeg** | Any recent build | 1080p and above arrive as separate video and audio streams that must be joined, and MP3 conversion needs it |
| **OS** | Windows, macOS or Linux | Developed on Windows 11. The folder picker and *Open folder* button use each platform's native equivalent |

Everything else installs with pip.

### Installing ffmpeg

Without it the app still runs, but only shows qualities that already contain
sound (usually up to 360p) and hides the MP3 option. It tells you so.

    # Windows (winget)
    winget install Gyan.FFmpeg

    # Windows (chocolatey)
    choco install ffmpeg

    # macOS
    brew install ffmpeg

    # Debian / Ubuntu
    sudo apt install ffmpeg

Check it worked:

    ffmpeg -version

If you'd rather not put it on `PATH`, set `FFMPEG_LOCATION` instead (see
[Configuration](#configuration)).

---

## Install

    git clone https://github.com/ranjith-acharya/downloader.git
    cd downloader

    python -m venv .venv

Then activate the virtual environment:

    # Windows (PowerShell)
    .venv\Scripts\Activate.ps1

    # Windows (Git Bash / cmd)
    source .venv/Scripts/activate

    # macOS / Linux
    source .venv/bin/activate

And install the dependencies:

    pip install -r requirements.txt

> If PowerShell refuses to run the activation script, either use
> `.venv\Scripts\python.exe` directly instead of activating, or allow local
> scripts once with
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

---

## Run

    python run.py

Then open **http://127.0.0.1:5000**.

It binds to `127.0.0.1` only and refuses requests that arrive under any other
hostname, so it is not reachable from your network. That is deliberate and not
configurable — see [Security](#security).

To stop it, press `Ctrl+C` in the terminal.

---

## Using it

1. **Paste a link.** Formats load on their own — you don't have to press
   anything. `youtube.com/watch`, `youtu.be`, `/shorts/` and `/embed/` links
   all work.
2. **Choose where to save.** *Change…* opens your system's folder picker. The
   choice is remembered between runs.
3. **Pick a quality** from the **Video** or **Audio** tab and press
   **Download**. The progress bar appears in that row, with a **✕** to cancel.
4. **Open the file.** A finished row shows **✓ Saved** and **Open folder**,
   which opens your file browser with the file selected.

One download runs at a time. Starting a second is refused rather than queued.

**Video details** — the collapsible panel holds the description, tags,
categories, view and like counts and upload date, with copy buttons on the
description and tags.

---

## Configuration

Optional. Copy `.env.example` to `.env` and set only what you need.

| Variable | Purpose |
|---|---|
| `DOWNLOAD_DIR` | Where finished files go. Default `~/Downloads/yt_downloader`. The *Change…* button overrides this and is remembered |
| `PORT` | Default 5000 |
| `FFMPEG_LOCATION` | Folder containing the ffmpeg binary, if it isn't on `PATH` |
| `COOKIES_FILE` | A Netscape `cookies.txt`, if you have one |
| `PROXY` | e.g. `http://127.0.0.1:8080`, for region-blocked videos |
| `NETWORK_RETRIES` | How long a stalled transfer keeps trying. Default 30 attempts, roughly six minutes |
| `PROBE_TIMEOUT` | Seconds to wait when looking a video up. Default 45 |

`.env` and the remembered folder (`settings.json`) are both gitignored.

---

## Troubleshooting

### "YouTube wants to check that a real person is asking for this"

YouTube's anti-automation check. It targets the *request*, not the video — the
same link works again once it lifts, usually within minutes to a few hours. It
tends to appear after a burst of downloads from one connection.

There's no automatic way around it. `player_client=android` is the advice you'll
find everywhere and it's a trap: the request goes through, but that client
returns a single real stream at 640×360, so you'd silently get a 360p file
where 2160p was on offer. This app doesn't do that.

If you need a gated video now, export a `cookies.txt` from a browser you're
signed into and point `COOKIES_FILE` at it.

### "This video is age-restricted"

These can't be downloaded, and that's a dead end rather than a missing feature.
Chrome 127+ seals its cookies with App-Bound Encryption, whose key is released
only to Chrome's own signed executable; yt-dlp's decryptor handles `v10` and
DPAPI and has no `v20` path. Chrome also holds an exclusive lock on the cookie
database while running, so it can't even be read. Getting past that means
impersonating Chrome, which is what credential-stealing malware does.

`COOKIES_FILE` still works if you have cookies from a source you trust.

### The connection dropped

Downloads are built to survive it. When a transfer stalls the bar freezes where
it is and turns amber — *No connection — retrying (3/30)* — while it waits out
a backoff of 1, 2, 4, 8 then 15 seconds per attempt. That's about six minutes
of grace, and it recovers on its own without losing a byte.

If the network is still gone after that, the download stops but **keeps what it
already has**, and the row offers **Resume**, which continues from the exact
byte it stopped at. Cancel stays instant throughout, including mid-backoff.

Partial downloads live in a hidden `.incomplete` folder inside your download
folder. It exists only while something is downloading and is removed as soon as
nothing is staged in it, so you shouldn't ever see it. Anything left by a crash
is swept after 24 hours.

### Downloads suddenly stopped working

YouTube changes things and yt-dlp catches up, usually within days:

    pip install -U yt-dlp

The installed version is reported at http://127.0.0.1:5000/api/health.

### "Not enough space"

Checked before the download starts rather than discovered at 100%. A merge
peaks at roughly double the finished size, because both streams and then
ffmpeg's output are staged before anything moves.

---

## How it picks a quality

One row per resolution, choosing **H.264 over VP9 over AV1** at the same
quality. AV1 files are smaller, but plenty of TVs, phones and editing software
won't play them, and a raw format list gives you no way to know that.

Plain `https` streams are preferred over HLS ones — HLS reports no file size
and downloads more slowly — and YouTube's original audio is preferred over its
loudness-normalised `-drc` duplicates.

---

## Security

- Binds to `127.0.0.1` only. The host is fixed in code, not read from the
  environment, so it can't be widened by accident.
- Requests whose `Host` or `Origin` header names anything but loopback are
  rejected, which blocks DNS rebinding and cross-origin form posts.
- The yt-dlp format selector is never sent to the browser and never accepted
  from it — a client-supplied selector would be an injection into yt-dlp's own
  selection language.
- A URL must match a registered provider before it reaches yt-dlp, so this
  can't be used as a general-purpose fetcher.
- Nothing is persisted but your chosen download folder.

---

## Development

### Tests

    pytest                 # 249 offline tests, a few seconds
    pytest -m network      # one real extraction against YouTube

Network-marked tests are deselected by default so the suite never depends on
YouTube being cooperative.

### Layout

    app.py              HTTP shell — validates, delegates, serialises
    run.py              entrypoint
    config.py           settings and ffmpeg detection
    core/
      errors.py         exception taxonomy + yt-dlp message classification
      formats.py        turns raw formats into the curated list
      jobs.py           single-slot job registry, progress, cancellation
      models.py         the shared vocabulary
      naming.py         Windows-safe filenames
      retry.py          backoff and retry reporting
      reveal.py         opens the system file browser
      sinks.py          where finished files go
      providers/        one module per site; YouTube today
    static/, templates/ the single-page UI
    docs/               design document and implementation plan

`core/` never imports from `app.py`. Providers are registered behind a thin
protocol so a second site is a new file, not a rewrite.

### Branching

| Branch | Purpose |
|---|---|
| `main` | Stable. Always runnable, tagged for releases |
| `dev` | Integration. Where work lands first |
| `feature/<name>` | One feature, branched from `dev` |
| `fix/<name>` | One bug fix, branched from `dev` |

    git switch dev
    git switch -c feature/instagram-provider
    # ... work, commit ...
    git switch dev && git merge --no-ff feature/instagram-provider
    git branch -d feature/instagram-provider

When `dev` is stable, merge it into `main` and tag:

    git switch main && git merge --no-ff dev
    git tag -a v0.2.0 -m "..." && git push --follow-tags

**Merge rather than cherry-pick.** Cherry-picking `dev → main` copies commits
under new hashes, so the two branches diverge permanently and every later merge
re-conflicts over changes that are already there. Cherry-pick only to pull one
urgent fix out of an unfinished branch.

For an urgent fix to a released version, branch from `main`, merge it back into
`main`, then merge `main` into `dev` so the fix isn't lost on the next release.

### Commits

Conventional-commit prefixes: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`,
`chore:`. Subject in the imperative under ~72 characters, then a body
explaining *why* — what broke, what was tried, what was rejected.

---

## Scope

Phase 1 is YouTube single videos. Playlists, channels, live streams and
subtitles are deliberately out; see [`docs/design.md`](docs/design.md).

Later phases add other sites — Instagram and TikTok first — behind the existing
provider protocol.

## Licence

Not yet chosen. Until one is added, all rights reserved. For personal use, and
only for content you have the right to download; respect YouTube's Terms of
Service and copyright law where you live.
