# YouTube Downloader — Phase 1 Design

**Date:** 2026-08-29
**Status:** Approved, ready for implementation planning
**Scope:** Phase 1 of a multi-platform media downloader. YouTube only.

## 1. Purpose

A local web utility. The user pastes a YouTube video URL, sees the real list of
available video and audio formats, picks one, and gets the file on disk with
live progress and a working cancel button.

It exists because the available tools either hide the format list, silently
serve 360p because they cannot merge separate video and audio streams, or wrap
the whole thing in advertising. This tool shows the truth and merges correctly.

### Success criteria

- Paste any normal YouTube watch URL, get an accurate format list in under 5 seconds.
- Download 1080p or higher and receive a single playable file with audio.
- Every failure produces a message that names the cause and the fix.
- No file ever appears in the download folder in a partial state.
- The whole app is deletable by deleting one folder. No database, no accounts,
  no residue.

## 2. Non-goals for phase 1

Deferred deliberately, not dropped:

- **Other platforms.** Instagram, TikTok and others come in later phases. The
  provider interface exists from day one so they are additive.
- **Playlists and channels.** Rejected with a specific message.
- **Live stream capture.** Unbounded-duration recording is a different
  pipeline, not a variant of this one.
- **Subtitles.** Self-contained, but it is a second selection UI beside the
  format list.
- **Download history and persistence.** Explicitly out. No database.
- **Multiple concurrent downloads.** One at a time, by design.
- **Authentication or multi-user support.** Single local user.

## 3. Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Extractor | `yt-dlp` as a Python library | Structured progress via `progress_hooks`, no stdout parsing, no Windows process-tree management for cancel |
| Delivery | Write to local disk, behind a `StorageSink` interface | Hosted mode later becomes a second sink, not a rewrite |
| Progress transport | Browser polls every 750 ms | No extra dependency, no long-lived connections, no dev-server threading traps. SSE is prettier and more fragile |
| Format list | Curated one row per quality, with a "Show all" toggle | The curated list is the product; the raw table costs nothing since we already hold the data |
| Persistence | None. In-memory job registry, in-memory probe cache | The tool is a utility, not a service |
| Audio | Native m4a and opus rows, plus a synthesised MP3 320k row | Covers both the quality case and the plays-in-my-car case |
| Concurrency | Exactly one active job | Matches the requirement and removes an entire class of bugs |
| Frontend | Vanilla JS, no framework, no build step | A build toolchain in a pure-Python project is friction with no payoff |
| Providers | Thin `Provider` protocol, `YouTubeProvider` its only implementation | ~20 lines now; the difference between phase 2 being additive and being a rewrite |

### Rejected alternatives

- **yt-dlp as a subprocess.** Better crash isolation and trivially clean
  cancellation, but on Windows killing yt-dlp without orphaning its child
  ffmpeg needs process groups and job objects. We do not need the isolation in
  a single-user local tool.
- **Hybrid (library to probe, subprocess to download).** Best cancel semantics,
  but two integration surfaces to maintain against a fast-moving library.
- **Server-Sent Events for progress.** Marginal UX gain, meaningfully more
  failure modes.

### Accepted cost of the library approach

An ffmpeg merge already in flight cannot be interrupted. Cancel during a merge
marks the job `cancelling`, lets the merge complete (seconds, up to ~30 s for
4K), then deletes the output. The UI states this honestly rather than pretending
the cancel was instant.

## 4. Layout

```
yt_downloader/
├── run.py                     # entrypoint, use_reloader=False
├── app.py                     # Flask factory + routes; no business logic
├── config.py                  # settings from env with defaults
├── requirements.txt
├── .env.example
├── core/
│   ├── __init__.py
│   ├── providers/
│   │   ├── __init__.py        # registry: resolve(url) -> Provider | None
│   │   ├── base.py            # Provider protocol, MediaInfo, FormatOption
│   │   └── youtube.py         # YouTubeProvider
│   ├── formats.py             # curation: raw yt-dlp formats -> FormatOption[]
│   ├── jobs.py                # Job, JobRegistry, state machine, cancel
│   ├── sinks.py               # StorageSink protocol, LocalDiskSink
│   ├── naming.py              # sanitisation, path limits, collisions
│   ├── errors.py              # exception taxonomy, yt-dlp message mapping
│   └── probe_cache.py         # TTL dict for probe results
├── static/{app.js,style.css}
├── templates/index.html
└── tests/
    ├── fixtures/*.json        # captured yt-dlp payloads
    └── test_{formats,naming,jobs,errors,api}.py
```

