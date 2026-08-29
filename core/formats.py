"""Turning yt-dlp's 40-60 raw formats into a list a human can choose from.

The ranking is compatibility-first on purpose: AV1 gives smaller files, but a
large share of TVs, phones and editing software will not play it, and nothing
in a raw format list tells the user that.
"""
from __future__ import annotations

from core.models import FormatOption

_MERGE_NOTE = "video only — audio is merged in automatically"


def _vcodec_rank(vcodec: str | None) -> int:
    v = (vcodec or "").lower()
    if v.startswith(("avc1", "h264")):
        return 0
    if v.startswith(("vp9", "vp09")):
        return 1
    if v.startswith(("av01", "av1")):
        return 2
    return 9


_CODEC_LABELS = {0: "H.264", 1: "VP9", 2: "AV1"}


def _vcodec_label(vcodec: str | None) -> str:
    rank = _vcodec_rank(vcodec)
    if rank in _CODEC_LABELS:
        return _CODEC_LABELS[rank]
    return (vcodec or "?").split(".")[0]


def _container_for(vcodec: str | None) -> str:
    """yt-dlp accepts a '/'-separated preference list and picks the first that fits."""
    rank = _vcodec_rank(vcodec)
    if rank == 0:
        return "mp4/mkv"
    if rank in (1, 2):
        return "webm/mkv"
    return "mkv"


def _audio_pref_for(vcodec: str | None) -> str:
    return "m4a" if _vcodec_rank(vcodec) == 0 else "webm"


def _protocol_rank(fmt: dict) -> int:
    """Prefer plain https over fragmented streams.

    YouTube publishes the same quality twice: an m3u8 (HLS) stream with a
    flattering `tbr` and no filesize, and a plain https DASH stream with a real
    size. Ranking on bitrate alone picks the HLS one, which is slower to fetch
    and leaves the user staring at "size unknown".
    """
    protocol = (fmt.get("protocol") or "").lower()
    if "m3u8" in protocol:
        return 2
    if "dash" in protocol:
        return 1
    return 0


def _size_of(fmt: dict) -> tuple[int | None, bool]:
    if fmt.get("filesize"):
        return int(fmt["filesize"]), False
    if fmt.get("filesize_approx"):
        return int(fmt["filesize_approx"]), True
    return None, False


def _human_size(size: int | None) -> str:
    if not size:
        return "size unknown"
    mb = size / 1_000_000
    return f"{mb / 1000:.2f} GB" if mb >= 1000 else f"{mb:.0f} MB"


def _is_video(fmt: dict) -> bool:
    return (fmt.get("vcodec") or "none") != "none" and bool(fmt.get("height"))


def _is_audio(fmt: dict) -> bool:
    return (fmt.get("vcodec") or "none") == "none" and (fmt.get("acodec") or "none") != "none"


MP3_BITRATE_BPS = 320_000


def curate(raw_formats: list[dict], *, ffmpeg_available: bool = True,
           duration: int | None = None) -> list[FormatOption]:
    usable = [f for f in raw_formats if f.get("ext") != "mhtml" and f.get("format_id")]
    videos = [f for f in usable if _is_video(f)]
    audios = [f for f in usable if _is_audio(f)]

    if not ffmpeg_available:
        # Without ffmpeg we cannot merge, so only self-contained streams work.
        videos = [f for f in videos if (f.get("acodec") or "none") != "none"]

    # Non-DRC first, then bitrate. YouTube's loudness-normalised "-drc"
    # duplicates measure a hair higher (129.49 vs 129.488 kbps), so bitrate
    # alone always picks the processed audio. That difference is noise; the
    # dynamic-range compression is not.
    def audio_key(fmt: dict) -> tuple:
        is_drc = "drc" in str(fmt.get("format_id") or "").lower()
        return (not is_drc, fmt.get("abr") or 0, -_protocol_rank(fmt))

    best_m4a = max((f for f in audios if f.get("ext") == "m4a"),
                   key=audio_key, default=None)
    best_opus = max((f for f in audios if f.get("ext") in ("webm", "opus")),
                    key=audio_key, default=None)

    options: list[FormatOption] = []
    options.extend(_video_options(videos, best_m4a, best_opus))
    options.extend(_audio_options(audios, best_m4a, best_opus, ffmpeg_available,
                                  duration))
    return options


