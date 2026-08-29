import json
import threading
import time
from pathlib import Path
import pytest

from app import create_app
from config import Settings
from core.errors import AuthRequiredError
from core.formats import curate
from core.models import MediaInfo

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


class FakeProvider:
    name = "youtube"

    def __init__(self):
        self.raise_on_probe = None
        self.downloaded = []
        self.block = None
        self.probe_contexts = []
        # When set, probe raises AuthRequiredError unless the context carries
        # exactly this browser — the shape of a real age-restricted video.
        self.satisfied_by_browser = None

    def matches(self, url):
        return "youtube.com" in url or "youtu.be" in url

    def normalize(self, url):
        from core.providers.youtube import YouTubeProvider
        return YouTubeProvider().normalize(url)

    def probe(self, url, ctx=None, *, ffmpeg_available=True, timeout=45):
        self.probe_contexts.append(ctx)
        if self.raise_on_probe:
            raise self.raise_on_probe
        if self.satisfied_by_browser is not None:
            supplied = getattr(ctx, "cookies_from_browser", None)
            if supplied != self.satisfied_by_browser:
                from core.errors import AuthRequiredError
                raise AuthRequiredError("This video is age-restricted.")
        raw = json.loads((FIXTURES / "formats_normal.json").read_text())
        return MediaInfo(
            id="dQw4w9WgXcQ", title="Never Gonna Give You Up",
            webpage_url=url, uploader="Rick Astley", duration=213,
            formats=tuple(curate(raw, ffmpeg_available=ffmpeg_available)),
            raw_formats=tuple(raw),
        )

    def download(self, url, fmt, ctx):
        if self.block:
            self.block.wait(timeout=5)
        self.downloaded.append(fmt.key)
        out = ctx.temp_dir / "download.mp4"
        out.write_text("video bytes")
        return out


@pytest.fixture
def provider():
    return FakeProvider()


def post(client, path, payload, **kw):
    return client.post(path, data=json.dumps(payload),
                       content_type="application/json", **kw)


def test_index_renders(client):
    assert client.get("/").status_code == 200


def test_health_reports_versions(client):
    body = client.get("/api/health").get_json()
    assert set(body) >= {"ffmpeg", "yt_dlp_version", "download_dir",
                         "download_dir_writable"}


def test_probe_returns_curated_formats(client):
    body = post(client, "/api/probe", {"url": URL}).get_json()
    assert body["media"]["title"] == "Never Gonna Give You Up"
    assert body["media"]["duration_text"] == "3:33"
    assert len(body["formats"]) > 0
    assert len(body["raw_formats"]) == 8


def test_probe_never_leaks_the_selector(client):
    body = post(client, "/api/probe", {"url": URL}).get_json()
    assert all("selector" not in f for f in body["formats"])
    assert "selector" not in json.dumps(body)


def test_probe_rejects_a_bad_url(client):
    res = post(client, "/api/probe", {"url": "https://vimeo.com/1"})
    assert res.status_code == 400
    assert res.get_json()["error"]["code"] == "UNSUPPORTED_URL"


def test_probe_surfaces_a_typed_provider_error(client, provider):
    provider.raise_on_probe = AuthRequiredError("Age-restricted.")
    res = post(client, "/api/probe", {"url": URL})
    assert res.status_code == 403
    body = res.get_json()["error"]
    assert body["code"] == "AUTH_REQUIRED"
    assert "sign in to youtube" in body["hint"].lower()


def test_probe_requires_json(client):
    assert client.post("/api/probe", data="url=x",
                       content_type="application/x-www-form-urlencoded").status_code == 415


def test_probe_rejects_a_foreign_origin(client):
    res = post(client, "/api/probe", {"url": URL},
               headers={"Origin": "https://evil.example"})
    assert res.status_code == 403


def test_probe_accepts_its_own_origin(client):
    res = post(client, "/api/probe", {"url": URL},
               headers={"Origin": "http://127.0.0.1:5000"})
    assert res.status_code == 200