`app.py` validates input, calls `core`, and serialises. Every module under
`core/` is importable and testable without Flask.

## 5. Data model

```python
@dataclass(frozen=True)
class FormatOption:
    key: str                    # opaque token handed to the client
    kind: Literal["video", "audio"]
    label: str                  # "1080p60 · MP4 (H.264)"
    height: int | None
    fps: int | None
    ext: str                    # container the user will receive
    vcodec: str | None
    acodec: str | None
    abr: float | None
    filesize: int | None        # bytes
    filesize_is_estimate: bool
    needs_merge: bool
    note: str | None
    selector: str               # yt-dlp format string — SERVER SIDE ONLY
    merge_container: str | None # "mp4" | "mkv" | "webm"
    postprocess: str | None     # "mp3-320" or None

@dataclass(frozen=True)
class MediaInfo:
    id: str
    title: str
    uploader: str | None
    duration: int | None        # seconds; None for live
    thumbnail: str | None
    webpage_url: str
    is_live: bool
    formats: list[FormatOption]
    raw_formats: list[dict]
    warnings: list[str]
```

`FormatOption.selector` is **never serialised to the client**. The client
receives `key` and returns `key`. The server maps key to selector from its own
probe result. A client-supplied selector would be an injection into yt-dlp's
format-selector language.

## 6. Format curation

```
curate(raw_formats) -> list[FormatOption]
```

**Video rows.** Take formats with `vcodec != "none"` and a known `height`. Drop
storyboards (`ext == "mhtml"`) and entries with no usable URL. Group by
`(height, fps_bucket)` where `fps_bucket` is 60 when `fps >= 50`, else 30.
Within each group rank codecs **H.264 (avc1) = 0, VP9 = 1, AV1 (av01) = 2** and
pick the lowest rank; tie-break on higher `tbr`, then larger `filesize`.

Compatibility-first codec ranking is deliberate. AV1 gives smaller files but a
significant share of TVs, phones and editing software will not play it, and the
user has no way to know that from a format list.

`needs_merge` is true when `acodec == "none"`. The selector for a merge row is
`"{format_id}+bestaudio[ext=m4a]/{format_id}+bestaudio"`. Container choice:

| Video codec | Audio codec | Container |
|---|---|---|
| avc1 | m4a / aac | `mp4` |
| vp9 / av01 | opus | `webm` |
| anything mixed | — | `mkv` |

VP9 with Opus in an MP4 container is legal but poorly supported; `mkv` is the
honest fallback rather than producing a file some players reject.

**Audio rows.** Formats with `vcodec == "none"` and `acodec != "none"`. Emit the
best m4a by `abr` and the best opus by `abr`, each only when a format of that
type exists, plus one synthesised **MP3 320k** row whose selector is
`bestaudio/best` with `postprocess = "mp3-320"` and `ext = "mp3"`. The MP3 row
is emitted whenever any audio format exists and ffmpeg is available; it is
omitted when ffmpeg is missing, since the conversion cannot run.

**Sizes.** Use `filesize` when present. Fall back to `filesize_approx` with
`filesize_is_estimate = True`. When both are absent the row shows
"size unknown" — never a fabricated number.

**Ordering.** Video rows by height descending then fps descending, then audio
rows by bitrate descending, MP3 last.

## 7. HTTP API

All endpoints accept and return JSON.

### `POST /api/probe`

Request: `{"url": "..."}`

`200`:
```json
{
  "media": {"id": "...", "title": "...", "uploader": "...", "duration": 213,
            "duration_text": "3:33", "thumbnail": "...", "webpage_url": "...",
            "is_live": false},
  "formats": [],
  "raw_formats": [],
  "warnings": []
}
```

