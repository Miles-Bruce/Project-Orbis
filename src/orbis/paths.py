"""Rules for paths that agents and task files may use.

These checks are purely textual and run *before* the filesystem is touched. The workspace module adds
filesystem checks (symlinks, final resolved location) on top. Both layers must pass.

Accepted paths are relative, use forward slashes, and are portable across Windows, macOS and Linux.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

MAX_PATH_CHARS = 240
MAX_PATH_DEPTH = 16

# Device names Windows treats specially in any folder, with or without an extension.
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_WINDOWS_INVALID_CHARS = frozenset('<>"|?*')


def normalize_relative_path(raw: str) -> str:
    """Return a normalised workspace-relative path, or raise ValueError explaining why it is unsafe."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("path is empty")
    if len(raw) > MAX_PATH_CHARS:
        raise ValueError(f"path is longer than {MAX_PATH_CHARS} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("path contains control characters")
    if any("\ud800" <= ch <= "\udfff" for ch in raw):
        raise ValueError("path is not valid Unicode")
    if "\\" in raw:
        raise ValueError("use forward slashes (/) in paths, not backslashes")
    if raw.startswith("/"):
        raise ValueError("absolute paths are not allowed; use a path relative to the workspace")
    if ":" in raw:
        raise ValueError("':' is not allowed in paths (drive letters and alternate streams)")

    parts = raw.split("/")
    if len(parts) > MAX_PATH_DEPTH:
        raise ValueError(f"path is nested deeper than {MAX_PATH_DEPTH} levels")

    clean: list[str] = []
    for part in parts:
        if part == ".":
            continue
        if part == "":
            raise ValueError("path contains an empty segment ('//' or a trailing '/')")
        if part == "..":
            raise ValueError("'..' is not allowed in paths")
        if part != part.rstrip(" ."):
            raise ValueError(f"path segment {part!r} ends with a dot or space")
        if any(ch in _WINDOWS_INVALID_CHARS for ch in part):
            raise ValueError(f"path segment {part!r} contains a character Windows does not allow")
        if part.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
            raise ValueError(f"path segment {part!r} is a reserved device name on Windows")
        clean.append(part)

    if not clean:
        raise ValueError("path does not name a file")
    return "/".join(clean)


def normalize_write_path(raw: str) -> str:
    """A ``write_paths`` entry: a folder written with a trailing slash ('docs/') or a single file."""
    if isinstance(raw, str) and raw.endswith("/"):
        return normalize_relative_path(raw[:-1]) + "/"
    return normalize_relative_path(raw)


def within_write_paths(rel: str, write_paths: Sequence[str] | None) -> bool:
    """May ``rel`` (a normalised relative path) be written? ``None`` means no restriction. Compared the
    way this operating system compares file names, so 'DOCS/x' counts as inside 'docs/' on Windows."""
    if write_paths is None:
        return True
    target = os.path.normcase(rel)
    for entry in write_paths:
        if entry.endswith("/"):
            if target.startswith(os.path.normcase(entry[:-1]) + os.sep):
                return True
        elif target == os.path.normcase(entry):
            return True
    return False
