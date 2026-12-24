"""Agents' Python programs in the sandbox (M9): the tool ``run_python``, and who runs its programs.

The box itself is ``sandbox.py``. Here are the rules around it:

- **Off unless the policy says so** (``sandbox``), and rejected before the run starts if the box is missing or
  is not exactly the one ORBIS installs. No program ever runs outside of the box instead.
- **A person decides**: with ``run_risk: sensitive`` (the default) they see the whole program first.
- **A program gets a copy.** What it changed comes back only if it ended by itself, and only through the
  same checks as ``write_file``: safe path, the task's write_paths, file size, quota. What it deletes stays.
- **What it prints is untrusted data**, like all tool output.
- **Replay runs nothing.** A recording keeps what each program did, and a replay serves that.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import time
import tokenize
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .checkpoint import file_sha256, workspace_hashes
from .contracts import HarnessPolicy, ProgramOutput, RelPath, SandboxSettings, TaskContract
from .errors import ReplayDiverged, WorkspaceError
from .models.recording import first_difference
from .sandbox import START_SECONDS, Box, BoxLimits, BoxResult, SandboxError
from .tools import Tool, ToolContext, ToolOutcome, ToolRegistry, ToolTimeout
from .trace import safe
from .workspace import Workspace

RUN_PYTHON = "run_python"
# A person has to be able to read the program they are asked about.
MAX_SHOWN_LINES, MAX_SHOWN_CHARS = 400, 20_000


def sandbox_problems(task: TaskContract, tools: tuple[str, ...], policy: HarnessPolicy) -> list[str]:
    """Why a run that wants to run programs can't start (empty if it can)."""
    if policy.sandbox is not None or not needs_sandbox(task, tools):
        return []
    what = "the tool run_python" if RUN_PYTHON in tools else "the check program_output"
    return [f"{what} needs the policy's sandbox section"]


def needs_sandbox(task: TaskContract, tools: tuple[str, ...]) -> bool:
    return RUN_PYTHON in tools or any(isinstance(v, ProgramOutput) for v in task.verification)


# ------------------------------------------------------------------------------------- who runs them


class ProgramRunner(ABC):
    """What runs a run's programs: the box, or a recording of what they did."""

    @abstractmethod
    def run(self, program: str, ws: Workspace, stdin: str) -> BoxResult: ...

    @abstractmethod
    def about(self) -> dict[str, Any]: ...

    def is_cancelled(self) -> bool:
        """Between the programs of one check. (During one program, its own time limit has to do.)"""
        return False