`formats` entries are `FormatOption` minus `selector`. `raw_formats` entries
carry `format_id`, `ext`, `resolution`, `fps`, `vcodec`, `acodec`, `tbr`,
`filesize`, `protocol` and `note`. `duration_text` is derived from `duration`
at serialisation time and is not stored on `MediaInfo`.

This endpoint is **synchronous** — it blocks the request for the duration of
the extraction, bounded by `PROBE_TIMEOUT`. It does not create a job. The
`probing` job state in Section 8 applies only to the re-probe a download
performs on a probe-cache miss.

### `POST /api/download`

Request: `{"url": "...", "format_key": "..."}`

- `202` → `{"job_id": "..."}`
- `409` → a job is already running, with the running `job_id` and its title

Resolves `format_key` against the probe cache; on a miss it re-probes. An
unknown key after a fresh probe is a `400`.

### `GET /api/jobs/<id>`

```json
{"id": "...", "state": "downloading", "phase": "Downloading video",
 "percent": 42.5, "downloaded_bytes": 0, "total_bytes": 0, "speed": 0,
 "eta": 0, "title": "...", "filename": "...", "output_path": null,
 "error": null, "started_at": 0, "elapsed": 0}
```

`state` is one of `queued`, `probing`, `downloading`, `merging`, `converting`,
`finalizing`, `completed`, `cancelling`, `cancelled`, `failed`. `phase` is the
human-readable label shown in the UI.

### `DELETE /api/jobs/<id>`

`202` with `state: "cancelling"` when a merge is in flight, otherwise `200`
with `state: "cancelled"`. Cancelling a terminal job is a no-op `200`.

### `GET /api/jobs/active`

The active job snapshot, or `204` when idle. The page calls this on load so a
refresh or a reopened tab re-attaches to a running download.

### `GET /api/health`

```json
{"ffmpeg": true, "ffmpeg_version": "8.1", "yt_dlp_version": "2026.08.01",
 "download_dir": "...", "download_dir_writable": true}
```

Feeds the ffmpeg banner and the yt-dlp version shown in the footer.

### Error envelope

```json
{"error": {"code": "AUTH_REQUIRED", "message": "...", "hint": "..."}}
```

## 8. Job lifecycle

```
queued -> probing -> downloading -> merging|converting -> finalizing -> completed
                            \-> cancelling -> cancelled
                            \-> failed
```

One active job at a time. A second `POST /api/download` returns `409` naming
what is running rather than silently queueing.

**Threading.** The worker is a single `threading.Thread`. Downloads are I/O
bound and ffmpeg is a subprocess, so the GIL is not a constraint. The `Job`
record is mutated by the worker and read by request threads; every read returns
a snapshot taken under a `threading.Lock`. This is the one place a race would
produce visibly wrong progress numbers.

**Progress.** `progress_hooks` supply `downloaded_bytes`, `total_bytes` (or
`total_bytes_estimate`), `speed`, `eta` and `status`. `postprocessor_hooks`
supply the merge and conversion phases. A merge job reports two download passes
(video, then audio); percent is computed over the combined known total when
available, and the phase label names which stream is downloading.

**Cancel.** `DELETE` sets a `threading.Event`. The progress hook checks it on
every callback and raises `DownloadCancelled`, so cancellation during download
is sub-second. During post-processing the event cannot interrupt ffmpeg; the
job enters `cancelling` with the phase "finishing merge before cancelling",
and the output is deleted when ffmpeg returns.

**Atomic writes.** Every download targets
`<DOWNLOAD_DIR>/.incomplete/<job_id>/`. The finished file moves to its final
path only on success. This yields three properties for free: no partial file
ever appears in the download folder, cancel and crash cleanup is one `rmtree`,
and collision handling happens once at the move.

**Registry hygiene.** Terminal jobs are retained in memory, capped at the last
20, then evicted.

**Reloader.** `run.py` starts Flask with `use_reloader=False`. The auto-reloader
would restart the process and orphan a running download.

