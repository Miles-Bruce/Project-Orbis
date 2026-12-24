"""Per-run workspace folder: the only place file tools may touch (harness layer 1).

Two layers of protection:
1. Textual rules on the path (``orbis.paths``): relative only, no '..', no drive letters, etc.
2. Filesystem rules: no symlinks or junctions anywhere along the path, and the fully resolved location
   must still be inside the workspace.

Known limitation (documented in the threat model): a process running as the same user could swap a
directory for a symlink between the check and the write. M1 tools run in-process and nothing else writes
into the workspace, so this race is not reachable by the agent.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

from .errors import WorkspaceError
from .paths import normalize_relative_path, within_write_paths

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def is_link_like(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(sys.platform == "win32" and attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


class Workspace:
    def __init__(
        self,
        root: str | Path,
        *,
        quota_bytes: int,
        max_file_bytes: int,
        write_paths: Sequence[str] | None = None,
    ) -> None:
        root_path = Path(root)
        root_path.mkdir(parents=True, exist_ok=True)
        self.root = root_path.resolve(strict=True)
        self.quota_bytes = quota_bytes
        self.max_file_bytes = max_file_bytes
        # The task's write_paths: the only folders and files writes may touch (None: anywhere inside).
        self.write_paths = tuple(write_paths) if write_paths is not None else None

    def resolve(self, rel: str) -> Path:
        """Map a workspace-relative path to a real path, or raise WorkspaceError."""
        try:
            norm = normalize_relative_path(rel)
        except ValueError as exc:
            raise WorkspaceError(f"invalid path {rel!r}: {exc}") from None
        target = self.root
        for part in norm.split("/"):
            target = target / part
            if is_link_like(target):
                raise WorkspaceError(f"invalid path {rel!r}: symbolic links are not allowed")
        if not target.resolve(strict=False).is_relative_to(self.root):
            raise WorkspaceError(f"invalid path {rel!r}: it points outside the workspace")
        return target

    def used_bytes(self) -> int:
        total = 0
        for dirpath, _dirs, files in os.walk(self.root, followlinks=False):
            for name in files:
                try:
                    total += os.lstat(os.path.join(dirpath, name)).st_size
                except OSError:
                    continue
        return total

    def read_bytes(self, rel: str, max_bytes: int | None = None) -> tuple[bytes, int]:
        """Return (data, full_size). Data is cut at max_bytes if given."""
        path = self.resolve(rel)
        if not path.is_file():
            raise WorkspaceError(f"file not found: {rel}")
        size = path.stat().st_size
        with open(path, "rb") as fh:
            data = fh.read() if max_bytes is None else fh.read(max_bytes)
        return data, size

    def exists(self, rel: str) -> bool:
        return self.resolve(rel).exists()

    def write_text(self, rel: str, content: str, *, preparing: bool = False) -> int:
        """Write a file. ``preparing`` is for the harness placing a task's input files before the agent
        starts; write_paths limits only what happens after that."""
        return self.write_bytes(rel, content.encode("utf-8"), preparing=preparing)

    def write_bytes(self, rel: str, data: bytes, *, preparing: bool = False, used: int | None = None) -> int:
        """``used``: used_bytes(), if the caller keeps count of it while writing many files."""
        norm = self.relative(rel)
        if not preparing and not within_write_paths(norm, self.write_paths):
            allowed = ", ".join(self.write_paths or ())
            raise WorkspaceError(f"{norm} is outside the paths this task may write ({allowed})")
        if len(data) > self.max_file_bytes:
            raise WorkspaceError(
                f"content is {len(data)} bytes; the limit per file is {self.max_file_bytes} bytes"
            )
        path = self.resolve(rel)
        if path.is_dir():
            raise WorkspaceError(f"{rel} is a directory")
        existing = path.stat().st_size if path.is_file() else 0
        if used is None:
            used = self.used_bytes()
        if used - existing + len(data) > self.quota_bytes:
            raise WorkspaceError(
                f"writing {rel} would exceed the workspace quota of {self.quota_bytes} bytes"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path = self.resolve(rel)  # re-check after creating folders
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags, 0o644)
        with os.fdopen(fd, "wb") as fh:  # binary: exact bytes, no newline translation on Windows
            fh.write(data)
        return len(data)

    def relative(self, rel: str) -> str:
        """The normalised form of a workspace-relative path, or WorkspaceError."""
        try:
            return normalize_relative_path(rel)
        except ValueError as exc:
            raise WorkspaceError(f"invalid path {rel!r}: {exc}") from None

    def copy_in(self, rel: str, source: Path) -> None:
        """Place an exact copy of ``source`` at ``rel`` while the workspace is being prepared (project
        copies). The caller has already checked sizes; write_paths does not apply to preparation."""
        target = self.resolve(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target = self.resolve(rel)  # re-check after creating folders
        shutil.copyfile(source, target, follow_symlinks=False)
