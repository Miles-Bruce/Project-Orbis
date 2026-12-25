"""Checkpoint contents: the conversation, as JSON, and the workspace, as file hashes (used by resume).

A checkpoint is saved by the harness before every model call, after every model reply, and after every
tool call. Only the latest one is kept. The store hashes it and records that hash in a ``checkpoint.saved``
trace event, so a checkpoint edited later no longer matches the hash-chained trace.
"""

from __future__ import annotations

import hashlib
import os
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


def workspace_hashes(root: Path) -> dict[str, str]:
    """``{relative/posix/path: sha256}`` for every file under ``root``. Links are never followed; one is
    recorded as ``"link"`` so that adding or swapping a link still shows up as a change."""
    out: dict[str, str] = {}
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            out[rel] = "link" if path.is_symlink() else file_sha256(path)
        for name in dirs:
            path = Path(dirpath) / name
            if path.is_symlink():
                out[path.relative_to(root).as_posix() + "/"] = "link"
    return out


def same_path(a: str, b: str) -> bool:
    """Workspace-relative paths compared the way this operating system compares file names."""
    return os.path.normcase(a) == os.path.normcase(b)


def changed_files(before: dict[str, str], now: dict[str, str]) -> list[str]:
    return sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))
