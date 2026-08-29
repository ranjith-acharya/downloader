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


# ---------------- explaining a failed automatic scan ----------------

@pytest.mark.parametrize("message,expected", [
    ("could not find firefox cookies database in ...", "not installed"),
    ("could not find brave cookies database in ...", "not installed"),
    ("Could not copy Chrome cookie database", "in use"),
    ("Permission denied", "in use"),
    ("Firefox had no cookies to read.", "no saved sign-in"),
    ("something else entirely", "couldn't be read"),
])
def test_short_reason_names_the_actual_problem(message, expected):
    from core.cookies import short_reason
    assert expected in short_reason("chrome", Exception(message))


def test_summary_tells_you_to_close_a_browser_that_is_in_use():
    from core.cookies import summarise_attempts
    text = summarise_attempts([("firefox", "not installed"),
                               ("chrome", "in use — close it and try again")])
    assert "Close Chrome" in text
    assert "Firefox (not installed)" in text


def test_summary_falls_back_to_sign_in_advice_when_nothing_is_merely_locked():
    from core.cookies import summarise_attempts
    text = summarise_attempts([("firefox", "not installed"),
                               ("edge", "no saved sign-in")])
    assert "Close" not in text
    assert "Sign in to YouTube" in text


def test_short_reason_reads_through_the_wrapper_to_the_real_cause():
    from core.cookies import short_reason
    from core.errors import CookieAccessError
    try:
        try:
            raise FileNotFoundError("could not find firefox cookies database in ...")
        except FileNotFoundError as original:
            raise CookieAccessError("Couldn't read your sign-in from Firefox.") from original
    except CookieAccessError as wrapped:
        assert short_reason("firefox", wrapped) == "not installed"
