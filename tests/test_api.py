import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import pytest

from app import create_app
from config import Settings
from core.errors import AuthRequiredError, NetworkError, VideoUnavailableError
from core.formats import curate
from core.models import MediaInfo
from tests.plain_language import offenders

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


class FakeProvider:
    name = "youtube"

    def __init__(self):
        self.raise_on_probe = None
        self.fail_with = None
        self.downloaded = []
        self.temp_dirs = []
        self.block = None
        self.probe_contexts = []

    def matches(self, url):
        return "youtube.com" in url or "youtu.be" in url

    def normalize(self, url):
        from core.providers.youtube import YouTubeProvider
        return YouTubeProvider().normalize(url)

    def probe(self, url, ctx=None, *, ffmpeg_available=True, timeout=45):
        self.probe_contexts.append(ctx)
        if self.raise_on_probe:
            raise self.raise_on_probe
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
        self.temp_dirs.append(ctx.temp_dir)
        if self.fail_with:
            # Real yt-dlp leaves a part-file behind; whether it survives is
            # the whole question these tests are asking.
            (ctx.temp_dir / "download.mp4.part").write_text("half a video")
            raise self.fail_with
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
    assert body["hint"] is None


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
    # Nothing staged means nothing left over — not even the folder itself.
    assert not (tmp_path / "dl" / ".incomplete").exists()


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


class FakeRevealer:
    """Stands in for Explorer, which would otherwise open a real window."""

    def __init__(self):
        self.calls = []

    def __call__(self, path):
        self.calls.append(Path(path))


@pytest.fixture
def revealer():
    return FakeRevealer()


@pytest.fixture
def client(tmp_path, provider, chooser, revealer, monkeypatch):
    # app.py bound this name at import, so patch it there, not in config.
    monkeypatch.setattr("app.save_download_dir", lambda path: None)
    settings = Settings(download_dir=tmp_path / "dl", port=5000)
    app = create_app(settings=settings, provider_override=provider,
                     folder_chooser=chooser, revealer=revealer)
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


# ---------------- showing the finished file ----------------

def test_reveal_opens_the_file_that_was_saved(client, revealer, tmp_path):
    post(client, "/api/probe", {"url": URL})
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    _wait_terminal(client, job_id)

    res = post(client, "/api/reveal", {"job_id": job_id})
    assert res.status_code == 200
    assert revealer.calls == [tmp_path / "dl" / "Never Gonna Give You Up.mp4"]


def test_reveal_refuses_a_job_that_produced_nothing(client, provider, revealer):
    provider.block = threading.Event()
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    res = post(client, "/api/reveal", {"job_id": job_id})
    assert res.status_code == 507 or res.get_json()["error"]["code"] == "STORAGE_ERROR"
    assert revealer.calls == []
    provider.block.set()
    _wait_terminal(client, job_id)


def test_reveal_refuses_an_unknown_job(client, revealer):
    assert post(client, "/api/reveal", {"job_id": "nope"}).status_code >= 400
    assert revealer.calls == []


def test_reveal_refuses_a_file_that_has_since_been_deleted(client, revealer, tmp_path):
    post(client, "/api/probe", {"url": URL})
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    _wait_terminal(client, job_id)
    (tmp_path / "dl" / "Never Gonna Give You Up.mp4").unlink()

    assert post(client, "/api/reveal", {"job_id": job_id}).status_code >= 400
    assert revealer.calls == []


# ---------------- resuming after the connection drops ----------------

def test_a_dropped_connection_keeps_the_part_file_and_offers_a_resume(client, provider,
                                                                     tmp_path):
    provider.fail_with = NetworkError("Couldn't reach YouTube.")
    post(client, "/api/probe", {"url": URL})
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    snap = _wait_terminal(client, job_id)

    assert snap["state"] == "failed"
    assert snap["resumable"] is True
    staged = tmp_path / "dl" / ".incomplete" / snap["resume_key"]
    assert (staged / "download.mp4.part").is_file(), "the partial bytes must survive"


