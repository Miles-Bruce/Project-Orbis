"""ORBIS as an MCP server (M2.5): the protocol side of ``orbis mcp serve``.

Another tool (Claude Code, an IDE, another agent) starts ``orbis mcp serve`` and talks to it over stdio, one
JSON-RPC message per line. This module speaks the protocol; what the one tool does lives in
:mod:`orbis.serve`.

- Protocol 2026-07-28 (``server/discover``, each request carries its version in ``_meta``), and the 2025
  ``initialize`` handshake for older clients.
- The caller is untrusted (T35, T37, T38). Messages are size-capped and parsed strictly; unknown methods get
  standard errors; what a caller says about itself is recorded, labelled unverified, and never trusted.
- One tool call at a time. A second call while one runs is refused, not queued (T36).
- A ``notifications/cancelled`` for the running call cancels its run, and so does the caller closing the
  connection. No answer is sent for a cancelled call.
- Progress updates go out as ``notifications/progress`` when the caller sent a ``progressToken``.
- Only protocol messages are written to the output stream (``orbis mcp serve`` points everything else at
  stderr).

Standard library only.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import IO, Any, Protocol

from . import __version__
from .mcp import LEGACY_VERSIONS, MAX_MESSAGE_BYTES, MODERN_VERSION, UNSUPPORTED_VERSION_CODE
from .redaction import Redactor

SERVER_INFO = {"name": "orbis", "version": __version__}
SUPPORTED_VERSIONS = (MODERN_VERSION, *LEGACY_VERSIONS)
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"
CLOSE_WAIT_SECONDS = 30.0  # after the caller hangs up, how long a cancelled run may take to finish

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

INSTRUCTIONS = (
    "ORBIS runs tasks under an operator's rules. Call run_task_contract with one of the listed agents and a "
    "Task Contract; ORBIS runs it in its own workspace within the operator's limits and checks the result "
    "with the verifiers you wrote."
)

Progress = Callable[[str], None]


class ToolService(Protocol):
    """What the server's one tool does (see :class:`orbis.serve.TaskService`)."""

    def definition(self) -> dict[str, Any]: ...

    def call(
        self,
        arguments: Any,
        *,
        client: dict[str, Any] | None,
        progress: Progress | None,
        cancelled: threading.Event,
    ) -> dict[str, Any]: ...


@dataclass
class _ActiveCall:
    request_id: str | int
    cancelled: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


class _ProtocolError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def tool_result(text: str, *, is_error: bool) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _clip(value: Any, limit: int = 100) -> str | None:
    if not isinstance(value, str | int | float) or isinstance(value, bool):
        return None
    text = "".join(ch if ch.isprintable() else "?" for ch in str(value))
    return text[:limit]


def client_label(info: Any) -> dict[str, Any] | None:
    """The name and version a caller gives itself, cleaned and capped. Unverified (T38)."""
    if not isinstance(info, dict):
        return None
    label = {k: v for k in ("name", "version") if (v := _clip(info.get(k))) is not None}
    return {**label, "verified": False} if label else None