def test_download_runs_to_completion_and_files_land(client, tmp_path):
    post(client, "/api/probe", {"url": URL})
    res = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert res.status_code == 202
    job_id = res.get_json()["job_id"]
    _wait_terminal(client, job_id)
    snap = client.get(f"/api/jobs/{job_id}").get_json()
    assert snap["state"] == "completed"
    produced = list((tmp_path / "dl").glob("*.mp4"))
    assert len(produced) == 1
    assert produced[0].name == "Never Gonna Give You Up.mp4"
    assert not list((tmp_path / "dl" / ".incomplete").iterdir())


def test_download_with_an_unknown_format_key_is_rejected(client):
    post(client, "/api/probe", {"url": URL})
    res = post(client, "/api/download", {"url": URL, "format_key": "v-9999-30"})
    assert res.status_code == 400


def test_download_reprobes_on_a_cold_cache(client):
    # No probe first: the server must re-probe rather than 400.
    res = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert res.status_code == 202
    _wait_terminal(client, res.get_json()["job_id"])


def test_second_download_conflicts(client, provider):
    provider.block = threading.Event()
    first = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert first.status_code == 202
    second = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert second.status_code == 409
    assert second.get_json()["error"]["code"] == "JOB_CONFLICT"
    provider.block.set()
    _wait_terminal(client, first.get_json()["job_id"])


def test_active_job_endpoint_supports_reattaching(client, provider):
    provider.block = threading.Event()
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    active = client.get("/api/jobs/active")
    assert active.status_code == 200
    assert active.get_json()["id"] == job_id
    provider.block.set()
    _wait_terminal(client, job_id)
    assert client.get("/api/jobs/active").status_code == 204


def test_unknown_job_is_404(client):
    assert client.get("/api/jobs/nope").status_code == 404


def test_cancel_returns_a_state(client, provider):
    provider.block = threading.Event()
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    res = client.delete(f"/api/jobs/{job_id}")
    assert res.status_code in (200, 202)
    assert res.get_json()["state"] in ("cancelling", "cancelled")
    provider.block.set()
    _wait_terminal(client, job_id)


def _wait_terminal(client, job_id, tries=200):
    for _ in range(tries):
        snap = client.get(f"/api/jobs/{job_id}").get_json()
        if snap and snap["state"] in ("completed", "failed", "cancelled"):
            return snap
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} never reached a terminal state")


# ---------------- save location ----------------

class FakeChooser:
    """Stands in for the native folder dialog, which cannot be unit tested."""

    def __init__(self):
        self.returns = None      # Path to return, or None to mean "cancelled"
        self.raises = None
        self.calls = []

    def __call__(self, initial=None):
        self.calls.append(initial)
        if self.raises:
            raise self.raises
        return self.returns


@pytest.fixture
def chooser():
    return FakeChooser()


class FakeCookieLoader:
    def __init__(self):
        self.raises = None
        self.side_effect = None
        self.count = 42
        self.calls = []

    def __call__(self, browser):
        self.calls.append(browser)
        if self.raises:
            raise self.raises
        if self.side_effect:
            return self.side_effect(browser)
        return self.count


@pytest.fixture
def cookie_loader():
    return FakeCookieLoader()


@pytest.fixture
def client(tmp_path, provider, chooser, cookie_loader, monkeypatch):
    # app.py bound these names at import, so patch them there, not in config.
    monkeypatch.setattr("app.save_download_dir", lambda path: None)
    monkeypatch.setattr("app.save_cookie_browser", lambda browser: None)
    settings = Settings(download_dir=tmp_path / "dl", port=5000)
    app = create_app(settings=settings, provider_override=provider,
                     folder_chooser=chooser, cookie_loader=cookie_loader)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_settings_reports_the_current_folder(client, tmp_path):
    body = client.get("/api/settings").get_json()
    assert body["download_dir"] == str(tmp_path / "dl")
    assert "yt_dlp_version" in body


