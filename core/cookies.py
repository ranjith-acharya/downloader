"""Borrowing a YouTube sign-in from the user's browser.

Age-restricted videos and YouTube's bot check both need a signed-in session.
Rather than making the user edit a config file, the app reads cookies from a
browser they nominate — but only when they ask it to, since this hands the
app their YouTube session.
"""
from __future__ import annotations

from core.errors import CookieAccessError

# Chromium-family browsers keep their cookie store locked and encrypted while
# running, which changes the advice we give when reading fails.
_CHROMIUM = ("chrome", "edge", "brave", "opera", "vivaldi", "chromium")
SUPPORTED_BROWSERS = ("firefox", "chrome", "edge", "brave", "opera", "vivaldi", "chromium")

# The order the app tries browsers in on its own. Firefox first because the
# Chromium family locks its cookie store while running, which is most of the
# time — the user is usually browsing in one of them.
SIGN_IN_ORDER = ("firefox", "chrome", "edge", "brave")


def _default_extractor(browser: str):
    from yt_dlp.cookies import extract_cookies_from_browser
    return extract_cookies_from_browser(browser)


def load_browser_cookies(browser: str, extractor=None) -> int:
    """Read cookies from `browser`. Returns how many were found.

    Raises CookieAccessError with language a non-technical user can act on.
    """
    name = (browser or "").strip().lower()
    if name not in SUPPORTED_BROWSERS:
        raise CookieAccessError(
            f"{browser or 'That browser'} isn't one this tool can read cookies from.",
            hint="Supported: " + ", ".join(b.title() for b in SUPPORTED_BROWSERS) + ".",
        )

    try:
        jar = (extractor or _default_extractor)(name)
    except Exception as exc:
        raise CookieAccessError(
            f"Couldn't read your sign-in from {name.title()}.",
            hint=_failure_hint(name),
        ) from exc

    count = len(jar)
    if not count:
        raise CookieAccessError(
            f"{name.title()} had no cookies to read.",
            hint="Open YouTube in that browser, make sure you're signed in, then try again.",
        )
    return count


def _failure_hint(browser: str) -> str:
    if browser in _CHROMIUM:
        return (
            f"{browser.title()} locks its saved sign-ins while it's running. "
            f"Close {browser.title()} completely and try again — or use Firefox, "
            "which doesn't have that restriction."
        )
    return "Make sure the browser is installed and you've signed in to YouTube in it."


def short_reason(browser: str, exc: Exception) -> str:
    """A few accurate words about why one browser was no use.

    The distinction matters: a browser that is merely running can be closed and
    retried, whereas one that isn't installed never will be.
    """
    # load_browser_cookies wraps the real failure with `raise ... from exc`,
    # and the wrapper's own text is deliberately generic. The cause is where
    # the actual reason lives.
    text = str(getattr(exc, "__cause__", None) or exc).lower()
    if "could not find" in text or "not found" in text:
        return "not installed"
    if "could not copy" in text or "permission" in text or "being used" in text:
        return "in use — close it and try again"
    if "no cookies" in text:
        return "no saved sign-in"
    return "couldn't be read"


def summarise_attempts(attempts: list[tuple[str, str]]) -> str:
    """Turn per-browser failures into one sentence a non-technical user can act on."""
    parts = [f"{browser.title()} ({reason})" for browser, reason in attempts]
    tried = "; ".join(parts) if parts else "no browsers"
    locked = [browser.title() for browser, reason in attempts if "in use" in reason]
    advice = (f"Close {locked[0]} completely and try again."
              if locked else
              "Sign in to YouTube in one of these browsers, then try again.")
    return f"Tried to sign in using your browsers — {tried}. {advice}"
