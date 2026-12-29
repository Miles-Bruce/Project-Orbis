"""Checkpoint contents: the conversation, as JSON, and the workspace, as file hashes (used by resume).

A checkpoint is saved by the harness before every model call, after every model reply, and after every
tool call. Only the latest one is kept. The store hashes it and records that hash in a ``checkpoint.saved``
trace event, so a checkpoint edited later no longer matches the hash-chained trace.
"""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Any

from .models import ToolCall, ToolResult, ToolResultsMessage, UserMessage
from .models.base import AssistantMessage, Message

CHECKPOINT_FORMAT = 1
_CHUNK = 1 << 16


def jsonable(value: Any) -> Any:
    """Plain JSON data from provider objects (pydantic models such as Anthropic content blocks).
    Anything else that is not JSON raises TypeError: a checkpoint is never silently incomplete."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return jsonable(dump(mode="json", exclude_none=True))
    raise TypeError(f"cannot save a {type(value).__name__} in a checkpoint")


def _call(c: ToolCall) -> dict[str, Any]:
    return {"id": c.id, "name": c.name, "arguments": jsonable(c.arguments)}


def result_to_json(r: ToolResult) -> dict[str, Any]:
    return {"call_id": r.call_id, "content": r.content, "is_error": r.is_error}


def result_from_json(d: dict[str, Any]) -> ToolResult:
    return ToolResult(str(d["call_id"]), str(d["content"]), bool(d.get("is_error")))


def message_to_json(m: Message) -> dict[str, Any]:
    if isinstance(m, UserMessage):
        return {"role": "user", "text": m.text}
    if isinstance(m, ToolResultsMessage):
        note = {"note": m.note} if m.note else {}
        return {"role": "tool_results", "results": [result_to_json(r) for r in m.results], **note}
    out: dict[str, Any] = {
        "role": "assistant",
        "text": m.text,
        "tool_calls": [_call(c) for c in m.tool_calls],
    }
    if m.provider_content is not None:
        out["provider_content"] = jsonable(m.provider_content)
    return out


def message_from_json(d: dict[str, Any]) -> Message:
    role = d.get("role")
    if role == "user":
        return UserMessage(str(d["text"]))
    if role == "tool_results":
        return ToolResultsMessage(tuple(result_from_json(r) for r in d["results"]), str(d.get("note", "")))
    if role == "assistant":
        calls = tuple(ToolCall(str(c["id"]), str(c["name"]), c.get("arguments")) for c in d["tool_calls"])
        return AssistantMessage(str(d.get("text", "")), calls, d.get("provider_content"))
    raise ValueError(f"unknown message role in checkpoint: {role!r}")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class WorkspaceHasher:
    """``workspace_hashes()`` with a per-instance cache, for the checkpoint hot path.

    A checkpoint is saved 2+ times per step, and most workspace files do not change
    between checkpoints, so re-reading and re-hashing every file every time makes
    checkpoint cost O(steps x workspace). This remembers each file's hash under its
    identity (device, inode, size, mtime_ns, ctime_ns): any ordinary write, replace
    or ``utime`` changes at least one of those (ctime cannot be set from user space
    on POSIX), so a changed file is re-hashed. The cache is per instance -- one per
    run -- and holds only paths seen in the latest scan. Callers that make a
    security decision (resume refusal, files_unchanged, apply) must use the plain
    ``workspace_hashes()``, which always reads the bytes; a stale checkpoint hash
    then fails closed as a resume refusal, never as a silent pass.
    """

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple[int, int, int, int, int], str]] = {}
        self._lock = threading.Lock()

    def hashes(self, root: Path) -> dict[str, str]:
        out: dict[str, str] = {}
        if not root.is_dir():
            return out
        seen: dict[str, tuple[tuple[int, int, int, int, int], str]] = {}
        with self._lock:
            previous = self._cache

        def digest(path: Path) -> str:
            try:
                before = path.stat()
            except OSError:
                return file_sha256(path)  # let the open raise the real error
            key = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            known = previous.get(str(path))
            if known is not None and known[0] == key:
                seen[str(path)] = known
                return known[1]
            result = file_sha256(path)
            try:
                after = path.stat()
            except OSError:
                return result
            # Only remember the hash if the file stood still while it was read.
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) == key:
                seen[str(path)] = (key, result)
            return result

        def walk(folder: Path, prefix: str) -> None:
            with os.scandir(folder) as entries:
                ordered = sorted(entries, key=lambda e: e.name)
            for entry in ordered:
                rel = prefix + entry.name
                if entry.is_symlink():
                    out[rel + "/" if entry.is_dir(follow_symlinks=True) else rel] = "link"
                elif entry.is_dir(follow_symlinks=False):
                    walk(Path(entry.path), rel + "/")
                else:
                    out[rel] = digest(Path(entry.path))

        walk(root, "")
        with self._lock:
            self._cache = seen  # only paths from this scan; a failed scan keeps the old cache
        return out


def workspace_hashes(root: Path) -> dict[str, str]:
    """``{relative/posix/path: sha256}`` for every file under ``root``, always read fresh.
    Links are never followed; one is recorded as ``"link"`` so that adding or swapping a
    link still shows up as a change."""
    return WorkspaceHasher().hashes(root)


def same_path(a: str, b: str) -> bool:
    """Workspace-relative paths compared the way this operating system compares file names."""
    return os.path.normcase(a) == os.path.normcase(b)


def changed_files(before: dict[str, str], now: dict[str, str]) -> list[str]:
    return sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))
