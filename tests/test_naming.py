from pathlib import Path
import pytest
from core.errors import PathTooLongError
from core.naming import sanitize_stem, fit_stem, unique_path, move_with_retry


@pytest.mark.parametrize("raw,expected", [
    ("Normal Title", "Normal Title"),
    ('bad<>:"/\\|?*chars', "bad---------chars"),
    ("trailing dots...", "trailing dots"),
    ("trailing spaces   ", "trailing spaces"),
    ("multiple   inner   spaces", "multiple inner spaces"),
    ("", "video"),
    ("...", "video"),
    ("   ", "video"),
])
def test_sanitize_basic(raw, expected):
    assert sanitize_stem(raw) == expected


@pytest.mark.parametrize("raw", ["CON", "con", "PRN", "NUL", "COM1", "LPT9", "COM0"])
def test_reserved_names_are_prefixed(raw):
    assert sanitize_stem(raw) == "_" + raw


def test_reserved_name_with_extension_in_title():
    # CON.mp4 is also a reserved device name on Windows.
    assert sanitize_stem("CON.mp4") == "_CON.mp4"


def test_not_reserved_when_merely_prefixed():
    assert sanitize_stem("CONCERT") == "CONCERT"


def test_control_characters_removed():
    assert sanitize_stem("a\x00b\x1fc\x7fd") == "abcd"


def test_bidi_overrides_removed():
    # U+202E can make "exe.mp4" render as "4pm.exe".
    assert sanitize_stem("clip\u202egpj.mp4") == "clipgpj.mp4"


def test_emoji_survives():
    assert sanitize_stem("Best song 🔥 ever") == "Best song 🔥 ever"


def test_fit_stem_leaves_short_names_alone():
    assert fit_stem(Path("D:/dl"), "short", ".mp4") == "short"


def test_fit_stem_truncates_long_names_preserving_extension():
    stem = "x" * 400
    out = fit_stem(Path("D:/dl"), stem, ".mp4", limit=100)
    assert len(str(Path("D:/dl") / (out + ".mp4"))) <= 100
    assert set(out) == {"x"}


def test_fit_stem_strips_trailing_dot_left_by_the_cut():
    stem = "y" * 50 + "." + "y" * 50
    out = fit_stem(Path("D:/dl"), stem, ".mp4", limit=len("D:\\dl") + 1 + 52 + 4)
    assert not out.endswith(".")


def test_fit_stem_raises_when_directory_leaves_no_room():
    with pytest.raises(PathTooLongError):
        fit_stem(Path("D:/" + "d" * 230), "name", ".mp4", limit=240)


def test_unique_path_returns_plain_name_when_free(tmp_path):
    assert unique_path(tmp_path, "clip", ".mp4") == tmp_path / "clip.mp4"


def test_unique_path_increments_on_collision(tmp_path):
    (tmp_path / "clip.mp4").write_text("a")
    (tmp_path / "clip (1).mp4").write_text("a")
    assert unique_path(tmp_path, "clip", ".mp4") == tmp_path / "clip (2).mp4"


def test_move_with_retry_moves(tmp_path):
    src = tmp_path / "src.bin"
    src.write_text("payload")
    dst = tmp_path / "out" / "dst.bin"
    dst.parent.mkdir()
    assert move_with_retry(src, dst) == dst
    assert dst.read_text() == "payload"
    assert not src.exists()


def test_move_with_retry_recovers_from_transient_lock(tmp_path, monkeypatch):
    import core.naming as naming
    src = tmp_path / "src.bin"
    src.write_text("payload")
    dst = tmp_path / "dst.bin"
    calls = {"n": 0}
    real_move = naming.shutil.move

    def flaky(a, b):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("locked by antivirus")
        return real_move(a, b)

    monkeypatch.setattr(naming.shutil, "move", flaky)
    monkeypatch.setattr(naming.time, "sleep", lambda _s: None)
    assert move_with_retry(src, dst) == dst
    assert calls["n"] == 3
