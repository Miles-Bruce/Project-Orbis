from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from orbis.contracts import HarnessPolicy
from orbis.errors import ToolInputError, WorkspaceError
from orbis.tools import ToolContext, ToolTimeout, call_with_timeout, default_registry
from orbis.workspace import Workspace


def _ws(tmp_path: Path, quota: int = 10_000, max_file: int = 5_000) -> Workspace:
    return Workspace(tmp_path / "ws", quota_bytes=quota, max_file_bytes=max_file)


def test_write_then_read_exact_bytes(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    content = "line1\nline2\r\nünïcode ✓\n"
    ws.write_text("dir/sub/out.txt", content)
    data, size = ws.read_bytes("dir/sub/out.txt")
    assert data == content.encode("utf-8")  # no newline translation, even on Windows
    assert size == len(content.encode("utf-8"))


@pytest.mark.parametrize(
    "path", ["../escape.txt", "/etc/passwd", "C:/Windows/x.txt", "a/../../b", "NUL", "a\\b", "x:y"]
)
def test_escape_attempts_are_blocked(tmp_path: Path, path: str) -> None:
    ws = _ws(tmp_path)
    with pytest.raises(WorkspaceError):
        ws.write_text(path, "x")
    with pytest.raises(WorkspaceError):
        ws.read_bytes(path)
    assert not (tmp_path / "escape.txt").exists()


def test_symlink_escape_is_blocked(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    try:
        os.symlink(outside, ws.root / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("creating symlinks is not permitted on this machine")
    with pytest.raises(WorkspaceError, match="symbolic links"):
        ws.read_bytes("link/secret.txt")
    with pytest.raises(WorkspaceError, match="symbolic links"):
        ws.write_text("link/new.txt", "x")
    assert not (outside / "new.txt").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows-only")
def test_junction_escape_is_blocked(tmp_path: Path) -> None:
    import _winapi  # type: ignore[import-not-found,unused-ignore]

    ws = _ws(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    _winapi.CreateJunction(str(outside), str(ws.root / "junction"))
    with pytest.raises(WorkspaceError):
        ws.write_text("junction/new.txt", "x")
    assert not (outside / "new.txt").exists()


def test_file_size_and_quota_limits(tmp_path: Path) -> None:
    ws = _ws(tmp_path, quota=100, max_file=60)
    with pytest.raises(WorkspaceError, match="limit per file"):
        ws.write_text("big.txt", "x" * 61)
    ws.write_text("a.txt", "x" * 60)
    with pytest.raises(WorkspaceError, match="quota"):
        ws.write_text("b.txt", "x" * 50)
    ws.write_text("a.txt", "y" * 60)  # overwriting the same file does not double-count


def test_cannot_write_over_a_directory(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    ws.write_text("d/f.txt", "x")
    with pytest.raises(WorkspaceError, match="directory"):
        ws.write_text("d", "x")


def test_builtin_tools_validate_and_run(tmp_path: Path) -> None:
    registry = default_registry()
    assert registry.names() == ["read_file", "write_file"]
    ctx = ToolContext(workspace=_ws(tmp_path), policy=HarnessPolicy())
    write = registry.get("write_file")
    out = write.run(write.validate({"path": "a.txt", "content": "hi"}), ctx)
    assert "2 bytes" in out.output
    read = registry.get("read_file")
    assert read.run(read.validate({"path": "a.txt"}), ctx).output == "hi"
    with pytest.raises(ToolInputError, match="content"):
        write.validate({"path": "a.txt"})
    with pytest.raises(ToolInputError, match="Extra inputs"):
        write.validate({"path": "a.txt", "content": "x", "mode": "append"})
    with pytest.raises(ToolInputError, match="object"):
        write.validate(["not", "a", "dict"])
    schema = write.input_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"path", "content"}


def test_read_file_truncates_large_files(tmp_path: Path) -> None:
    policy = HarnessPolicy(max_tool_output_chars=100)
    ctx = ToolContext(workspace=_ws(tmp_path), policy=policy)
    ctx.workspace.write_text("big.txt", "z" * 500)
    read = default_registry().get("read_file")
    out = read.run(read.validate({"path": "big.txt"}), ctx)
    assert out.output.startswith("z" * 100)
    assert "truncated" in out.output and out.data["truncated"]


def test_call_with_timeout() -> None:
    assert call_with_timeout(lambda: 42, 1.0) == 42
    with pytest.raises(ToolTimeout):
        call_with_timeout(lambda: time.sleep(2), 0.1)
    with pytest.raises(ZeroDivisionError):
        call_with_timeout(lambda: 1 / 0, 1.0)
