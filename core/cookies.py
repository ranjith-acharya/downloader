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
