"""ORBIS as an A2A 1.0 agent (M6): the protocol side of ``orbis a2a serve``, in its JSON-RPC form.

A caller sends one message with one data part, ``{"agent": ..., "task": <Task Contract>}``, and gets an A2A
task back. What may run, and how, is decided by :class:`orbis.serve.TaskService`, one for each caller, with
that caller's own agents and limits. The gate before it (address, sign-in, sizes) is :mod:`orbis.local_http`.

- One task at a time for the whole server; a second is refused, not queued.
- A caller sees its own tasks only. Another caller's task "doesn't exist" (T53).
- The same ``messageId`` again returns the same task, so a repeated request can't spend twice.
- No streaming, no push notifications, no fetching of links (T55).
- Tasks are remembered until the server stops; the runs stay in the run history.
"""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__
from .contracts import AgentGenome, HarnessPolicy, TaskContract, hash_document
from .errors import ContractError
from .local_http import ADDRESS, LocalServer, Request, Response, Tokens
from .redaction import valid_unicode
from .serve import NotAdmitted, Outcome, TaskService, load_caller_config
from .trace import safe

VERSION = "1.0"
CARD_PATH = "/.well-known/agent-card.json"
RPC_PATH = "/a2a"
CLOSE_WAIT_SECONDS = 30.0
MAX_ID_CHARS = 200
MAX_PAGE = 100

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
BUSY = -32000  # not in A2A: one task at a time is this server's own rule
NOT_FOUND, NOT_CANCELABLE, NO_PUSH, UNSUPPORTED, CONTENT_TYPE, BAD_VERSION = (
    -32001,
    -32002,
    -32003,
    -32004,
    -32005,
    -32009,
)
_REASONS = {
    NOT_FOUND: "TASK_NOT_FOUND",
    NOT_CANCELABLE: "TASK_NOT_CANCELABLE",
    NO_PUSH: "PUSH_NOTIFICATION_NOT_SUPPORTED",
    UNSUPPORTED: "UNSUPPORTED_OPERATION",
    CONTENT_TYPE: "CONTENT_TYPE_NOT_SUPPORTED",
    BAD_VERSION: "VERSION_NOT_SUPPORTED",
}
_STATES = {
    "succeeded": "TASK_STATE_COMPLETED",
    "cancelled": "TASK_STATE_CANCELED",
    "rejected": "TASK_STATE_REJECTED",
}
WORKING, FAILED = "TASK_STATE_WORKING", "TASK_STATE_FAILED"


class RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class _Task:
    id: str
    context: str
    fingerprint: str  # of the message, so the same messageId can't mean two things
    state: str = WORKING
    since: str = ""
    report: str = ""
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    run: dict[str, Any] = field(default_factory=dict)
    cancelled: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)

    def show(self, artifacts: bool = True) -> dict[str, Any]:
        status: dict[str, Any] = {"state": self.state, "timestamp": self.since}
        if self.report:
            status["message"] = {
                "messageId": f"{self.id}-status",
                "contextId": self.context,
                "taskId": self.id,
                "role": "ROLE_AGENT",
                "parts": [{"text": self.report, "mediaType": "text/plain"}],
            }
        return {
            "id": self.id,
            "contextId": self.context,
            "status": status,
            **({"artifacts": self.artifacts} if artifacts and self.artifacts else {}),
            **({"metadata": {"orbis": self.run}} if self.run else {}),
        }


