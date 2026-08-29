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

    def matches(self, url):
        return "youtube.com" in url or "youtu.be" in url

    def normalize(self, url):
        from core.providers.youtube import YouTubeProvider
        return YouTubeProvider().normalize(url)

    def probe(self, url, ctx=None, *, ffmpeg_available=True, timeout=45):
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
        self.downloaded.append(fmt.key)
        out = ctx.temp_dir / "download.mp4"
        out.write_text("video bytes")
        return out


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def client(tmp_path, provider):
    settings = Settings(download_dir=tmp_path / "dl", port=5000)
    app = create_app(settings=settings, provider_override=provider)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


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
    assert "cookies" in body["hint"].lower()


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
