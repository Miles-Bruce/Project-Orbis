"""Tool interface (harness layer 2): registry, typed input schemas, validation, and timeouts.

A tool is ordinary Python code. The model can only *request* a tool call; the harness decides whether it
runs (governance), validates its arguments against the tool's schema, and enforces a timeout.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, TypeVar

from pydantic import BaseModel, ValidationError

from .contracts import HarnessPolicy
from .errors import OrbisError, ToolInputError
from .workspace import Workspace

T = TypeVar("T")


class ToolTimeout(OrbisError):
    """A tool did not finish within its time limit."""


@dataclass(frozen=True)
class ToolContext:
    workspace: Workspace
    policy: HarnessPolicy
    mcp: Any = None  # the run's McpBackend when MCP tools are granted (see orbis.mcp)
    memory: Any = None  # the run's MemoryBackend when memory tools are granted (see orbis.memory.agent_tools)
    programs: Any = None  # the run's ProgramRunner when it may run programs (see orbis.programs)
    deadline: float | None = None  # time.monotonic() value when the run's time is up


@dataclass(frozen=True)
class ToolOutcome:
    output: str  # returned to the model (as untrusted data)
    summary: str  # one line for the trace
    data: dict[str, Any] = field(default_factory=dict)
    is_error: bool = False  # the tool ran but reports a failure (still returned as untrusted data)


class Tool(ABC):
    # Built-in tools set these on the class; MCP tools (orbis.mcp) set them per instance.
    name: str
    description: str
    Input: ClassVar[type[BaseModel]]
    risk: Literal["low", "sensitive"] = "low"
    timeout_seconds: float = 10.0
    # True if run() enforces timeout_seconds (and the run deadline) itself, and records what happened. The
    # harness then waits a little longer, so the tool's own, recorded outcome always wins the race.
    manages_own_timeout: bool = False
    # What `orbis resume` does with a call of this tool that a crash interrupted (see harness.Resume):
    #   "rerun":           harmless to run again (reads only); it is simply run again.
    #   "workspace_write": changes only the run's workspace; the workspace hashes show whether it happened.
    #   "unknown":         anything else. The model is told the result is unknown, and a repeat needs a
    #                      person's approval. This is the default, so new tools are safe unless they opt in.
    after_interruption: Literal["rerun", "workspace_write", "unknown"] = "unknown"

    @abstractmethod
    def run(self, args: Any, ctx: ToolContext) -> ToolOutcome: ...

    def approval_details(self, args: Any, ctx: ToolContext) -> tuple[str, ...]:
        """For a sensitive tool: more lines a person must read before deciding, made safe to display. A
        WorkspaceError means that the call can't work, so nobody is asked."""
        return ()

    def input_schema(self) -> dict[str, Any]:
        schema = self.Input.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            if isinstance(prop, dict):
                prop.pop("title", None)
        return schema

    def validate(self, arguments: Any) -> Any:
        if not isinstance(arguments, dict):
            raise ToolInputError(f"{self.name}: arguments must be an object")
        try:
            return self.Input.model_validate(arguments)
        except ValidationError as exc:
            places: dict[str, list[str]] = {}  # a mistake made ten times is explained once
            for e in exc.errors():
                places.setdefault(e["msg"], []).append(".".join(str(p) for p in e["loc"]) or "arguments")
            problems = "; ".join(f"{', '.join(where)}: {what}" for what, where in places.items())
            raise ToolInputError(f"{self.name}: invalid arguments: {problems}") from None


def shorter_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """The same form in fewer words. A model reads its tools' forms again with every turn, so a long one costs
    a lot. Left out: titles, which repeat the names, and "or null" for what may be left out anyway. Both are
    still accepted when the form comes back."""
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in ("properties", "$defs"):
            out[key] = {name: shorter_schema(part) for name, part in value.items()}
        elif key == "items":
            out[key] = shorter_schema(value)
        elif key == "anyOf":
            real = [shorter_schema(part) for part in value if part != {"type": "null"}]
            out |= real[0] if len(real) == 1 else {key: [shorter_schema(part) for part in value]}
        elif key != "title" and (key, value) != ("default", None):
            out[key] = value
    return out


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools or []:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool {tool.name!r} is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        return self._tools[name]

    def names(self) -> list[str]:
        return sorted(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())


def call_with_timeout(fn: Callable[[], T], timeout: float) -> T:
    """Run fn in a daemon thread and wait at most `timeout` seconds.

    Python cannot forcibly stop a thread, so a timed-out tool keeps running in the background until it
    finishes; the run itself moves on. This is acceptable for M1's file tools and is why tools that run
    arbitrary code must be isolated in a separate process or sandbox (later milestones).
    """
    result: list[T] = []
    error: list[BaseException] = []

    def target() -> None:
        try:
            result.append(fn())
        except BaseException as exc:
            error.append(exc)

    thread = threading.Thread(target=target, daemon=True, name="orbis-tool")
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise ToolTimeout(f"tool did not finish within {timeout:.1f}s")
    if error:
        raise error[0]
    return result[0]


def default_registry() -> ToolRegistry:
    from .tools_builtin import ReadFile, WriteFile

    return ToolRegistry([ReadFile(), WriteFile()])
