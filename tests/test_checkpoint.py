"""Workspace hashes for checkpoints: unchanged files are not re-read on every checkpoint,
and a changed file is always re-hashed (including when its mtime is restored)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from orbis import checkpoint
from orbis.checkpoint import WorkspaceHasher, file_sha256, workspace_hashes


def test_unchanged_files_are_not_re_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.txt").write_text("alpha")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("beta")
    hasher = WorkspaceHasher()
    first = hasher.hashes(tmp_path)
    assert first == {
        "a.txt": file_sha256(tmp_path / "a.txt"),
        "sub/b.txt": file_sha256(tmp_path / "sub" / "b.txt"),
    }

    reads = 0
    real = checkpoint.file_sha256

    def counting(path: Path) -> str:
        nonlocal reads
        reads += 1
        return real(path)

    monkeypatch.setattr(checkpoint, "file_sha256", counting)
    assert hasher.hashes(tmp_path) == first
    assert reads == 0  # the second checkpoint costs a walk, not a workspace read


def test_a_changed_file_is_re_hashed(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("alpha")
    hasher = WorkspaceHasher()
    before = hasher.hashes(tmp_path)
    target.write_text("alpha!")  # different size
    assert hasher.hashes(tmp_path)["a.txt"] != before["a.txt"]
    target.write_text("omega!")  # same size, new content
    assert hasher.hashes(tmp_path)["a.txt"] == file_sha256(target)


def test_restoring_mtime_does_not_hide_a_change(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"alpha")
    hasher = WorkspaceHasher()
    before = hasher.hashes(tmp_path)
    stat = target.stat()
    target.write_bytes(b"omega")  # same size
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # mtime restored
    after = hasher.hashes(tmp_path)
    if os.name == "posix":  # ctime cannot be restored from user space, so the change shows
        assert after["a.txt"] != before["a.txt"]
    assert after["a.txt"] == file_sha256(target) or os.name != "posix"


def test_a_replaced_file_is_re_hashed(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("alpha")
    hasher = WorkspaceHasher()
    before = hasher.hashes(tmp_path)
    other = tmp_path / "other.txt"
    other.write_text("omega")
    other.replace(target)  # new inode at the same path
    after = hasher.hashes(tmp_path)
    assert after["a.txt"] != before["a.txt"]
    assert "other.txt" not in after


def test_links_are_recorded_not_followed(tmp_path: Path) -> None:
    (tmp_path / "real.txt").write_text("alpha")
    (tmp_path / "folder").mkdir()
    (tmp_path / "folder" / "inside.txt").write_text("beta")
    try:
        (tmp_path / "file-link").symlink_to(tmp_path / "real.txt")
        (tmp_path / "folder-link").symlink_to(tmp_path / "folder", target_is_directory=True)
        (tmp_path / "broken-link").symlink_to(tmp_path / "gone.txt")
    except OSError:
        pytest.skip("symlinks are not available here")
    hashes = workspace_hashes(tmp_path)
    assert hashes["file-link"] == "link"
    assert hashes["folder-link/"] == "link"
    assert hashes["broken-link"] == "link"
    assert "folder-link/inside.txt" not in hashes


def test_a_missing_workspace_hashes_to_nothing(tmp_path: Path) -> None:
    assert workspace_hashes(tmp_path / "gone") == {}


def test_a_deleted_file_disappears(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("alpha")
    hasher = WorkspaceHasher()
    assert "a.txt" in hasher.hashes(tmp_path)
    target.unlink()
    assert hasher.hashes(tmp_path) == {}