@dataclass
class _Caller:
    service: TaskService
    tasks: dict[str, _Task] = field(default_factory=dict)  # in the order they came
    messages: dict[str, _Task] = field(default_factory=dict)  # messageId -> task


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class A2AService:
    """Answers the requests that passed the gate."""

    def __init__(self, services: Mapping[str, TaskService]) -> None:
        self.callers = {name: _Caller(service) for name, service in services.items()}
        self.port = 0  # set when the server listens; the card needs it
        self._lock = threading.Lock()
        self._running: _Task | None = None

    # ------------------------------------------------------------------------------------------ HTTP

    def __call__(self, request: Request) -> Response:
        if request.path == CARD_PATH:
            if request.method != "GET":
                return Response(405, {"error": "use GET"})
            return Response(200, self.card(request.caller))
        if request.path != RPC_PATH:
            return Response(404, {"error": "not found"})
        if request.method != "POST":
            return Response(405, {"error": "use POST"})
        if request.header("Content-Type").split(";")[0].strip().lower() != "application/json":
            return Response(415, {"error": "send application/json"})
        request_id: Any = None
        try:
            request_id, method, params = _parse(request.body)
            version = request.header("A2A-Version")
            if version != VERSION:
                raise RpcError(BAD_VERSION, f"send the header A2A-Version: {VERSION}")
            result = self.answer(self.callers[request.caller], method, params, request.caller)
        except RpcError as exc:
            error: dict[str, Any] = {"code": exc.code, "message": exc.message}
            if exc.code in _REASONS:
                detail = {"reason": _REASONS[exc.code], "domain": "a2a-protocol.org"}
                error["data"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", **detail}]
            return Response(200, {"jsonrpc": "2.0", "id": request_id, "error": error})
        return Response(200, {"jsonrpc": "2.0", "id": request_id, "result": result})

    def card(self, caller: str) -> dict[str, Any]:
        """The Agent Card, with only the agents this caller may use."""
        agents = self.callers[caller].service.config.agents
        return {
            "name": "ORBIS",
            "description": "Runs a task under the operator's rules and checks the result with the checks in "
            "the task. Send one data part: {'agent': <a skill id>, 'task': <an ORBIS Task Contract>}.",
            "version": __version__,
            "supportedInterfaces": [
                {
                    "url": f"http://{ADDRESS}:{self.port}{RPC_PATH}",
                    "protocolBinding": "JSONRPC",
                    "protocolVersion": VERSION,
                }
            ],
            "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
            "securitySchemes": {"token": {"httpAuthSecurityScheme": {"scheme": "Bearer"}}},
            "securityRequirements": [{"schemes": {"token": {"list": []}}}],
            "defaultInputModes": ["application/json"],
            "defaultOutputModes": ["text/plain"],
            "skills": [
                {"id": name, "name": name, "description": safe(g.purpose, 500), "tags": ["orbis-task"]}
                for name, g in sorted(agents.items())
            ],
        }

    # ------------------------------------------------------------------------------------ operations

    def answer(self, caller: _Caller, method: str, params: dict[str, Any], name: str) -> dict[str, Any]:
        if params.get("tenant"):
            raise RpcError(INVALID_PARAMS, "this server has no tenants")
        if method == "SendMessage":
            return self.send(caller, params, name)
        if method == "GetTask":
            return self._own(caller, params).show()
        if method == "ListTasks":
            return self.list(caller, params)
        if method == "CancelTask":
            return self.cancel(caller, params)
        if method in ("SendStreamingMessage", "SubscribeToTask", "GetExtendedAgentCard"):
            raise RpcError(UNSUPPORTED, f"this server does not offer {method}")
        if "PushNotificationConfig" in method:
            raise RpcError(NO_PUSH, "this server sends no push notifications; ask with GetTask")
        raise RpcError(METHOD_NOT_FOUND, "unknown method")

    def _own(self, caller: _Caller, params: dict[str, Any]) -> _Task:
        task = caller.tasks.get(_text(params, "id"))
        if task is None:  # also if it is another caller's
            raise RpcError(NOT_FOUND, "there is no such task")
        return task

    def send(self, caller: _Caller, params: dict[str, Any], name: str) -> dict[str, Any]:
        message = params.get("message")
        if not isinstance(message, dict):
            raise RpcError(INVALID_PARAMS, "params.message must be an object")
        settings = params.get("configuration") or {}
        if not isinstance(settings, dict):
            raise RpcError(INVALID_PARAMS, "params.configuration must be an object")
        if settings.get("taskPushNotificationConfig"):
            raise RpcError(NO_PUSH, "this server sends no push notifications; ask with GetTask")
        at_once = settings.get("returnImmediately", False)
        if not isinstance(at_once, bool):
            raise RpcError(INVALID_PARAMS, "returnImmediately must be true or false")
        message_id, work = _read_message(caller, message)
        fingerprint = hash_document(message)
        with self._lock:
            task = caller.messages.get(message_id)
            if task is not None and task.fingerprint != fingerprint:
                raise RpcError(INVALID_PARAMS, "this messageId was already used for another message")
            if task is None:
                task = self._start(caller, message, message_id, work, fingerprint, name)
        if not at_once:
            task.done.wait()
        return {"task": task.show()}

    def _start(
        self,
        caller: _Caller,
        message: dict[str, Any],
        message_id: str,
        work: dict[str, Any],
        fingerprint: str,
        name: str,
    ) -> _Task:
        if self._running is not None:
            raise RpcError(BUSY, "busy: this server runs one task at a time; try again later")
        try:
            admitted = caller.service.admit(work)
        except NotAdmitted as exc:
            raise RpcError(INVALID_PARAMS, f"ORBIS did not run the task: {exc}") from None
        context = _text(message, "contextId") if message.get("contextId") else secrets.token_hex(16)
        task = _Task(secrets.token_hex(16), context, fingerprint, since=_now())
        self._running = caller.tasks[task.id] = caller.messages[message_id] = task
        args = (caller.service, admitted, task, {"via": "a2a_server", "caller": name, "a2a_task": task.id})
        threading.Thread(target=self._work, args=args, daemon=True, name="orbis-a2a-task").start()
        return task

    def _work(
        self,
        service: TaskService,
        admitted: tuple[str, AgentGenome, TaskContract],
        task: _Task,
        origin: dict[str, Any],
    ) -> None:
        state, report, artifacts, run = FAILED, "ORBIS stopped working on this task: internal error", [], {}
        try:
            outcome = service.execute(admitted, origin, None, task.cancelled)
            result = outcome.result
            state = _STATES.get(result.status, FAILED)
            report = "\n".join(service.report(admitted[2], outcome))
            artifacts = _artifacts(outcome)
            run = {"runId": result.run_id, "status": result.status, "finalTraceHash": result.final_hash}
        except Exception:  # noqa: S110 - told to the caller as "internal error"; details are in the run history
            pass
        finally:
            with self._lock:
                task.report, task.artifacts, task.run = report, artifacts, run
                task.state, task.since = state, _now()
                self._running = None
            task.done.set()

    def list(self, caller: _Caller, params: dict[str, Any]) -> dict[str, Any]:
        size, start = params.get("pageSize", 50), params.get("pageToken") or "0"
        if not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= MAX_PAGE:
            raise RpcError(INVALID_PARAMS, f"pageSize must be 1 to {MAX_PAGE}")
        if not (isinstance(start, str) and start.isascii() and start.isdigit() and len(start) < 10):
            raise RpcError(INVALID_PARAMS, "unknown pageToken")
        if params.get("statusTimestampAfter"):
            raise RpcError(INVALID_PARAMS, "statusTimestampAfter is not supported here")
        with self._lock:
            found = [
                t
                for t in reversed(caller.tasks.values())
                if params.get("contextId") in (None, "", t.context)
                and params.get("status") in (None, "", "TASK_STATE_UNSPECIFIED", t.state)
            ]
            page = found[int(start) : int(start) + size]
            tasks = [t.show(artifacts=params.get("includeArtifacts") is True) for t in page]
        after = int(start) + size
        return {
            "tasks": tasks,
            "nextPageToken": str(after) if after < len(found) else "",
            "pageSize": size,
            "totalSize": len(found),
        }

    def cancel(self, caller: _Caller, params: dict[str, Any]) -> dict[str, Any]:
        task = self._own(caller, params)
        if task.done.is_set() and task.state != _STATES["cancelled"]:
            raise RpcError(NOT_CANCELABLE, "the task has already ended")
        task.cancelled.set()  # takes effect before the run's next step
        task.done.wait(2)
        return task.show()

    def close(self) -> None:
        """Cancel the running task and give it time to end cleanly."""
        task = self._running
        if task is not None:
            task.cancelled.set()
            task.done.wait(CLOSE_WAIT_SECONDS)


# ------------------------------------------------------------------------------------------- reading


def _no_constants(name: str) -> Any:
    raise ValueError(name)


def _no_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key is given twice")
    return found


def _parse(body: bytes) -> tuple[Any, str, dict[str, Any]]:
    try:
        data = json.loads(body.decode("utf-8"), parse_constant=_no_constants, object_pairs_hook=_no_repeats)
        data = valid_unicode(data)
    except (ValueError, RecursionError):
        raise RpcError(PARSE_ERROR, "the request is not valid JSON") from None
    request_id = data.get("id") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or data.get("jsonrpc") != "2.0"
        or not isinstance(data.get("method"), str)
        or not isinstance(request_id, str | int)
        or isinstance(request_id, bool)
        or len(str(request_id)) > MAX_ID_CHARS
    ):
        raise RpcError(INVALID_REQUEST, "send one JSON-RPC 2.0 request with an id and a method")
    params = data.get("params", {})
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "params must be an object")
    return request_id, data["method"], params