class McpServerSession:
    """One stdio session. ``serve`` returns when the caller closes the input."""

    def __init__(self, service: ToolService, output: IO[bytes]) -> None:
        self.service = service
        self.output = output
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._active: _ActiveCall | None = None
        self.client: dict[str, Any] | None = None

    # ---------------------------------------------------------------------------------- writing

    def _write(self, message: dict[str, Any]) -> None:
        try:
            data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        except UnicodeEncodeError:  # half a character, for example in the caller's own id: send it as \\udXXX
            data = json.dumps(message, separators=(",", ":")).encode("ascii") + b"\n"
        with self._write_lock:
            try:
                self.output.write(data)
                self.output.flush()
            except (OSError, ValueError):
                pass  # the caller has gone; the reading loop ends on its own

    def _reply(self, rid: str | int | None, result: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "id": rid, "result": result})

    def _error(self, rid: str | int | None, code: int, message: str, data: Any = None) -> None:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        self._write({"jsonrpc": "2.0", "id": rid, "error": error})

    # ---------------------------------------------------------------------------------- reading

    def serve(self, source: IO[bytes]) -> None:
        while True:
            line = source.readline(MAX_MESSAGE_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_MESSAGE_BYTES and not line.endswith(b"\n"):
                while (rest := source.readline(MAX_MESSAGE_BYTES + 1)) and not rest.endswith(b"\n"):
                    pass  # skip the rest of an over-long message
                self._error(None, INVALID_REQUEST, f"message larger than {MAX_MESSAGE_BYTES} bytes")
                if not rest:
                    break
                continue
            if line.strip():
                self.handle_line(line)
        self._caller_gone()

    def handle_line(self, line: bytes) -> None:
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._error(None, PARSE_ERROR, "not a JSON-RPC message (invalid JSON or not UTF-8)")
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self._error(None, INVALID_REQUEST, "expected one JSON-RPC 2.0 object per line")
            return
        method = message.get("method")
        if method is None:
            return  # a response; this server never sends requests, so there is nothing to match
        rid = message.get("id")
        if "id" not in message:
            self._notification(method, message.get("params"))
            return
        if not isinstance(rid, str | int) or isinstance(rid, bool) or not isinstance(method, str):
            self._error(None, INVALID_REQUEST, "a request needs a string or integer id and a method name")
            return
        try:
            self._request(rid, method, message.get("params", {}))
        except _ProtocolError as exc:
            self._error(rid, exc.code, exc.message, exc.data)

    # ---------------------------------------------------------------------------------- handlers

    def _notification(self, method: Any, params: Any) -> None:
        if method != "notifications/cancelled" or not isinstance(params, dict):
            return  # notifications/initialized and anything else need nothing
        with self._state_lock:
            active = self._active
        if active is not None and params.get("requestId") == active.request_id:
            active.cancelled.set()

    def _request(self, rid: str | int, method: str, params: Any) -> None:
        if not isinstance(params, dict):
            raise _ProtocolError(INVALID_PARAMS, "params must be an object")
        raw_meta = params.get("_meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        version = meta.get(VERSION_KEY)
        modern = version is not None
        if modern:
            if version not in SUPPORTED_VERSIONS:
                raise _ProtocolError(
                    UNSUPPORTED_VERSION_CODE,
                    f"unsupported protocol version {_clip(version, 40)!r}",
                    {"supported": list(SUPPORTED_VERSIONS)},
                )
            label = client_label(meta.get(CLIENT_INFO_KEY))
            if label is not None:
                self.client = label
        if method == "server/discover":
            self._reply(
                rid,
                {
                    "supportedVersions": list(SUPPORTED_VERSIONS),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS,
                },
            )
        elif method == "initialize":
            requested = params.get("protocolVersion")
            self.client = client_label(params.get("clientInfo")) or self.client
            self._reply(
                rid,
                {
                    "protocolVersion": requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS,
                },
            )
        elif method == "ping":
            self._reply(rid, {})
        elif method == "tools/list":
            result: dict[str, Any] = {"tools": [self.service.definition()]}
            self._reply(rid, {**result, "resultType": "complete"} if modern else result)
        elif method == "tools/call":
            self._tools_call(rid, params, meta, modern)
        else:
            raise _ProtocolError(METHOD_NOT_FOUND, f"method not found: {_clip(method, 60)}")

    def _tools_call(self, rid: str | int, params: dict[str, Any], meta: dict[str, Any], modern: bool) -> None:
        name = params.get("name")
        if name != self.service.definition()["name"]:
            raise _ProtocolError(INVALID_PARAMS, f"unknown tool: {_clip(name, 64)}")
        extra = {"resultType": "complete"} if modern else {}
        with self._state_lock:
            if self._active is not None:
                busy = (
                    "ORBIS is already running a task for this session; wait for it to finish and try again."
                )
                self._reply(rid, {**tool_result(busy, is_error=True), **extra})
                return
            active = self._active = _ActiveCall(rid)
        token = meta.get("progressToken")
        progress = self._progress_sender(token) if isinstance(token, str | int) else None

        def work() -> None:
            try:
                result = self.service.call(
                    params.get("arguments"), client=self.client, progress=progress, cancelled=active.cancelled
                )
            except Exception as exc:  # a bug must not kill the session; the caller gets a clear error
                message = Redactor().text(f"{type(exc).__name__}: {exc}")
                result = tool_result(f"ORBIS failed internally: {message}", is_error=True)
            with self._state_lock:
                self._active = None
            if not active.cancelled.is_set():
                self._reply(rid, {**result, **extra})

        active.thread = threading.Thread(target=work, name=f"orbis-mcp-call-{rid}", daemon=True)
        active.thread.start()

    def _progress_sender(self, token: str | int) -> Progress:
        count = 0

        def send(message: str) -> None:
            nonlocal count
            count += 1
            params = {"progressToken": token, "progress": count, "message": message[:200]}
            self._write({"jsonrpc": "2.0", "method": "notifications/progress", "params": params})

        return send

    def _caller_gone(self) -> None:
        """The caller closed the connection: cancel a running call and give its run time to record it."""
        with self._state_lock:
            active = self._active
        if active is not None:
            active.cancelled.set()
            if active.thread is not None:
                active.thread.join(CLOSE_WAIT_SECONDS)