## 9. Filenames and paths

`naming.py` holds pure functions, tested exhaustively.

```
sanitize_stem(title) -> str
```

1. Normalise to NFC.
2. Remove Unicode bidi controls (`U+202A`–`U+202E`, `U+2066`–`U+2069`,
   `U+200E`, `U+200F`) — they can visually disguise a file extension.
3. Remove control characters `0x00`–`0x1F` and `0x7F`.
4. Replace `< > : " / \ | ? *` with `-`.
5. Collapse whitespace runs to a single space, then strip.
6. Strip trailing dots and spaces. Windows silently drops them, producing a
   "file not found" on a path we believe we wrote.
7. If the stem case-insensitively equals a reserved device name — `CON`, `PRN`,
   `AUX`, `NUL`, `COM0`–`COM9`, `LPT0`–`LPT9` — prefix with `_`. The check
   applies to the stem, because `CON.mp4` is reserved too.
8. If empty after all of the above, use `video`.

```
fit_stem(directory, stem, ext, limit=240) -> str
```

Returns a possibly-truncated **stem**, never a full path. If
`directory / (stem + ext)` would exceed `limit` characters, the stem is
truncated — the extension is always preserved — reserving 5 characters of
headroom for a ` (12)` collision suffix, and any trailing space or dot left by
the cut is stripped. If the directory alone leaves fewer than 8 characters for
the stem, raise `PathTooLongError` naming the directory. The limit is 240
rather than 260 to stay clear of `MAX_PATH` even where long paths are not
enabled.

```
unique_path(directory, stem, ext) -> Path
```

Try `stem.ext`, then `stem (1).ext` … `stem (999).ext`, then fall back to a
short uuid suffix.

**Move retries.** The final move retries with backoff (5 attempts,
0.2 s → 3 s). Antivirus and Windows Search holding a freshly written file open
is common and transient.

**Console encoding.** `run.py` forces UTF-8 on stdout and stderr so logging a
title containing emoji or CJK does not raise `UnicodeEncodeError` on a cp1252
console.

## 10. Configuration

`config.py`, read from the environment with `.env` support.

| Setting | Default | Notes |
|---|---|---|
| `DOWNLOAD_DIR` | `~/Downloads/yt_downloader` | Created and write-tested at startup |
| `HOST` | `127.0.0.1` | See Security |
| `PORT` | `5000` | Port-in-use produces a named error |
| `FFMPEG_LOCATION` | auto via `shutil.which` | Explicit override supported |
| `COOKIES_FROM_BROWSER` | unset | `chrome`, `edge`, `firefox`, `brave` |
| `COOKIES_FILE` | unset | Netscape cookies.txt; takes precedence |
| `PROXY` | unset | For geo-blocks and rate limits |
| `PROBE_TIMEOUT` | `45` seconds | Hard cap on extraction |
| `SOCKET_TIMEOUT` | `20` seconds | |
| `FRAGMENT_RETRIES` | `10` | |
| `MAX_PATH_LEN` | `240` | |
| `TEMP_SWEEP_HOURS` | `24` | Age threshold for orphaned temp directories |
| `JOB_HISTORY_MAX` | `20` | |

Dependencies: `Flask`, `yt-dlp`, `python-dotenv`, `pytest`. Nothing else.

## 11. Security

Three concrete risks, each cheaply closed.

1. **Bind to `127.0.0.1` only.** The app fetches arbitrary remote URLs and
   writes files to disk. On `0.0.0.0` anyone on the same network can drive it.
2. **Origin check plus JSON-only endpoints.** A malicious page open in another
   browser tab can POST to `localhost:5000`. Requiring
   `Content-Type: application/json` blocks simple cross-origin form posts,
   which cannot set that header without a CORS preflight; an `Origin` and
   `Host` allowlist blocks the remainder, including DNS-rebinding attempts.
3. **URL must match a registered provider.** Anything unmatched is rejected
   before reaching yt-dlp. Without this the tool is a general-purpose fetcher
   for whatever URL lands in the box.

