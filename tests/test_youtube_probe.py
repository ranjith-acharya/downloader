import json
from pathlib import Path
import pytest
from core.errors import LiveStreamNotSupportedError, PremiereNotStartedError
from core.providers.youtube import YouTubeProvider

P = YouTubeProvider()
FIXTURES = Path(__file__).parent / "fixtures"


def raw_info(**overrides):
    info = {
        "id": "dQw4w9WgXcQ",
        "title": "Never Gonna Give You Up",
        "uploader": "Rick Astley",
        "duration": 213,
        "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hq.jpg",
        "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "is_live": False,
        "live_status": "not_live",
        "formats": json.loads((FIXTURES / "formats_normal.json").read_text()),
    }
    info.update(overrides)
    return info


def test_build_info_maps_metadata():
    info = P._build_info(raw_info(), ffmpeg_available=True)
    assert info.id == "dQw4w9WgXcQ"
    assert info.title == "Never Gonna Give You Up"
    assert info.uploader == "Rick Astley"
    assert info.duration == 213
    assert info.is_live is False


def test_build_info_curates_and_keeps_raw():
    info = P._build_info(raw_info(), ffmpeg_available=True)
    assert len(info.formats) > 0
    assert len(info.raw_formats) == 8
    assert info.format_by_key("v-1080-30") is not None


def test_live_stream_is_rejected():
    with pytest.raises(LiveStreamNotSupportedError):
        P._build_info(raw_info(is_live=True, live_status="is_live"), ffmpeg_available=True)


def test_upcoming_premiere_is_rejected_with_the_time():
    with pytest.raises(PremiereNotStartedError) as exc:
        P._build_info(
            raw_info(live_status="is_upcoming", release_timestamp=1735689600),
            ffmpeg_available=True,
        )
    assert "2025" in str(exc.value)


def test_post_live_video_warns_about_partial_formats():
    info = P._build_info(raw_info(live_status="post_live"), ffmpeg_available=True)
    assert any("still processing" in w for w in info.warnings)


def test_missing_ffmpeg_produces_a_warning_and_progressive_only():
    info = P._build_info(raw_info(), ffmpeg_available=False)
    assert any("ffmpeg" in w.lower() for w in info.warnings)
    assert all(not f.needs_merge for f in info.formats)


def test_long_video_warns_about_size():
    info = P._build_info(raw_info(duration=36000), ffmpeg_available=True)
    assert any("long video" in w.lower() for w in info.warnings)


def test_no_usable_formats_warns():
    info = P._build_info(raw_info(formats=[]), ffmpeg_available=True)
    assert info.formats == ()
    assert any("no downloadable" in w.lower() for w in info.warnings)


def test_missing_title_falls_back():
    info = P._build_info(raw_info(title=None), ffmpeg_available=True)
    assert info.title == "dQw4w9WgXcQ"


@pytest.mark.network
def test_real_probe_against_a_stable_video():
    info = P.probe("https://www.youtube.com/watch?v=YE7VzlLtp-4")
    assert info.formats
    assert info.duration and info.duration > 0


# ---------------- video details ----------------

def test_details_are_extracted_from_the_payload():
    info = P._build_info(raw_info(
        description="A description.\nWith two lines.",
        tags=["rick astley", "never gonna give you up"],
        categories=["Music"],
        view_count=1600000000,
        like_count=18000000,
        upload_date="20091025",
        channel_url="https://www.youtube.com/@RickAstleyYT",
    ), ffmpeg_available=True)
    assert info.description.startswith("A description.")
    assert info.tags == ("rick astley", "never gonna give you up")
    assert info.categories == ("Music",)
    assert info.view_count == 1600000000
    assert info.like_count == 18000000
    assert info.upload_date == "20091025"


def test_details_absent_from_the_payload_do_not_crash_the_probe():
    info = P._build_info(raw_info(), ffmpeg_available=True)
    assert info.description == ""
    assert info.tags == ()
    assert info.categories == ()
    assert info.view_count is None


def test_tags_are_deduplicated_and_stripped():
    info = P._build_info(raw_info(tags=["  gta ", "GTA", "gta", "", "rockstar"]),
                         ffmpeg_available=True)
    assert info.tags == ("gta", "rockstar")


def test_a_null_description_becomes_an_empty_string():
    info = P._build_info(raw_info(description=None), ffmpeg_available=True)
    assert info.description == ""