def test_browse_folder_applies_the_chosen_directory(client, tmp_path, chooser):
    target = tmp_path / "picked"
    chooser.returns = target
    body = client.post("/api/folder/browse", json={}).get_json()
    assert body["download_dir"] == str(target)
    assert target.is_dir()
    assert client.get("/api/settings").get_json()["download_dir"] == str(target)


def test_browse_folder_opens_at_the_current_directory(client, tmp_path, chooser):
    chooser.returns = tmp_path / "picked"
    client.post("/api/folder/browse", json={})
    assert chooser.calls == [tmp_path / "dl"]


def test_cancelling_the_dialog_changes_nothing(client, tmp_path, chooser):
    chooser.returns = None
    body = client.post("/api/folder/browse", json={}).get_json()
    assert body["cancelled"] is True
    assert client.get("/api/settings").get_json()["download_dir"] == str(tmp_path / "dl")


def test_post_settings_sets_the_folder(client, tmp_path):
    target = tmp_path / "typed"
    res = client.post("/api/settings", json={"download_dir": str(target)})
    assert res.status_code == 200
    assert client.get("/api/settings").get_json()["download_dir"] == str(target)


def test_post_settings_rejects_an_unusable_path(client, tmp_path):
    blocker = tmp_path / "iamafile"
    blocker.write_text("not a folder")
    res = client.post("/api/settings", json={"download_dir": str(blocker)})
    assert res.status_code == 500
    assert res.get_json()["error"]["code"] == "STORAGE_ERROR"


def test_post_settings_rejects_an_empty_path(client):
    assert client.post("/api/settings", json={"download_dir": "  "}).status_code == 500


def test_folder_cannot_change_while_a_download_runs(client, provider, tmp_path, chooser):
    # Otherwise a job in flight would commit into a folder that moved under it.
    provider.block = threading.Event()
    job = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    chooser.returns = tmp_path / "elsewhere"
    browse = client.post("/api/folder/browse", json={})
    settings = client.post("/api/settings", json={"download_dir": str(tmp_path / "x")})
    assert browse.status_code == 409
    assert settings.status_code == 409
    assert browse.get_json()["error"]["code"] == "JOB_CONFLICT"
    provider.block.set()
    _wait_terminal(client, job.get_json()["job_id"])


def test_downloads_land_in_the_newly_chosen_folder(client, tmp_path, chooser):
    target = tmp_path / "picked"
    chooser.returns = target
    client.post("/api/folder/browse", json={})
    res = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    _wait_terminal(client, res.get_json()["job_id"])
    assert (target / "Never Gonna Give You Up.mp4").exists()
    assert not list((tmp_path / "dl").glob("*.mp4"))


def test_active_job_snapshot_carries_url_and_format_key(client, provider):
    # A reloaded page needs both to rebuild the list and light the right row.
    provider.block = threading.Event()
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    active = client.get("/api/jobs/active").get_json()
    assert active["format_key"] == "v-720-30"
    assert active["url"] == URL
    provider.block.set()
    _wait_terminal(client, job_id)


# ---------------- browser sign-in ----------------

def test_cookies_endpoint_lists_supported_browsers(client):
    body = client.get("/api/cookies").get_json()
    assert body["browser"] is None
    assert "firefox" in body["browsers"] and "chrome" in body["browsers"]


def test_setting_a_browser_reports_how_many_cookies_were_found(client, cookie_loader):
    cookie_loader.count = 137
    body = client.post("/api/cookies", json={"browser": "firefox"}).get_json()
    assert body == {"browser": "firefox", "cookies": 137}
    assert client.get("/api/cookies").get_json()["browser"] == "firefox"


def test_a_browser_that_cannot_be_read_surfaces_plain_language(client, cookie_loader):
    from core.errors import CookieAccessError
    cookie_loader.raises = CookieAccessError("Couldn't read your sign-in from Chrome.",
                                             hint="Close Chrome completely and try again.")
    res = client.post("/api/cookies", json={"browser": "chrome"})
    assert res.status_code == 400
    body = res.get_json()["error"]
    assert body["code"] == "COOKIE_ACCESS"
    assert ".env" not in json.dumps(body)


