import os
import time
import pytest
from core.errors import StorageError
from core.sinks import LocalDiskSink


def test_ensure_writable_creates_the_directory(tmp_path):
    target = tmp_path / "does" / "not" / "exist"
    LocalDiskSink(target).ensure_writable()
    assert target.is_dir()


def test_ensure_writable_raises_on_a_file_in_the_way(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("i am a file")
    with pytest.raises(StorageError):
        LocalDiskSink(blocker).ensure_writable()


def test_temp_dir_is_isolated_per_job(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    a, b = sink.temp_dir_for("job-a"), sink.temp_dir_for("job-b")
    assert a != b and a.is_dir() and b.is_dir()
    assert a.parent.name == ".incomplete"


def test_commit_moves_and_names_the_file(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    temp = sink.temp_dir_for("j1")
    src = temp / "download.mp4"
    src.write_text("data")
    out = sink.commit(src, 'My: Video <Title>')
    assert out.parent == tmp_path
    assert out.name == "My- Video -Title-.mp4"
    assert out.read_text() == "data"


def test_commit_never_leaves_a_partial_in_the_download_dir(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    temp = sink.temp_dir_for("j1")
    (temp / "download.part").write_text("half")
    assert list(tmp_path.glob("*.part")) == []


def test_discard_removes_the_whole_temp_dir(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    temp = sink.temp_dir_for("j1")
    (temp / "download.part").write_text("half")
    sink.discard("j1")
    assert not temp.exists()


def test_sweep_removes_only_stale_temp_dirs(tmp_path):
    sink = LocalDiskSink(tmp_path)
    sink.ensure_writable()
    fresh = sink.temp_dir_for("fresh")
    stale = sink.temp_dir_for("stale")
    old = time.time() - 60 * 60 * 48
    os.utime(stale, (old, old))
    removed = sink.sweep(hours=24)
    assert removed == 1
    assert fresh.exists() and not stale.exists()
