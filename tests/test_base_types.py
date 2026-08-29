import pytest
from core.models import FormatOption, MediaInfo, format_duration


def make_fmt(key="v-1080-30", **kw):
    base = dict(key=key, kind="video", label="1080p · MP4 (H.264)", ext="mp4",
                selector="137+bestaudio[ext=m4a]/137+bestaudio")
    base.update(kw)
    return FormatOption(**base)


def test_selector_never_serialised():
    # Security boundary: a client-supplied selector is an injection into
    # yt-dlp's format language.
    public = make_fmt().to_public_dict()
    assert "selector" not in public
    assert public["key"] == "v-1080-30"


def test_public_dict_keeps_display_fields():
    public = make_fmt(filesize=1234, needs_merge=True, note="video only").to_public_dict()
    assert public["filesize"] == 1234
    assert public["needs_merge"] is True
    assert public["note"] == "video only"


def test_format_option_is_immutable():
    with pytest.raises(Exception):
        make_fmt().key = "hacked"


def test_format_by_key():
    a, b = make_fmt("a"), make_fmt("b")
    info = MediaInfo(id="x", title="t", webpage_url="u", formats=(a, b))
    assert info.format_by_key("b") is b
    assert info.format_by_key("nope") is None


def test_media_public_dict_strips_selectors_and_adds_duration_text():
    info = MediaInfo(id="x", title="t", webpage_url="u", duration=213,
                     formats=(make_fmt(),))
    pub = info.to_public_dict()
    assert pub["media"]["duration_text"] == "3:33"
    assert all("selector" not in f for f in pub["formats"])


@pytest.mark.parametrize("secs,text", [
    (None, "—"), (0, "—"), (59, "0:59"), (213, "3:33"),
    (3600, "1:00:00"), (36061, "10:01:01"),
])
def test_format_duration(secs, text):
    assert format_duration(secs) == text


# ---------------- video details ----------------

def make_info(**kw):
    base = dict(id="x", title="t", webpage_url="u")
    base.update(kw)
    return MediaInfo(**base)


def test_details_travel_to_the_client():
    info = make_info(description="Line one\nLine two", tags=("gta", "rockstar"),
                     categories=("Gaming",), view_count=1234567,
                     like_count=98765, upload_date="20260115", channel_url="c")
    media = info.to_public_dict()["media"]
    assert media["description"] == "Line one\nLine two"
    assert media["tags"] == ["gta", "rockstar"]
    assert media["categories"] == ["Gaming"]
    assert media["view_count"] == 1234567
    assert media["upload_date_text"] == "15 Jan 2026"


def test_missing_details_are_empty_not_absent():
    media = make_info().to_public_dict()["media"]
    assert media["description"] == ""
    assert media["tags"] == []
    assert media["categories"] == []
    assert media["view_count"] is None
    assert media["upload_date_text"] is None


@pytest.mark.parametrize("raw,expected", [
    ("20260115", "15 Jan 2026"),
    ("20001231", "31 Dec 2000"),
    (None, None),
    ("", None),
    ("not-a-date", None),
    ("2026011", None),
])
def test_upload_date_is_only_formatted_when_it_parses(raw, expected):
    assert make_info(upload_date=raw).to_public_dict()["media"]["upload_date_text"] == expected
