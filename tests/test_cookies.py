import pytest
from core.cookies import SUPPORTED_BROWSERS, load_browser_cookies
from core.errors import CookieAccessError


class FakeJar(list):
    pass


def test_returns_the_cookie_count_on_success():
    jar = FakeJar(["a", "b", "c"])
    assert load_browser_cookies("firefox", extractor=lambda b: jar) == 3


def test_passes_the_browser_name_through():
    seen = []
    load_browser_cookies("firefox", extractor=lambda b: seen.append(b) or FakeJar(["x"]))
    assert seen == ["firefox"]


def test_unknown_browser_is_rejected_without_calling_the_extractor():
    called = []
    with pytest.raises(CookieAccessError) as exc:
        load_browser_cookies("netscape", extractor=lambda b: called.append(b))
    assert not called
    assert "netscape" in str(exc.value).lower()


def test_empty_jar_is_a_failure_not_a_success():
    with pytest.raises(CookieAccessError) as exc:
        load_browser_cookies("firefox", extractor=lambda b: FakeJar())
    assert "signed in" in (exc.value.hint or "").lower()


def test_chromium_browsers_get_close_it_first_advice():
    def boom(_b):
        raise PermissionError("could not copy Cookies database")
    with pytest.raises(CookieAccessError) as exc:
        load_browser_cookies("chrome", extractor=boom)
    hint = exc.value.hint.lower()
    assert "close" in hint and "firefox" in hint


def test_firefox_failure_does_not_suggest_using_firefox():
    def boom(_b):
        raise OSError("profile locked")
    with pytest.raises(CookieAccessError) as exc:
        load_browser_cookies("firefox", extractor=boom)
    assert "firefox" not in (exc.value.hint or "").lower()


def test_every_supported_browser_is_lowercase_and_unique():
    assert list(SUPPORTED_BROWSERS) == [b.lower() for b in SUPPORTED_BROWSERS]
    assert len(set(SUPPORTED_BROWSERS)) == len(SUPPORTED_BROWSERS)