Additionally: the format selector is never client-controlled (Section 5), and
the output directory is fixed by configuration and never client-supplied.

## 12. Error taxonomy

`errors.py` defines one exception hierarchy. Each exception carries `code`,
`user_message`, `hint` and `http_status`.

| Exception | Code | Status |
|---|---|---|
| `UnsupportedUrlError` | `UNSUPPORTED_URL` | 400 |
| `PlaylistNotSupportedError` | `PLAYLIST_UNSUPPORTED` | 400 |
| `LiveStreamNotSupportedError` | `LIVE_UNSUPPORTED` | 400 |
| `PremiereNotStartedError` | `PREMIERE_PENDING` | 400 |
| `VideoUnavailableError` | `VIDEO_UNAVAILABLE` | 404 |
| `AuthRequiredError` | `AUTH_REQUIRED` | 403 |
| `GeoBlockedError` | `GEO_BLOCKED` | 403 |
| `RateLimitedError` | `RATE_LIMITED` | 429 |
| `NetworkError` | `NETWORK_ERROR` | 502 |
| `ProbeTimeoutError` | `PROBE_TIMEOUT` | 504 |
| `FFmpegMissingError` | `FFMPEG_MISSING` | 500 |
| `DiskFullError` | `DISK_FULL` | 507 |
| `StorageError` | `STORAGE_ERROR` | 500 |
| `PathTooLongError` | `PATH_TOO_LONG` | 500 |
| `JobConflictError` | `JOB_CONFLICT` | 409 |
| `DownloadCancelled` | internal | — |

**Mapping yt-dlp errors.** yt-dlp raises `DownloadError` wrapping a message
string. Classification is by substring match, kept in a single ordered table in
`errors.py` so a yt-dlp wording change is a one-place fix:

| Substring | Maps to |
|---|---|
| `Private video` | `VideoUnavailableError` (private) |
| `Video unavailable`, `has been removed` | `VideoUnavailableError` |
| `confirm your age`, `age-restricted` | `AuthRequiredError` (age) |
| `not a bot`, `Sign in to confirm` | `AuthRequiredError` (bot) |
| `members-only`, `this channel's members` | `AuthRequiredError` (members) |
| `not available in your country`, `blocked it in your country` | `GeoBlockedError` |
| `HTTP Error 429`, `Too Many Requests` | `RateLimitedError` |
| `This live event will begin in`, `Premieres in` | `PremiereNotStartedError` |
| `Unable to download`, `urlopen error`, `Connection` | `NetworkError` |
| `ffmpeg` with `not found` or `not installed` | `FFmpegMissingError` |

Anything unmatched surfaces yt-dlp's own message verbatim with the hint
"try updating yt-dlp", rather than a generic "download failed".

## 13. Edge cases

Every row is a required behaviour, not an aspiration.

### Input the user pastes

| Case | Handling |
|---|---|
| `watch?v=X&list=PL...` copied from the player | `noplaylist: True`; downloads the single video. This is the most common paste and most tools get it wrong |
| `youtu.be/ID`, `/shorts/ID`, `m.youtube.com`, `music.youtube.com` | Normalised to a canonical watch URL |
| `&t=120` timestamp fragment | Stripped |
| Playlist, channel or `@handle` URL | Specific rejection message, not "invalid URL" |
| Whitespace, quotes or angle brackets around the paste | Trimmed before parsing |
| Non-YouTube URL | Provider registry produces an accurate message naming the unsupported platform |
| Not a URL at all, or a 2000-character string | Length cap plus clear rejection |

### State of the video

| Case | Handling |
|---|---|
| Private, deleted or removed | Distinct message per case from the error mapping |
| Age-restricted or members-only | Message names cookies configuration as the fix |
| Region-blocked | Message suggests the proxy setting |
| Live stream | Detected via `is_live`, rejected in phase 1 |
| Premiere not yet started | Rejected, showing the scheduled start time |
| Just-finished live, still processing | Format list may be partial; a warning says so rather than showing a misleading list |
| No filesize reported on any format | Row shows "size unknown" |
| Progressive-only ancient upload | Curation handles it; no crash on missing codec fields |
| AV1-only 8K | Handled by codec ranking fallback |
| Very long video, e.g. 10 hours | Size warning shown before starting |