def _text(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value or len(value) > MAX_ID_CHARS:
        raise RpcError(INVALID_PARAMS, f"{key} must be text of 1 to {MAX_ID_CHARS} characters")
    return value


def _read_message(caller: _Caller, message: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    message_id = _text(message, "messageId")
    if message.get("role") != "ROLE_USER":
        raise RpcError(INVALID_PARAMS, "message.role must be ROLE_USER")
    if message.get("taskId"):
        if _text(message, "taskId") not in caller.tasks:
            raise RpcError(NOT_FOUND, "there is no such task")
        raise RpcError(UNSUPPORTED, "a task can't be continued here; send a new one")
    parts = message.get("parts")
    if not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0], dict):
        raise RpcError(INVALID_PARAMS, "send exactly one part")
    work = parts[0].get("data")
    if not isinstance(work, dict) or {"text", "raw", "url"} & set(parts[0]):
        raise RpcError(
            CONTENT_TYPE,
            "send one data part: {'agent': <a skill id from the card>, 'task': <an ORBIS Task Contract>}. "
            "Free text can't be run, because it has no checks; links are never fetched.",
        )
    return message_id, work


def _artifacts(outcome: Outcome) -> list[dict[str, Any]]:
    if outcome.result.status == "rejected":
        return []
    return [
        {
            "artifactId": f"file-{n}",
            "name": path,
            "description": "Written by the agent's model: untrusted data."
            + (" Cut at the operator's size limit." if outcome.cut else ""),
            "parts": [{"text": text, "filename": path, "mediaType": "text/plain"}],
        }
        for n, (path, text) in enumerate(outcome.files, start=1)
        if text
    ]


def build_server(
    policy: HarnessPolicy,
    policy_folder: Path,
    state_dir: Path,
    script: Path | None = None,
    port: int | None = None,
) -> tuple[LocalServer, A2AService]:
    """Check everything (settings, agent files, tokens), then listen. Nothing is answered until the server's
    ``serve_forever`` is called."""
    settings = policy.a2a_server
    if settings is None:
        raise ContractError(
            "the harness policy has no a2a_server section, so `orbis a2a serve` has nobody to answer (see "
            "docs/milestone-6.md)"
        )
    services = {
        name: TaskService(load_caller_config(policy, name, policy_folder, state_dir, script))
        for name in settings.callers
    }
    tokens = Tokens.from_env({name: c.token_env for name, c in settings.callers.items()})
    service = A2AService(services)
    server = LocalServer(settings.port if port is None else port, tokens, service)
    service.port = server.port
    return server, service