def _video_options(videos, best_m4a, best_opus) -> list[FormatOption]:
    groups: dict[tuple[int, int], list[dict]] = {}
    for fmt in videos:
        fps = fmt.get("fps") or 0
        bucket = 60 if fps >= 50 else 30
        groups.setdefault((int(fmt["height"]), bucket), []).append(fmt)

    rows: list[FormatOption] = []
    for (height, bucket), items in groups.items():
        items.sort(key=lambda f: (_vcodec_rank(f.get("vcodec")),
                                  _protocol_rank(f),
                                  -(f.get("tbr") or 0),
                                  -(_size_of(f)[0] or 0)))
        best = items[0]
        vcodec = best.get("vcodec")
        needs_merge = (best.get("acodec") or "none") == "none"
        size, estimated = _size_of(best)

        if needs_merge:
            pref = _audio_pref_for(vcodec)
            selector = f"{best['format_id']}+bestaudio[ext={pref}]/{best['format_id']}+bestaudio"
            container = _container_for(vcodec)
            partner = best_m4a if pref == "m4a" else best_opus
            partner = partner or best_opus or best_m4a
            if size is not None and partner:
                a_size, a_est = _size_of(partner)
                if a_size:
                    size += a_size
                    estimated = estimated or a_est
        else:
            selector = str(best["format_id"])
            container = None

        ext = (container or best.get("ext") or "mp4").split("/")[0]
        quality = f"{height}p60" if bucket == 60 else f"{height}p"
        rows.append(FormatOption(
            key=f"v-{height}-{bucket}",
            kind="video",
            label=f"{quality} · {ext.upper()} ({_vcodec_label(vcodec)})",
            ext=ext,
            selector=selector,
            height=height,
            fps=best.get("fps"),
            vcodec=vcodec,
            acodec=best.get("acodec") if not needs_merge else None,
            filesize=size,
            filesize_is_estimate=estimated,
            needs_merge=needs_merge,
            note=_MERGE_NOTE if needs_merge else None,
            merge_container=container,
        ))

    rows.sort(key=lambda r: (-(r.height or 0), -(r.fps or 0)))
    return rows


def _audio_options(audios, best_m4a, best_opus, ffmpeg_available,
                   duration=None) -> list[FormatOption]:
    rows: list[FormatOption] = []
    for fmt, ext, name in ((best_m4a, "m4a", "AAC"), (best_opus, "opus", "Opus")):
        if not fmt:
            continue
        size, estimated = _size_of(fmt)
        abr = fmt.get("abr")
        rows.append(FormatOption(
            key=f"a-{ext}",
            kind="audio",
            label=f"Audio only · {ext.upper()} ({name}{f', {abr:.0f} kbps' if abr else ''})",
            ext=ext,
            selector=str(fmt["format_id"]),
            acodec=fmt.get("acodec"),
            abr=abr,
            filesize=size,
            filesize_is_estimate=estimated,
        ))
    rows.sort(key=lambda r: -(r.abr or 0))

    if audios and ffmpeg_available:
        # The file doesn't exist until ffmpeg makes it, so there is no real
        # size to report. Constant bitrate times duration is right to within
        # a percent or so, which beats showing nothing.
        estimated_size = int(MP3_BITRATE_BPS / 8 * duration) if duration else None
        # Progress has to be measured against the bytes that cross the wire,
        # which is the source audio, not the larger file ffmpeg writes.
        source_sizes = [_size_of(f)[0] for f in (best_m4a, best_opus) if f]
        source_size = max([s for s in source_sizes if s], default=None)
        rows.append(FormatOption(
            key="a-mp3-320",
            kind="audio",
            label="Audio only · MP3 (320 kbps, converted)",
            ext="mp3",
            selector="bestaudio/best",
            abr=320,
            filesize=estimated_size,
            filesize_is_estimate=estimated_size is not None,
            source_filesize=source_size,
            postprocess="mp3-320",
            note="re-encoded from YouTube's audio — plays anywhere",
        ))
    return rows


def summarize_raw(raw_formats: list[dict]) -> list[dict]:
    """Rows for the 'Show all formats' table. Straight passthrough, no judgement."""
    out = []
    for fmt in raw_formats:
        height, width = fmt.get("height"), fmt.get("width")
        resolution = fmt.get("resolution") or (
            f"{width}x{height}" if width and height else ("audio only" if _is_audio(fmt) else "—")
        )
        size, estimated = _size_of(fmt)
        out.append({
            "format_id": fmt.get("format_id"),
            "ext": fmt.get("ext"),
            "resolution": resolution,
            "fps": fmt.get("fps"),
            "vcodec": fmt.get("vcodec"),
            "acodec": fmt.get("acodec"),
            "tbr": fmt.get("tbr"),
            "filesize": size,
            "protocol": fmt.get("protocol"),
            "note": ("~" + _human_size(size)) if estimated else _human_size(size),
        })
    return out
