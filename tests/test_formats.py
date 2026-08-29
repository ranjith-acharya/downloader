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
    assert "merged" in (row.note or "")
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
