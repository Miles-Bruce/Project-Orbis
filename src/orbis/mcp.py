"""MCP client (M2 step 3): tools from local MCP servers, used under ORBIS's rules.

What ORBIS enforces:

- Servers are declared only in the operator policy (program, arguments, environment). A task or agent file
  can never start a program.
- Only tools the operator approved by name *and* fingerprint exist for agents. The fingerprint ("pin") is a
  hash of the tool's name, description and input schema. If the server changes any of them, the run is
  refused until the operator re-approves the tool (T28).
- Risk is set by the operator (default ``sensitive``). What a server says about its own tools, such as a
  ``readOnlyHint`` annotation, is untrusted and ignored.
- Descriptions and results are untrusted data: size-capped, labelled for the model, redacted in the trace.
- Servers get a minimal environment: basic system variables plus what the policy lists. Your API keys are
  not passed unless the policy names them.

What ORBIS cannot enforce: what the server program does internally. It runs with your permissions (T27).

Transport: stdio only, one JSON-RPC message per line. Protocol: 2026-07-28, where every request carries its
version in ``_meta``, with a fallback to the 2025 ``initialize`` handshake for older servers. Standard
library only.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import IO, Any

from jsonschema import Draft202012Validator
from jsonschema.validators import validator_for
from pydantic import BaseModel

from . import __version__
from .contracts import HarnessPolicy, McpServer, hash_document, mcp_tool_name, split_mcp_tool_name
from .errors import McpError, PolicyViolation, ReplayDiverged, ToolInputError
from .models.recording import first_difference
from .tools import Tool, ToolContext, ToolOutcome, ToolRegistry, ToolTimeout

MODERN_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
UNSUPPORTED_VERSION_CODE = -32022
MAX_MESSAGE_BYTES = 4_000_000  # one JSON-RPC message (one line) from a server
MAX_DESCRIPTION_CHARS = 2_000  # what the model sees of a tool description
MAX_SCHEMA_BYTES = 50_000
MAX_ARGUMENT_BYTES = 100_000
MAX_TOOL_PAGES = 50
PROBE_TIMEOUT_SECONDS = 5.0
SHUTDOWN_GRACE_SECONDS = 2.0
CLIENT_INFO = {"name": "orbis", "version": __version__}

# Passed to every server so programs can start at all. Nothing else from your environment is passed unless
# the policy lists it in pass_env.
_BASE_ENV_WINDOWS = (
    "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
)  # fmt: skip
_BASE_ENV_POSIX = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")


class McpRpcError(McpError):
    """The server answered a request with a JSON-RPC error."""

    def __init__(self, code: Any, message: str, data: Any = None) -> None:
        super().__init__(f"server error {code}: {message}")
        self.code = code
        self.rpc_message = message
        self.data = data


class _Timeout(McpError):
    def __init__(self, message: str, *, seconds: float) -> None:
        super().__init__(message)
        self.seconds = seconds


class _Closed(McpError):
    pass


# ------------------------------------------------------------------------------------- fingerprints


def tool_pin(definition: dict[str, Any]) -> str:
    """The fingerprint the operator approves: name, description and input schema."""
    return "sha256:" + hash_document(
        {
            "name": definition.get("name"),
            "description": definition.get("description") or "",
            "inputSchema": definition.get("inputSchema"),
        }
    )


# --------------------------------------------------------------------------------------- environment


def server_environment(spec: McpServer) -> dict[str, str]:
    base = _BASE_ENV_WINDOWS if sys.platform == "win32" else _BASE_ENV_POSIX
    env = {k: os.environ[k] for k in base if k in os.environ}
    env.update({k: os.environ[k] for k in spec.pass_env if k in os.environ})
    env.update(spec.env)
    return env


def server_command(spec: McpServer) -> list[str]:
    program = sys.executable if spec.command[0] == "{python}" else spec.command[0]
    found = shutil.which(program)
    if found is None and not Path(program).is_file():
        raise McpError(f"cannot find the program {program!r}")
    return [found or program, *spec.command[1:]]


# -------------------------------------------------------------------------------------- connection


class McpConnection:
    """One running MCP server, spoken to over its stdin and stdout."""

    def __init__(self, name: str, spec: McpServer) -> None:
        self.name = name
        self.spec = spec
        self.protocol: str | None = None
        self.server_info: Any = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._waiting: dict[int, tuple[threading.Event, list[dict[str, Any]]]] = {}
        self._failure: str | None = None
        self._stderr: deque[str] = deque(maxlen=20)
        self._modern = False

    # ---- process

    def _spawn(self) -> None:
        cmd = server_command(self.spec)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        try:
            # The command comes only from the operator policy, never from a task, agent or model.
            self._proc = subprocess.Popen(  # noqa: S603
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=server_environment(self.spec),
                cwd=self.spec.cwd,
                creationflags=flags,
            )
        except OSError as exc:
            raise McpError(f"could not start MCP server {self.name!r}: {exc.strerror or exc}") from None
        self._failure = None
        proc = self._proc
        assert proc.stdout is not None and proc.stderr is not None
        threading.Thread(target=self._read_stdout, args=(proc, proc.stdout), daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(proc.stderr,), daemon=True).start()

    def _read_stderr(self, stream: IO[bytes]) -> None:
        # Servers may log to stderr; it is kept (briefly) only to explain failures.
        for raw in iter(stream.readline, b""):
            self._stderr.append(raw.decode("utf-8", "replace").rstrip()[:500])

    def _read_stdout(self, proc: subprocess.Popen[bytes], stream: IO[bytes]) -> None:
        while True:
            line = stream.readline(MAX_MESSAGE_BYTES + 1)
            if not line:
                code = proc.poll()
                self._fail(f"the server exited{f' (exit code {code})' if code is not None else ''}", proc)
                return
            if len(line) > MAX_MESSAGE_BYTES and not line.endswith(b"\n"):
                self._fail(f"the server sent a message larger than {MAX_MESSAGE_BYTES} bytes", proc)
                return
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                text = line.decode("utf-8", "replace").strip()[:120]
                self._fail(f"the server wrote something that is not an MCP message to stdout: {text!r}", proc)
                return
            if isinstance(message, dict):
                self._dispatch(message)

    def _dispatch(self, message: dict[str, Any]) -> None:
        if "method" in message:
            if "id" in message:  # a request from an older server; ORBIS offers nothing but ping
                if message["method"] == "ping":
                    self._send({"jsonrpc": "2.0", "id": message["id"], "result": {}})
                else:
                    error = {"code": -32601, "message": "ORBIS does not support this request"}
                    self._send({"jsonrpc": "2.0", "id": message["id"], "error": error})
            return  # notifications are ignored
        rid = message.get("id")
        waiter = self._waiting.get(rid) if isinstance(rid, int) else None
        if waiter is not None:
            waiter[1].append(message)
            waiter[0].set()

    def _fail(self, reason: str, proc: subprocess.Popen[bytes] | None = None) -> None:
        if proc is not None and proc is not self._proc:
            return  # a reader of an earlier, already replaced process
        if self._failure is None:
            self._failure = reason
        for event, _ in list(self._waiting.values()):
            event.set()

    def _send(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise _Closed("the server is not running")
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        with self._lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (OSError, ValueError):
                raise _Closed(self._failure or "the server closed its input") from None

    def _describe_failure(self, reason: str) -> str:
        tail = " | ".join(line for line in self._stderr if line)[-600:]
        return f"MCP server {self.name!r}: {reason}" + (f" (server log: {tail})" if tail else "")

    # ---- requests

    def _meta(self) -> dict[str, Any]:
        return {
            "io.modelcontextprotocol/protocolVersion": MODERN_VERSION,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": CLIENT_INFO,
        }

    def request(self, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        if self._failure is not None:
            raise _Closed(self._describe_failure(self._failure))
        with self._lock:
            self._next_id += 1
            rid = self._next_id
        body = dict(params)
        if self._modern:
            body["_meta"] = self._meta()
        event = threading.Event()
        slot: list[dict[str, Any]] = []
        self._waiting[rid] = (event, slot)
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": body})
            if not event.wait(max(timeout, 0.0)):
                with contextlib.suppress(McpError):
                    cancel = {"requestId": rid, "reason": "timed out"}
                    self.notify("notifications/cancelled", cancel)
                raise _Timeout(
                    self._describe_failure(f"no answer to {method} within {timeout:.1f}s"), seconds=timeout
                )
        finally:
            self._waiting.pop(rid, None)
        if not slot:
            raise _Closed(self._describe_failure(self._failure or "the connection was lost"))
        reply = slot[0]
        if "error" in reply:
            err = reply["error"] if isinstance(reply["error"], dict) else {}
            raise McpRpcError(err.get("code"), str(err.get("message", ""))[:300], err.get("data"))
        result = reply.get("result")
        if not isinstance(result, dict):
            raise McpError(self._describe_failure(f"invalid answer to {method}"))
        result_type = result.get("resultType")
        if result_type not in (None, "complete"):
            raise McpError(
                f"MCP server {self.name!r} asked for more input ({str(result_type)[:40]}), "
                "which ORBIS does not support"
            )
        return result

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._send(message)

    # ---- lifecycle

    def start(self) -> None:
        """Start the server and agree a protocol version."""
        timeout = self.spec.startup_timeout_seconds
        mode = self.spec.protocol
        self._spawn()
        if mode in ("auto", MODERN_VERSION):
            self._modern = True
            try:
                result = self.request(
                    "server/discover", {}, timeout if mode != "auto" else min(PROBE_TIMEOUT_SECONDS, timeout)
                )
            except McpRpcError as exc:
                if exc.code == UNSUPPORTED_VERSION_CODE or mode != "auto":
                    self.close()
                    supported = exc.data.get("supported") if isinstance(exc.data, dict) else None
                    raise McpError(
                        f"MCP server {self.name!r} does not support protocol {MODERN_VERSION}"
                        + (f" (it supports {supported})" if supported else "")
                    ) from None
            except McpError:
                if mode != "auto":
                    self.close()
                    raise
            else:
                versions = result.get("supportedVersions")
                if isinstance(versions, list) and MODERN_VERSION not in versions:
                    self.close()
                    raise McpError(f"MCP server {self.name!r} supports {versions[:5]}, not {MODERN_VERSION}")
                self.protocol = MODERN_VERSION
                self.server_info = result.get("serverInfo")
                return
        # An older server: the 2025 handshake. If the probe made it exit, start it again.
        self._modern = False
        if self._failure is not None or (self._proc is not None and self._proc.poll() is not None):
            self.close()
            self._spawn()
        try:
            result = self.request(
                "initialize",
                {"protocolVersion": LEGACY_VERSIONS[0], "capabilities": {}, "clientInfo": CLIENT_INFO},
                timeout,
            )
            version = result.get("protocolVersion")
            if version not in LEGACY_VERSIONS:
                raise McpError(f"MCP server {self.name!r} answered with unsupported protocol {version!r}")
            self.protocol = str(version)
            self.server_info = result.get("serverInfo")
            self.notify("notifications/initialized")
        except McpError:
            self.close()
            raise

    def list_tools(self, timeout: float) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: Any = None
        for _ in range(MAX_TOOL_PAGES):
            result = self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            page = result.get("tools")
            if not isinstance(page, list):
                raise McpError(f"MCP server {self.name!r} sent an invalid tool list")
            tools += [t for t in page if isinstance(t, dict) and isinstance(t.get("name"), str)]
            cursor = result.get("nextCursor")
            if not cursor:
                return tools
        raise McpError(f"MCP server {self.name!r} sent more than {MAX_TOOL_PAGES} pages of tools")

    def call_tool(self, tool: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]:
        return self.request("tools/call", {"name": tool, "arguments": arguments}, timeout)

    def close(self) -> None:
        """Close the server's input, give it a moment to exit, then stop it."""
        proc, self._proc = self._proc, None
        if proc is None:
            return
        with contextlib.suppress(OSError, ValueError):
            if proc.stdin is not None:
                proc.stdin.close()
        try:
            proc.wait(SHUTDOWN_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(SHUTDOWN_GRACE_SECONDS)
        self._fail("the connection was closed")
        for stream in (proc.stdout, proc.stderr):
            with contextlib.suppress(OSError, ValueError):
                if stream is not None:
                    stream.close()


# ------------------------------------------------------------------------------------------ results


def render_result(result: dict[str, Any]) -> tuple[str, bool]:
    """Text for the model from a tools/call result, and whether the tool reported an error."""
    parts: list[str] = []
    content = result.get("content")
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            parts.append(str(block.get("text", "")))
        elif kind in ("image", "audio"):
            parts.append(f"[{kind} omitted ({str(block.get('mimeType', 'unknown type'))[:60]})]")
        elif kind == "resource_link":
            parts.append(f"[resource link: {str(block.get('uri', ''))[:300]}]")
        elif kind == "resource":
            res = block.get("resource") if isinstance(block.get("resource"), dict) else {}
            text = res.get("text") if isinstance(res, dict) else None
            uri = str(res.get("uri", ""))[:300] if isinstance(res, dict) else ""
            parts.append(str(text) if isinstance(text, str) else f"[embedded resource omitted: {uri}]")
        else:
            parts.append(f"[unsupported content type {str(kind)[:40]!r} omitted]")
    if not parts and "structuredContent" in result:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(parts), result.get("isError") is True


def compile_schema(schema: Any) -> Any:
    """A jsonschema validator for a tool's input schema (dialect from its $schema, else 2020-12, as MCP
    specifies). Raises ValueError if the schema itself is invalid. Remote $refs are never fetched: the
    validator has no retrieval set up, so such a reference fails as unresolvable."""
    if not isinstance(schema, dict) or len(json.dumps(schema)) > MAX_SCHEMA_BYTES:
        raise ValueError("the input schema is not an object or is too large")
    try:
        cls = validator_for(schema, default=Draft202012Validator)
        cls.check_schema(schema)
        return cls(schema)
    except Exception as exc:
        raise ValueError(f"the input schema is invalid: {str(exc).splitlines()[0][:200]}") from None


def check_arguments(validator: Any, arguments: Any) -> list[str]:
    """Every way the arguments break the tool's input schema (full JSON Schema validation)."""
    try:
        errors = sorted(validator.iter_errors(arguments), key=lambda e: [str(p) for p in e.absolute_path])
    except Exception:  # for example a $ref to a remote schema, which is never fetched
        return ["the tool's schema could not be applied (remote schemas are never fetched)"]
    problems = []
    for err in errors[:10]:
        where = ".".join(str(p) for p in err.absolute_path) or "arguments"
        problems.append(f"{where}: {err.message[:200]}")
    return problems


# --------------------------------------------------------------------------------------------- tools


class _NoInput(BaseModel):
    pass


class McpTool(Tool):
    """An operator-approved tool on an MCP server. Its live (or recorded) definition is checked against the
    approved pin when a run connects; until then only the name, risk and timeout from the policy are known."""

    Input = _NoInput  # unused: arguments are checked against the server's own schema
    manages_own_timeout = True

    def __init__(self, server: str, tool: str, policy: HarnessPolicy) -> None:
        approval = policy.mcp_servers[server].tools[tool]
        self.server = server
        self.tool = tool
        self.pin = approval.pin
        self.name = mcp_tool_name(server, tool)
        self.description = f"Tool {tool!r} on MCP server {server!r}"
        self.risk = approval.risk
        self.timeout_seconds = approval.timeout_seconds
        self.schema: dict[str, Any] = {"type": "object"}
        self.validator: Any = compile_schema(self.schema)

    def input_schema(self) -> dict[str, Any]:
        return self.schema

    def validate(self, arguments: Any) -> Any:
        if not isinstance(arguments, dict):
            raise ToolInputError(f"{self.name}: arguments must be an object")
        size = len(json.dumps(arguments, ensure_ascii=False).encode("utf-8"))
        if size > MAX_ARGUMENT_BYTES:
            raise ToolInputError(f"{self.name}: arguments are larger than {MAX_ARGUMENT_BYTES} bytes")
        problems = check_arguments(self.validator, arguments)
        if problems:
            raise ToolInputError(f"{self.name}: invalid arguments: {'; '.join(problems)}")
        return arguments

    def run(self, args: Any, ctx: ToolContext) -> ToolOutcome:
        backend = ctx.mcp
        if not isinstance(backend, McpBackend):
            raise McpError("MCP servers are not connected for this run")
        timeout = self.timeout_seconds
        if ctx.deadline is not None:
            timeout = max(min(timeout, ctx.deadline - time.monotonic()), 0.0)
        data: dict[str, Any] = {"server": self.server, "tool": self.tool}
        try:
            result = backend.call(self.server, self.tool, args, timeout)
        except _Timeout as exc:
            raise ToolTimeout(f"the MCP tool did not answer within {exc.seconds:.1f}s") from None
        except McpRpcError as exc:
            return ToolOutcome(
                output=f"The MCP server refused the call: {exc}",
                summary=str(exc),
                data={**data, "error_code": exc.code},
                is_error=True,
            )
        except McpError as exc:
            # The details (which may include the server's own log) go to the trace, not to the model.
            return ToolOutcome(
                output="The MCP server is not available: it stopped or broke the protocol.",
                summary=str(exc),
                data=data,
                is_error=True,
            )
        text, is_error = render_result(result)
        limit = ctx.policy.max_tool_output_chars
        size = len(text)
        if size > limit:  # leave room for the note within the harness's own cap
            keep = max(limit - 100, 0)
            text = text[:keep] + f"\n[truncated: showing the first {keep} of {size} characters]"
        verb = "reported an error" if is_error else "returned"
        return ToolOutcome(
            output=text,
            summary=f"{verb} {size} characters",
            data={**data, "chars": size, "is_error": is_error},
            is_error=is_error,
        )


def with_mcp_tools(registry: ToolRegistry, policy: HarnessPolicy) -> ToolRegistry:
    """A new registry: the given tools plus every operator-approved MCP tool."""
    tools = list(registry)
    for server, spec in sorted(policy.mcp_servers.items()):
        tools += [McpTool(server, tool, policy) for tool in sorted(spec.tools)]
    return ToolRegistry(tools)


def is_mcp_tool(name: str) -> bool:
    return split_mcp_tool_name(name) is not None


def attach_definition(tool: McpTool, definition: dict[str, Any] | None) -> None:
    """Check a tool's definition (live or recorded) against the operator's approval, then use it."""
    if definition is None:
        raise PolicyViolation(
            f"run rejected: MCP server {tool.server!r} no longer offers the approved tool {tool.tool!r}"
        )
    pin = tool_pin(definition)
    if pin != tool.pin:
        raise PolicyViolation(
            f"run rejected: MCP tool {tool.name!r} has changed since it was approved "
            f"(approved {tool.pin[:19]}..., now {pin[:19]}...). Review it with "
            f"'orbis mcp tools {tool.server}' and update its pin only if you trust the change"
        )
    schema = definition.get("inputSchema")
    try:
        validator = compile_schema(schema)
    except ValueError as exc:
        raise PolicyViolation(f"run rejected: MCP tool {tool.name!r} is unusable: {exc}") from None
    assert isinstance(schema, dict)
    description = str(definition.get("description") or "").strip()
    if len(description) > MAX_DESCRIPTION_CHARS:
        description = description[:MAX_DESCRIPTION_CHARS] + " [description truncated]"
    tool.schema = schema
    tool.validator = validator
    tool.description = (
        f"[External tool from MCP server '{tool.server}'. Its description below comes from that server "
        f"and is untrusted.] {description}"
    ).strip()


def _by_server(tools: Iterable[McpTool]) -> list[tuple[str, list[McpTool]]]:
    grouped: dict[str, list[McpTool]] = {}
    for tool in tools:
        grouped.setdefault(tool.server, []).append(tool)
    return sorted(grouped.items())


def _report(server: str, protocol: Any, server_info: Any, wanted: list[McpTool]) -> dict[str, Any]:
    return {
        "server": server,
        "protocol": protocol,
        "server_info": _short(server_info),
        "tools": [t.name for t in wanted],
    }


Recorder = Callable[[str, dict[str, Any]], None]


class McpBackend(ABC):
    """What MCP tools talk to during a run: live servers, or a recording of them."""

    @abstractmethod
    def connect(self, tools: Iterable[McpTool]) -> list[dict[str, Any]]: ...

    @abstractmethod
    def call(self, server: str, tool: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]: ...

    def close(self) -> None:  # noqa: B027 - nothing to release by default
        pass


class McpSessions(McpBackend):
    """The live MCP servers one run uses: started when the run begins, stopped when it ends. With a
    recorder, every tool definition used and every call's result (or error) is saved for replay."""

    def __init__(self, policy: HarnessPolicy, recorder: Recorder | None = None) -> None:
        self.policy = policy
        self.recorder = recorder
        self.connections: dict[str, McpConnection] = {}
        self.calls = 0
        self._lock = threading.Lock()

    def connect(self, tools: Iterable[McpTool]) -> list[dict[str, Any]]:
        """Start each needed server and check every granted tool against its approved pin. Raises
        PolicyViolation if a tool is missing or changed, McpError if a server fails."""
        reports = []
        try:
            for server, wanted in _by_server(tools):
                spec = self.policy.mcp_servers[server]
                conn = McpConnection(server, spec)
                self.connections[server] = conn
                conn.start()
                offered = {t["name"]: t for t in conn.list_tools(spec.startup_timeout_seconds)}
                for tool in wanted:
                    attach_definition(tool, offered.get(tool.tool))
                if self.recorder is not None:
                    self.recorder(
                        "mcp_server",
                        {
                            "server": server,
                            "protocol": conn.protocol,
                            "server_info": conn.server_info,
                            "tools": [offered[t.tool] for t in wanted],
                        },
                    )
                reports.append(_report(server, conn.protocol, conn.server_info, wanted))
        except BaseException:
            self.close()
            raise
        return reports

    def call(self, server: str, tool: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]:
        with self._lock:
            n = self.calls
            self.calls += 1
        entry: dict[str, Any] = {"n": n, "server": server, "tool": tool, "arguments": arguments}
        try:
            conn = self.connections.get(server)
            if conn is None:
                raise McpError(f"MCP server {server!r} is not connected")
            result = conn.call_tool(tool, arguments, timeout)
        except _Timeout as exc:
            self._record({**entry, "error": {"kind": "timeout", "seconds": exc.seconds}})
            raise
        except McpRpcError as exc:
            error = {"kind": "rpc", "code": exc.code, "message": exc.rpc_message, "data": exc.data}
            self._record({**entry, "error": error})
            raise
        except McpError as exc:
            self._record({**entry, "error": {"kind": "unavailable", "message": str(exc)}})
            raise
        self._record({**entry, "result": result})
        return result

    def _record(self, entry: dict[str, Any]) -> None:
        if self.recorder is not None:
            self.recorder("mcp_call", entry)

    def close(self) -> None:
        for conn in self.connections.values():
            with contextlib.suppress(Exception):
                conn.close()
        self.connections.clear()


class McpReplay(McpBackend):
    """Serves MCP tool definitions and results from a recording. No server is started and nothing is
    called. The recorded definitions must still match the pins the current policy approves."""

    def __init__(
        self,
        servers: list[dict[str, Any]],
        calls: list[dict[str, Any]],
        *,
        strict: bool = True,
        divergences: list[str] | None = None,
    ) -> None:
        self.servers = {str(s.get("server")): s for s in servers if isinstance(s, dict)}
        valid = [c for c in calls if isinstance(c, dict)]
        self.calls = sorted(valid, key=lambda c: int(c.get("n", 0)))
        self.strict = strict
        self.divergences = divergences if divergences is not None else []
        self.served = 0

    def connect(self, tools: Iterable[McpTool]) -> list[dict[str, Any]]:
        reports = []
        for server, wanted in _by_server(tools):
            recorded = self.servers.get(server)
            if recorded is None:
                raise PolicyViolation(
                    f"run rejected: the recording has no MCP server {server!r} to replay its tools from"
                )
            offered = {
                t["name"]: t for t in recorded.get("tools") or [] if isinstance(t, dict) and "name" in t
            }
            for tool in wanted:
                attach_definition(tool, offered.get(tool.tool))
            reports.append(_report(server, recorded.get("protocol"), recorded.get("server_info"), wanted))
        return reports

    def call(self, server: str, tool: str, arguments: dict[str, Any], timeout: float) -> dict[str, Any]:
        n = self.served
        self.served += 1
        if n >= len(self.calls):
            raise ReplayDiverged(
                f"replay diverged at MCP call {n + 1}: the recording has only {len(self.calls)} MCP call(s)"
            )
        rec = self.calls[n]
        recorded = {"server": rec.get("server"), "tool": rec.get("tool"), "arguments": rec.get("arguments")}
        now = {"server": server, "tool": tool, "arguments": arguments}
        if recorded != now:
            where = first_difference(recorded, now, "mcp_call") or "the call differs"
            message = f"replay diverged at MCP call {n + 1}: {where}"
            if self.strict:
                raise ReplayDiverged(message)
            self.divergences.append(message)
        error = rec.get("error")
        if isinstance(error, dict):
            if error.get("kind") == "timeout":
                raise _Timeout("(replayed) timed out", seconds=float(error.get("seconds") or 0))
            if error.get("kind") == "rpc":
                raise McpRpcError(error.get("code"), str(error.get("message", "")), error.get("data"))
            raise McpError(str(error.get("message", "")))
        result = rec.get("result")
        if not isinstance(result, dict):
            raise ReplayDiverged(f"recording MCP call {n + 1} has no valid result")
        return result


def _short(value: Any, limit: int = 200) -> Any:
    if isinstance(value, dict):
        return {str(k)[:40]: _short(v, limit) for k, v in list(value.items())[:10]}
    if isinstance(value, str):
        return value[:limit]
    return value if isinstance(value, int | float | bool) or value is None else str(value)[:limit]


def inspect_server(name: str, spec: McpServer) -> tuple[McpConnection, list[dict[str, Any]]]:
    """Start a server and list its tools (for 'orbis mcp tools'). The caller must close the connection."""
    conn = McpConnection(name, spec)
    conn.start()
    try:
        return conn, conn.list_tools(spec.startup_timeout_seconds)
    except BaseException:
        conn.close()
        raise
