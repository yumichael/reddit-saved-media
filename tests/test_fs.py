"""Tests for reddit_saved_fs atomic writes, exclusive moves, and creation times."""

import errno
import os
import time

import pytest

import reddit_saved_fs as fs


def test_atomic_write_bytes_and_text(tmp_path):
    target = tmp_path / "state.txt"
    fs.atomic_write(target, "hello\n", mode=0o600)
    assert target.read_text(encoding="utf-8") == "hello\n"
    assert (target.stat().st_mode & 0o777) == 0o600

    fs.atomic_write(target, b"updated", mode=0o640)
    assert target.read_bytes() == b"updated"
    assert (target.stat().st_mode & 0o777) == 0o640


def test_move_exclusive_refuses_overwrite(tmp_path):
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("new", encoding="utf-8")
    dst.write_text("existing", encoding="utf-8")

    with pytest.raises(FileExistsError):
        fs.move_exclusive(src, dst)
    assert src.read_text(encoding="utf-8") == "new"
    assert dst.read_text(encoding="utf-8") == "existing"


def test_move_exclusive_exdev_fallback_preserves_creation_time(tmp_path, monkeypatch):
    src = tmp_path / "src.bin"
    dst_dir = tmp_path / "dest"
    dst_dir.mkdir()
    dst = dst_dir / "moved.bin"
    src.write_bytes(b"payload")
    orig_ts = fs.get_creation_timespec(src)

    # Sleep briefly so a fresh staging file would have a different creation time if not preserved.
    time.sleep(0.05)

    real_rename = fs.rename_exclusive

    def fake_rename(source, destination):
        if source == src:
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), str(destination))
        return real_rename(source, destination)

    monkeypatch.setattr(fs, "rename_exclusive", fake_rename)
    fs.move_exclusive(src, dst)

    assert not src.exists()
    assert dst.read_bytes() == b"payload"
    assert fs.get_creation_timespec(dst) == orig_ts


def test_preserve_creation_time_allows_subsecond_truncation(tmp_path, monkeypatch):
    src = tmp_path / "src.bin"
    dst = tmp_path / "dst.bin"
    src.write_bytes(b"a")
    dst.write_bytes(b"b")

    real_get = fs.get_creation_timespec
    calls = {"n": 0}

    def truncated_get(path):
        sec, nsec = real_get(path)
        calls["n"] += 1
        # Simulate a filesystem returning 1-second truncated birthtime on verification read.
        if path == dst and calls["n"] >= 3:
            return sec, 0
        return sec, nsec

    monkeypatch.setattr(fs, "get_creation_timespec", truncated_get)
    fs.preserve_creation_time(src, dst)
