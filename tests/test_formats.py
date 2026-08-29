import json
from pathlib import Path
import pytest
from core.formats import curate, summarize_raw

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture
def normal():
    return load("formats_normal")


def test_storyboards_are_dropped(normal):
    assert all("sb" not in f.key for f in curate(normal))


def test_one_row_per_quality_bucket(normal):
    video = [f for f in curate(normal) if f.kind == "video"]
    labels = [f.label for f in video]
    assert len(labels) == len(set(labels))
    # 1080p30, 1080p60, 720p30
    assert len(video) == 3


def test_h264_wins_over_vp9_and_av1_at_the_same_quality(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 30)
    assert row.vcodec.startswith("avc1"), "compatibility-first ranking violated"
    assert "H.264" in row.label


def test_vp9_only_bucket_falls_through_to_vp9(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 60)
    assert row.vcodec.startswith("vp9")
    assert row.merge_container == "webm/mkv"


def test_merge_rows_are_flagged_and_carry_a_note(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 30)
    assert row.needs_merge is True
    assert "sound" in (row.note or "").lower()
    assert row.selector == "137+bestaudio[ext=m4a]/137+bestaudio"
    assert row.merge_container == "mp4/mkv"


def test_progressive_row_needs_no_merge(normal):
    row = next(f for f in curate(normal) if f.height == 720)
    assert row.needs_merge is False
    assert row.selector == "22"
    assert row.note is None


def test_merge_row_size_includes_the_audio_track(normal):
    row = next(f for f in curate(normal) if f.height == 1080 and f.fps == 30)
    assert row.filesize == 150000000 + 3400000


def test_audio_rows(normal):
    audio = [f for f in curate(normal) if f.kind == "audio"]
    exts = [f.ext for f in audio]
    assert "m4a" in exts and "opus" in exts and "mp3" in exts
    mp3 = next(f for f in audio if f.ext == "mp3")
    assert mp3.postprocess == "mp3-320"
    assert mp3.selector == "bestaudio/best"


def test_mp3_row_omitted_without_ffmpeg(normal):
    audio = [f for f in curate(normal, ffmpeg_available=False) if f.kind == "audio"]
    assert all(f.ext != "mp3" for f in audio)


def test_without_ffmpeg_only_progressive_video_offered(normal):
    video = [f for f in curate(normal, ffmpeg_available=False) if f.kind == "video"]
    assert [f.height for f in video] == [720]
    assert all(not f.needs_merge for f in video)


def test_ordering_is_best_video_first_then_audio_mp3_last(normal):
    rows = curate(normal)
    kinds = [f.kind for f in rows]
    assert kinds == sorted(kinds, key=lambda k: 0 if k == "video" else 1)
    heights = [f.height for f in rows if f.kind == "video"]
    assert heights == sorted(heights, reverse=True)
    assert rows[-1].ext == "mp3"


def test_progressive_only_video_still_produces_rows():
    rows = curate(load("formats_progressive_only"))
    assert [f.height for f in rows if f.kind == "video"] == [360, 240]
    assert all(not f.needs_merge for f in rows if f.kind == "video")


def test_unknown_size_is_never_fabricated():
    rows = curate(load("formats_no_sizes"))
    video = next(f for f in rows if f.kind == "video")
    assert video.filesize is None
    m4a = next(f for f in rows if f.ext == "m4a")
    assert m4a.filesize == 3300000
    assert m4a.filesize_is_estimate is True


def test_empty_input_yields_no_rows():
    assert curate([]) == []


def test_keys_are_unique(normal):
    keys = [f.key for f in curate(normal)]
    assert len(keys) == len(set(keys))


def test_summarize_raw_shape(normal):
    rows = summarize_raw(normal)
    assert len(rows) == len(normal)
    assert set(rows[0]) == {"format_id", "ext", "resolution", "fps", "vcodec",
                            "acodec", "tbr", "filesize", "protocol", "note"}


def test_plain_https_beats_hls_even_at_a_higher_bitrate():
    # YouTube publishes the same quality twice: a fragmented m3u8 stream with a
    # flattering tbr and no filesize, and a plain https DASH stream with a real
    # size. Picking on bitrate alone loses the size and picks the slower stream.
    rows = curate(load("formats_hls_duplicates"))
    row_720 = next(f for f in rows if f.height == 720)
    assert row_720.selector.startswith("136"), "picked the HLS stream over plain https"
    assert row_720.filesize == 75024681 + 9600000


def test_https_preference_applies_across_codecs_too():
    rows = curate(load("formats_hls_duplicates"))
    row_1080 = next(f for f in rows if f.height == 1080)
    assert row_1080.selector.startswith("248")
    assert row_1080.filesize is not None


def test_original_audio_beats_the_drc_variant():
    # yt-dlp exposes loudness-normalised "-drc" duplicates at the same bitrate.
    # Someone picking "audio only" wants the untouched original.
    rows = curate([
        # The DRC copy really does measure a hair higher on YouTube.
        {"format_id": "140-drc", "ext": "m4a", "vcodec": "none",
         "acodec": "mp4a.40.2", "abr": 129.49, "filesize": 9600000, "protocol": "https"},
        {"format_id": "140", "ext": "m4a", "vcodec": "none",
         "acodec": "mp4a.40.2", "abr": 129.488, "filesize": 9600000, "protocol": "https"},
    ])
    m4a = next(f for f in rows if f.ext == "m4a")
    assert m4a.selector == "140"


def test_mp3_row_is_estimated_from_duration(normal):
    # The file doesn't exist until ffmpeg makes it, but 320 kbps CBR times the
    # duration is accurate to within a percent or two.
    rows = curate(normal, duration=1608)
    mp3 = next(f for f in rows if f.ext == "mp3")
    assert mp3.filesize == 320_000 // 8 * 1608
    assert mp3.filesize_is_estimate is True


def test_mp3_size_stays_unknown_without_a_duration(normal):
    for duration in (None, 0):
        mp3 = next(f for f in curate(normal, duration=duration) if f.ext == "mp3")
        assert mp3.filesize is None
        assert mp3.filesize_is_estimate is False


def test_native_audio_rows_keep_their_real_sizes(normal):
    # Only the MP3 row is estimated; the others report what YouTube says.
    m4a = next(f for f in curate(normal, duration=1608) if f.ext == "m4a")
    assert m4a.filesize == 3400000
    assert m4a.filesize_is_estimate is False


# ---------- progress is measured against the wire, not the result ----------

def test_mp3_progress_is_billed_against_the_source_audio():
    rows = curate(load("formats_normal"), duration=213)
    mp3 = next(r for r in rows if r.key == "a-mp3-320")

    assert mp3.source_filesize, "without this the bar stalls then jumps"
    assert mp3.transfer_size == mp3.source_filesize
    assert mp3.source_filesize < mp3.filesize, "320 kbps is an upscale of the source"


def test_an_ordinary_format_measures_against_its_own_size():
    rows = curate(load("formats_normal"))
    video = next(r for r in rows if r.kind == "video")
    assert video.transfer_size == video.filesize


def test_the_source_size_is_not_sent_to_the_client():
    rows = curate(load("formats_normal"), duration=213)
    public = next(r for r in rows if r.key == "a-mp3-320").to_public_dict()
    assert "source_filesize" not in public
    assert "selector" not in public