class InTheBox(ProgramRunner):
    def __init__(
        self,
        settings: SandboxSettings,
        seconds_left: Callable[[], float],
        cancelled: Callable[[], bool],
        recorder: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.box = Box.open()
        self.settings, self.recorder = settings, recorder
        self.seconds_left, self.cancelled = seconds_left, cancelled

    def about(self) -> dict[str, Any]:
        return {**self.box.about(), "limits": self.settings.model_dump(), "replay": False}

    def is_cancelled(self) -> bool:
        return self.cancelled()

    def run(self, program: str, ws: Workspace, stdin: str) -> BoxResult:
        seconds = min(self.settings.max_seconds, self.seconds_left())
        if seconds <= 0:
            raise SandboxError("the run has no time left for a program")
        limits = BoxLimits(
            seconds=seconds,
            memory_bytes=self.settings.max_memory_mb << 20,
            files_bytes=ws.quota_bytes,
        )
        request = _request(program, ws, stdin)
        try:
            result = self.box.run(program, ws.root, stdin=stdin, limits=limits)
        except SandboxError as exc:
            self.record(request, {"error": str(exc)})
            raise
        self.record(request, _to_json(result))
        return result

    def record(self, request: dict[str, str], result: dict[str, Any]) -> None:
        if self.recorder is not None:
            self.recorder("sandbox_run", {"request": request, "result": result})


class FromRecording(ProgramRunner):
    def __init__(self, recorded: list[dict[str, Any]], *, strict: bool, divergences: list[str]) -> None:
        self.recorded, self.strict, self.divergences = recorded, strict, divergences
        self.served = 0

    def about(self) -> dict[str, Any]:
        return {"replay": True}

    def run(self, program: str, ws: Workspace, stdin: str) -> BoxResult:
        n = self.served
        self.served += 1
        if n >= len(self.recorded):
            raise ReplayDiverged(f"replay diverged at program {n + 1}: the recording has only {n}")
        entry = self.recorded[n]
        if entry.get("request") != (request := _request(program, ws, stdin)):
            where = first_difference(entry.get("request"), request) or "the request differs"
            message = f"replay diverged at program {n + 1}: {where}"
            if self.strict:
                raise ReplayDiverged(message)
            self.divergences.append(message)
        try:
            result = entry["result"]
            if "error" in result:
                raise SandboxError(str(result["error"]))
            return _from_json(result)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ReplayDiverged(f"the recording of program {n + 1} is damaged: {exc}") from None


def _request(program: str, ws: Workspace, stdin: str) -> dict[str, str]:
    files = json.dumps(workspace_hashes(ws.root), sort_keys=True)
    return {
        "program": program,
        "program_sha256": file_sha256(ws.resolve(program)),
        "files_sha256": hashlib.sha256(files.encode("utf-8", "surrogatepass")).hexdigest(),
        "input_sha256": hashlib.sha256(stdin.encode("utf-8", "replace")).hexdigest(),
    }


def _to_json(result: BoxResult) -> dict[str, Any]:
    files: dict[str, dict[str, str]] = {}
    for path, data in result.files.items():
        try:
            files[path] = {"text": data.decode("utf-8")}  # as text, so that secrets in it are found
        except UnicodeDecodeError:
            files[path] = {"base64": base64.b64encode(data).decode("ascii")}
    return {
        **{k: getattr(result, k) for k in ("ended", "code", "stdout", "stderr", "why", "seconds")},
        "files": files,
        "left_out": list(result.left_out),
    }


def _from_json(body: dict[str, Any]) -> BoxResult:
    return BoxResult(
        ended=str(body["ended"]),
        code=None if body["code"] is None else int(body["code"]),
        stdout=str(body["stdout"]),
        stderr=str(body["stderr"]),
        why=str(body["why"]),
        files={
            str(path): f["text"].encode("utf-8") if "text" in f else base64.b64decode(f["base64"])
            for path, f in body["files"].items()
        },
        left_out=tuple(str(p) for p in body["left_out"]),
        seconds=float(body["seconds"]),
    )


# ------------------------------------------------------------------------------------------ the tool


class RunPythonInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: RelPath = Field(
        pattern=r"\.py$", description="The program: a .py file in the workspace, e.g. 'src/main.py'."
    )
    input: str = Field("", max_length=100_000, description="Text the program can read from stdin.")


class RunPython(Tool):
    name = RUN_PYTHON
    description = (
        "Run a Python program from your workspace in a closed box, and get what it prints and how it ended. "
        "It sees a copy of the workspace as its current folder. Files it writes there are copied back when "
        "it ends by itself. It has Python's standard library, but no network, no other programs, no pip "
        "packages and no threads, and its time and memory are limited."
    )
    Input = RunPythonInput
    manages_own_timeout = True
    after_interruption: Literal["rerun", "workspace_write", "unknown"] = "rerun"  # it only had a copy

    def __init__(self, settings: SandboxSettings | None) -> None:
        settings = settings or SandboxSettings()
        self.risk = settings.run_risk
        self.timeout_seconds = settings.max_seconds + 2 * START_SECONDS

    def approval_details(self, args: Any, ctx: ToolContext) -> tuple[str, ...]:
        data, size = ctx.workspace.read_bytes(args.path, max_bytes=MAX_SHOWN_CHARS + 1)
        try:  # a program may say that it is written in another encoding, and then it is not what is shown
            encoding = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
            shown = data.decode("utf-8")
        except (SyntaxError, UnicodeDecodeError):
            encoding = shown = ""
        if encoding not in ("utf-8", "utf-8-sig") and size <= MAX_SHOWN_CHARS:
            raise WorkspaceError(f"{args.path} must be written in UTF-8, so that a person can read it")
        lines = shown.splitlines()
        if size > MAX_SHOWN_CHARS or len(lines) > MAX_SHOWN_LINES:
            raise WorkspaceError(
                f"{args.path} is too long for a person to read before it runs (at most {MAX_SHOWN_LINES} "
                f"lines and {MAX_SHOWN_CHARS} bytes)"
            )
        others = [p for p in workspace_hashes(ctx.workspace.root) if p.endswith(".py") and p != args.path]
        more = f", and {len(others) - 20} more" if len(others) > 20 else ""
        return (
            "It wants to run this program in the closed box, on a copy of the task's files, without network:",
            *(f"  {n:>3} | {safe(line, MAX_SHOWN_CHARS)}" for n, line in enumerate(lines, 1)),
            *(
                [f"It can also use these files: {safe(', '.join(sorted(others)[:20]), 2000)}{more}"]
                if others
                else []
            ),
        )

    def run(self, args: Any, ctx: ToolContext) -> ToolOutcome:
        if not isinstance(ctx.programs, ProgramRunner):
            raise SandboxError("this run may not run programs")
        ws, path = ctx.workspace, args.path
        if not ws.resolve(path).is_file():
            raise WorkspaceError(f"file not found: {path}")
        program_sha256 = file_sha256(ws.resolve(path))
        result = ctx.programs.run(path, ws, args.input)
        if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
            raise ToolTimeout("the run's time was up before the program's files were copied back")
        kept, refused = _keep(result, ws)
        ok = result.ended == "exit" and result.code == 0
        limit = ctx.policy.max_tool_output_chars
        lines = [f"{path}: {result.describe()}."]
        if kept:
            lines.append(f"Files copied back: {', '.join(f'{p} ({n} bytes)' for p, n in kept.items())}")
        if refused:
            lines.append("Not copied back: " + "; ".join(refused[:20]) + (" ..." if refused[20:] else ""))
        for title, text, most in (
            ("It printed:", result.stdout, limit // 2),
            ("Its errors (stderr):", result.stderr, limit // 4),
        ):
            if text:
                cut = f"\n[cut: {len(text) - most} more characters]" if len(text) > most else ""
                lines += [title, text[:most] + cut]
        if not result.stdout and not result.stderr:
            lines.append("It printed nothing.")
        return ToolOutcome(
            output="\n".join(lines),
            summary=f"ran {path}: {result.describe()}",
            data={
                "program": path,
                "program_sha256": program_sha256,
                "ended": result.ended,
                "code": result.code,
                "seconds": result.seconds,
                "stdout_sha256": hashlib.sha256(result.stdout.encode("utf-8")).hexdigest(),
                "files": {p: hashlib.sha256(result.files[p]).hexdigest() for p in kept},
                "not_copied_back": refused[:20],
            },
            is_error=not ok,
        )


def _keep(result: BoxResult, ws: Workspace) -> tuple[dict[str, int], list[str]]:
    """Copy a program's files into the workspace: (sizes of those kept, why others were not)."""
    kept: dict[str, int] = {}
    refused = [f"{safe(name, 200)} (not an ordinary file, or an unusable name)" for name in result.left_out]
    used = ws.used_bytes()
    for path, data in result.files.items():
        try:
            target = ws.resolve(path)
            before = target.stat().st_size if target.is_file() else 0
            kept[path] = ws.write_bytes(path, data, used=used)
            used += len(data) - before
        except (WorkspaceError, OSError) as exc:
            refused.append(f"{safe(path, 200)} ({safe(str(exc), 300)})")
    return kept, refused


def with_run_python(registry: ToolRegistry, policy: HarnessPolicy) -> ToolRegistry:
    if RUN_PYTHON in registry:
        return registry
    return ToolRegistry([*registry, RunPython(policy.sandbox)])