def test_clearing_the_browser_is_allowed(client):
    client.post("/api/cookies", json={"browser": "firefox"})
    assert client.post("/api/cookies", json={"browser": ""}).get_json()["browser"] is None
    assert client.get("/api/cookies").get_json()["browser"] is None


def test_probe_receives_the_chosen_browser(client, provider):
    # The bug this guards: age restriction is rejected at probe time, so a
    # cookie setting that only reached downloads could never have helped.
    post(client, "/api/probe", {"url": URL})
    assert provider.probe_contexts[-1].cookies_from_browser is None

    client.post("/api/cookies", json={"browser": "firefox"})
    post(client, "/api/probe", {"url": URL})
    assert provider.probe_contexts[-1].cookies_from_browser == "firefox"


def test_choosing_a_browser_drops_the_cached_probe(client, provider):
    post(client, "/api/probe", {"url": URL})
    before = len(provider.probe_contexts)
    client.post("/api/cookies", json={"browser": "firefox"})
    post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    # A cache hit would have skipped the re-probe and reused the signed-out result.
    assert len(provider.probe_contexts) > before


# ---------------- automatic sign-in ----------------

def test_auto_sign_in_finds_a_working_browser_without_being_asked(
        client, provider, cookie_loader):
    provider.satisfied_by_browser = "firefox"
    res = post(client, "/api/probe", {"url": URL})
    assert res.status_code == 200, res.get_json()
    assert cookie_loader.calls[0] == "firefox"
    assert client.get("/api/cookies").get_json()["browser"] == "firefox"


def test_auto_sign_in_skips_browsers_it_cannot_read(client, provider, cookie_loader):
    from core.errors import CookieAccessError
    provider.satisfied_by_browser = "edge"

    def only_edge_readable(browser):
        if browser != "edge":
            raise CookieAccessError(f"{browser} is locked")
        return 12

    cookie_loader.side_effect = only_edge_readable
    assert post(client, "/api/probe", {"url": URL}).status_code == 200
    assert client.get("/api/cookies").get_json()["browser"] == "edge"


def test_a_readable_but_signed_out_browser_is_not_kept(client, provider, cookie_loader):
    # Chrome cookies read fine but aren't signed in to YouTube; the scan must
    # move on rather than leaving a useless source configured.
    provider.satisfied_by_browser = "brave"
    assert post(client, "/api/probe", {"url": URL}).status_code == 200
    assert client.get("/api/cookies").get_json()["browser"] == "brave"


def test_when_no_browser_works_the_message_says_what_was_tried(
        client, provider, cookie_loader):
    from core.errors import CookieAccessError
    provider.satisfied_by_browser = "nonexistent-browser"
    cookie_loader.side_effect = lambda b: (_ for _ in ()).throw(
        CookieAccessError(f"Couldn't read your sign-in from {b.title()}."))

    res = post(client, "/api/probe", {"url": URL})
    assert res.status_code == 403
    err = res.get_json()["error"]
    assert err["code"] == "AUTH_REQUIRED"
    assert "Firefox" in err["hint"] and "Chrome" in err["hint"]
    assert ".env" not in json.dumps(err)


def test_an_existing_sign_in_is_not_second_guessed(client, provider, cookie_loader):
    client.post("/api/cookies", json={"browser": "firefox"})
    cookie_loader.calls.clear()
    provider.satisfied_by_browser = "edge"     # firefox will not satisfy it
    assert post(client, "/api/probe", {"url": URL}).status_code == 403
    assert cookie_loader.calls == [], "must not rescan when a sign-in is already chosen"


def test_a_failed_scan_is_not_repeated_immediately(client, provider, cookie_loader):
    from core.errors import CookieAccessError
    provider.satisfied_by_browser = "nonexistent-browser"
    cookie_loader.side_effect = lambda b: (_ for _ in ()).throw(
        CookieAccessError("nope"))

    post(client, "/api/probe", {"url": URL})
    first = len(cookie_loader.calls)
    post(client, "/api/probe", {"url": URL})
    assert len(cookie_loader.calls) == first, "rescanned every browser again"