def test_resuming_reuses_the_same_staging_folder(client, provider, tmp_path):
    provider.fail_with = NetworkError("Couldn't reach YouTube.")
    post(client, "/api/probe", {"url": URL})
    first = post(client, "/api/download",
                 {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    key = _wait_terminal(client, first)["resume_key"]

    provider.fail_with = None
    res = post(client, f"/api/jobs/{first}/resume", {})
    assert res.status_code == 202
    second = res.get_json()["job_id"]
    assert second != first

    _wait_terminal(client, second)
    assert provider.temp_dirs[-1].name == key, "resumed into the failed job's folder"
    assert (tmp_path / "dl" / "Never Gonna Give You Up.mp4").is_file()
    assert not (tmp_path / "dl" / ".incomplete").exists()


def test_a_video_that_is_simply_unavailable_is_not_resumable(client, provider, tmp_path):
    provider.fail_with = VideoUnavailableError("This video is unavailable.")
    post(client, "/api/probe", {"url": URL})
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    snap = _wait_terminal(client, job_id)

    assert snap["resumable"] is False
    assert not (tmp_path / "dl" / ".incomplete").exists(), "nothing worth keeping"
    assert post(client, f"/api/jobs/{job_id}/resume", {}).status_code == 409


def test_resuming_an_unknown_job_is_404(client):
    assert post(client, "/api/jobs/nope/resume", {}).status_code == 404


# ---------------- running out of room ----------------

def test_a_download_that_will_not_fit_is_refused_before_it_starts(client, provider,
                                                                 monkeypatch):
    post(client, "/api/probe", {"url": URL})
    monkeypatch.setattr("app.shutil.disk_usage",
                        lambda _p: SimpleNamespace(total=0, used=0, free=1_000_000))

    res = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert res.status_code == 507
    body = res.get_json()["error"]
    assert body["code"] == "DISK_FULL"
    assert "MB" in body["message"], "say how much is needed, not just 'full'"
    assert provider.downloaded == [], "it should never have started"


def test_a_download_that_fits_is_allowed(client, provider, monkeypatch):
    post(client, "/api/probe", {"url": URL})
    monkeypatch.setattr("app.shutil.disk_usage",
                        lambda _p: SimpleNamespace(total=0, used=0, free=500_000_000_000))

    res = post(client, "/api/download", {"url": URL, "format_key": "v-720-30"})
    assert res.status_code == 202
    _wait_terminal(client, res.get_json()["job_id"])


# ---------------- everything the user can be shown ----------------

def test_no_api_error_talks_to_a_developer(client, provider, monkeypatch, tmp_path):
    """Walk the failures a person can actually trigger and read what they'd see."""
    post(client, "/api/probe", {"url": URL})
    provider.block = threading.Event()
    running = post(client, "/api/download",
                   {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]

    responses = [
        post(client, "/api/probe", {"url": "https://vimeo.com/1"}),
        post(client, "/api/probe", {"url": "https://www.youtube.com/@someone"}),
        post(client, "/api/probe", {"url": "not a link at all"}),
        post(client, "/api/download", {"url": URL, "format_key": "v-9999-30"}),
        post(client, "/api/download", {"url": URL, "format_key": "v-720-30"}),
        client.post("/api/folder/browse", json={}),
        post(client, "/api/reveal", {"job_id": "nope"}),
        post(client, f"/api/jobs/{running}/resume", {}),
    ]
    provider.block.set()
    _wait_terminal(client, running)

    monkeypatch.setattr("app.shutil.disk_usage",
                        lambda _p: SimpleNamespace(total=0, used=0, free=1))
    responses.append(post(client, "/api/download", {"url": URL, "format_key": "v-720-30"}))

    bad = []
    for res in responses:
        assert res.status_code >= 400, "these are all meant to fail"
        err = res.get_json()["error"]
        shown = f"{err['message']} {err['hint'] or ''}"
        if offenders(shown):
            bad.append((err["code"], shown, offenders(shown)))
    assert not bad, f"developer-facing API errors: {bad}"


def test_an_unexpected_crash_is_not_reported_as_a_python_exception(client, provider):
    provider.fail_with = ZeroDivisionError("division by zero")
    post(client, "/api/probe", {"url": URL})
    job_id = post(client, "/api/download",
                  {"url": URL, "format_key": "v-720-30"}).get_json()["job_id"]
    snap = _wait_terminal(client, job_id)

    err = snap["error"]
    assert snap["state"] == "failed"
    assert offenders(f"{err['message']} {err['hint'] or ''}") == []
    assert "ZeroDivisionError" not in json.dumps(snap)
