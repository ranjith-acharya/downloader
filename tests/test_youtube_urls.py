import pytest
from core.errors import PlaylistNotSupportedError, UnsupportedUrlError
from core.providers import resolve
from core.providers.youtube import YouTubeProvider

P = YouTubeProvider()
CANON = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "http://youtube.com/watch?v=dQw4w9WgXcQ",
    "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://music.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtu.be/dQw4w9WgXcQ",
    "https://www.youtube.com/shorts/dQw4w9WgXcQ",
    "https://www.youtube.com/embed/dQw4w9WgXcQ",
    "https://www.youtube.com/live/dQw4w9WgXcQ",
    "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
    "www.youtube.com/watch?v=dQw4w9WgXcQ",
    "  https://youtu.be/dQw4w9WgXcQ  ",
    "<https://youtu.be/dQw4w9WgXcQ>",
    '"https://youtu.be/dQw4w9WgXcQ"',
])
def test_all_shapes_normalise_to_canonical(url):
    assert P.normalize(url) == CANON


def test_playlist_parameter_on_a_watch_url_is_ignored():
    # The most common paste in the world: copied from the player mid-playlist.
    assert P.normalize(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabc123&index=4"
    ) == CANON


def test_timestamp_is_ignored():
    assert P.normalize("https://youtu.be/dQw4w9WgXcQ?t=120") == CANON


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/playlist?list=PLabc123",
    "https://www.youtube.com/@SomeChannel",
    "https://www.youtube.com/@SomeChannel/videos",
    "https://www.youtube.com/channel/UCabc123",
    "https://www.youtube.com/c/SomeChannel",
    "https://www.youtube.com/user/SomeUser",
])
def test_playlists_and_channels_are_rejected_specifically(url):
    with pytest.raises(PlaylistNotSupportedError):
        P.normalize(url)


@pytest.mark.parametrize("url", [
    "https://vimeo.com/12345",
    "https://www.instagram.com/reel/abc/",
    "not a url at all",
    "",
    "https://www.youtube.com/watch?v=tooshort",
    "https://www.youtube.com/watch",
    "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
])
def test_bad_input_is_rejected(url):
    with pytest.raises(UnsupportedUrlError):
        P.normalize(url)


def test_absurdly_long_input_is_rejected():
    with pytest.raises(UnsupportedUrlError):
        P.normalize("https://youtu.be/dQw4w9WgXcQ?x=" + "a" * 3000)


def test_matches_is_consistent_with_normalize():
    assert P.matches("https://youtu.be/dQw4w9WgXcQ")
    assert P.matches("https://www.youtube.com/playlist?list=PLabc")  # ours to reject
    assert not P.matches("https://vimeo.com/12345")


def test_resolve_returns_the_youtube_provider():
    assert resolve("https://youtu.be/dQw4w9WgXcQ").name == "youtube"


def test_resolve_names_the_unsupported_host():
    with pytest.raises(UnsupportedUrlError) as exc:
        resolve("https://www.tiktok.com/@someone/video/123")
    assert "tiktok" in str(exc.value).lower()


def test_lookalike_domain_is_not_described_as_youtube():
    # "youtube.com.evil.example" must not produce "Youtube isn't supported".
    with pytest.raises(UnsupportedUrlError) as exc:
        resolve("https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ")
    message = str(exc.value)
    assert "evil.example" in message
    assert not message.lower().startswith("youtube")


@pytest.mark.parametrize("junk", ["hello i am not a url", "", "   ", "12345"])
def test_non_links_say_so_rather_than_naming_a_platform(junk):
    with pytest.raises(UnsupportedUrlError) as exc:
        resolve(junk)
    assert "doesn't look like a link" in str(exc.value)


def test_known_platforms_get_their_proper_name():
    with pytest.raises(UnsupportedUrlError) as exc:
        resolve("https://www.instagram.com/reel/abc/")
    assert "Instagram" in str(exc.value)


def test_schemeless_unsupported_host_still_resolves_a_name():
    with pytest.raises(UnsupportedUrlError) as exc:
        resolve("vimeo.com/12345")
    assert "Vimeo" in str(exc.value)
