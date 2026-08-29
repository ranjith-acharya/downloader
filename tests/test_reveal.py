import os
import pytest

from core.errors import StorageError
from core.reveal import reveal


@pytest.mark.skipif(os.name != "nt", reason="checks the Windows argument shape")
def test_windows_glues_the_path_to_the_select_switch(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("core.reveal.subprocess.Popen", lambda argv: seen.append(argv))
    target = tmp_path / "video.mp4"

    reveal(target)

    assert seen == [["explorer", f"/select,{target}"]], (
        "explorer opens the wrong folder if /select and the path are separate args"
    )


def test_a_browser_that_refuses_to_launch_becomes_a_storage_error(tmp_path, monkeypatch):
    def boom(_argv):
        raise OSError(2, "No such file or directory")
    monkeypatch.setattr("core.reveal.subprocess.Popen", boom)

    with pytest.raises(StorageError):
        reveal(tmp_path / "video.mp4")