### Network and YouTube pushing back

| Case | Handling |
|---|---|
| "Sign in to confirm you're not a bot" | Classified specifically, with cookies guidance. This is the single most common failure and most tools report it as "download failed" |
| HTTP 429 | Named as rate limiting, with wait and proxy suggestions |
| HTTP 403 on a fragment mid-download | yt-dlp retries internally; on exhaustion, "stream URL expired, retry" |
| Connection dropped, DNS failure, proxy misconfigured | Distinguished from each other; three different fixes |

### The local machine

| Case | Handling |
|---|---|
| ffmpeg missing | Checked at startup. Merge-requiring rows are disabled with an explanatory banner, rather than every 1080p download failing mysteriously |
| Disk full mid-download | `ENOSPC` caught, temp cleaned, message names the drive |
| Download directory missing, unwritable, or on an unplugged USB drive | Validated at startup and again at job start |
| Antivirus holding the file open during the final move | Move retried with backoff |
| Windows reserved filename, including with an extension | Prefixed with `_` |
| `MAX_PATH` overflow from a long title | Stem truncated, extension preserved |
| Emoji or CJK title | Fine on NTFS; console output forced to UTF-8 |
| Bidi override characters in a title | Stripped |
| Target filename already exists | ` (1)`, ` (2)`, … suffix |
| Port already in use | Named startup error, not a stack trace |

### The application

| Case | Handling |
|---|---|
| Second download requested while one runs | `409`, naming what is running |
| Browser tab closed or refreshed mid-download | Job continues; the page re-attaches via `GET /api/jobs/active` |
| Server killed mid-download | Startup sweeps `.incomplete/` directories older than `TEMP_SWEEP_HOURS` |
| Job registry growing without bound | Last 20 terminal jobs retained, then evicted |
| Probe hangs on a slow extraction | `PROBE_TIMEOUT` hard cap plus socket timeout |
| yt-dlp gone stale after a YouTube change | Installed version shown in the UI footer so `pip install -U yt-dlp` is the obvious fix |
| Download button double-clicked | Disabled client-side; the `409` is the real guard |
| Polling continuing after completion | Stops on any terminal state |

### Cancellation

| Case | Handling |
|---|---|
| Cancel during probe | Probe thread abandoned, job marked cancelled |
| Cancel during download | Sub-second, via the progress hook |
| Cancel during merge or conversion | Deferred; UI shows "finishing merge before cancelling", output deleted afterwards |
| Cancel after a terminal state | No-op `200` |

## 14. Testing

Test-driven throughout. The design is deliberately shaped so almost nothing
requires the network.

- **`formats.py`** against captured yt-dlp JSON fixtures: a normal video, a
  live stream, an age-restricted video, a progressive-only ancient upload, and
  one with no filesizes anywhere. Most of the logic and most of the bugs live
  here.
- **`naming.py`**: reserved names, 300-character titles, emoji, bidi
  characters, collisions, path-length overflow. Pure functions, exhaustive,
  fast.
- **`jobs.py`**: state machine transitions and cancellation, driven by a fake
  downloader. No yt-dlp, no sleeping.
- **`errors.py`**: every substring in the mapping table maps to the expected
  exception, and an unmatched message falls through correctly.
- **`app.py`**: the API contract against a stubbed provider, including the
  `409` conflict, the Origin check, and the error envelope.
- **One integration test** against a stable Creative Commons video, marked
  `@pytest.mark.network` and skipped by default.

## 15. Notes for phase 2

- Adding a platform means a new file under `core/providers/` and one registry
  line. Nothing else should need to change.
- Hosted mode means a second `StorageSink` implementation plus a real queue
  instead of the single-slot registry.
- Subtitles, playlists and live capture each slot in without disturbing the
  above.
- Git initialisation, branch strategy (`main` / `dev` / `feature/*`) and
  packaging come after phase 1 is working, per the project owner's plan.
