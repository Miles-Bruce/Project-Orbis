"""Human approval of sensitive tool calls (M2 step 3b, threat T18).

In a ``supervised`` run, every call to a ``sensitive`` tool pauses the run and asks a person, once per call.
The rules, all enforced by the harness:

- **No answer means no.** No approver (library calls without one, ``--json`` runs, no terminal), an approver
  that fails, and no answer within the policy's ``approval_timeout_seconds`` all deny the call.
- Arguments are checked in full *before* anyone is asked, so a person never approves an invalid call.
- Waiting for a person does not use up the run's time limit; the approval timeout applies instead.
- Every request and decision is a trace event, and a recording keeps the decisions, so a replay never asks.

An approver is any function that takes an ``ApprovalRequest`` and returns ``True``/``False`` or an
``ApprovalDecision``. ``TerminalApprover`` asks in the terminal.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TextIO

from .trace import safe


@dataclass(frozen=True)
class ApprovalRequest:
    run_id: str
    call_id: str
    tool: str
    risk: str
    source: str  # where the tool comes from, e.g. "MCP server 'notes'"
    arguments: str  # redacted, single-line, shortened JSON, safe to display
    timeout_seconds: float
    agent: str = ""  # who asks; for a helper, also whom it works for
    details: tuple[str, ...] = ()  # more lines to read before deciding, safe to display; never shortened


@dataclass(frozen=True)
class ApprovalDecision:
    approved: bool
    reason: str = ""


Approver = Callable[[ApprovalRequest], "bool | ApprovalDecision"]


def _read_line_windows(timeout: float) -> str | None:
    import msvcrt

    end = time.monotonic() + timeout
    chars: list[str] = []
    while time.monotonic() < end:
        if msvcrt.kbhit():  # type: ignore[attr-defined,unused-ignore]
            ch = msvcrt.getwche()  # type: ignore[attr-defined,unused-ignore]
            if ch in ("\r", "\n"):
                sys.stderr.write("\n")
                return "".join(chars)
            if ch == "\x03":  # Ctrl+C
                return None
            if ch == "\b":
                if chars:
                    chars.pop()
                    sys.stderr.write(" \b")
                continue
            chars.append(ch)
        else:
            time.sleep(0.05)
    return None


def _read_line_posix(timeout: float) -> str | None:
    import select

    ready, _, _ = select.select([sys.stdin], [], [], timeout)
    if not ready:
        return None
    line = sys.stdin.readline()
    return line if line else None


def read_line_with_timeout(timeout: float) -> str | None:
    """One line typed in the terminal, or None if nothing was entered in time."""
    return _read_line_windows(timeout) if sys.platform == "win32" else _read_line_posix(timeout)


class TerminalApprover:
    """Asks in the terminal. Only an explicit 'y' or 'yes' approves; anything else, or silence, denies."""

    def __init__(
        self,
        read_line: Callable[[float], str | None] = read_line_with_timeout,
        out: TextIO | None = None,
    ) -> None:
        self.read_line = read_line
        self.out = out

    def __call__(self, request: ApprovalRequest) -> ApprovalDecision:
        out = self.out or sys.stderr
        minutes = request.timeout_seconds / 60
        wait = f"{minutes:.0f} min" if minutes >= 1 else f"{request.timeout_seconds:.0f} s"
        out.write(
            "\n"
            f"APPROVAL NEEDED  run {request.run_id}\n"
            + (f"  agent:     {safe(request.agent, 200)}\n" if request.agent else "")
            + f"  tool:      {safe(request.tool, 80)}  ({safe(request.source, 80)}, risk: {request.risk})\n"
            f"  arguments: {safe(request.arguments, 1500)}\n"
            + "".join(f"  {line}\n" for line in request.details)
            + f"Allow this one call? Type y and press Enter to allow; anything else denies. "
            f"(Denied automatically after {wait}.) > "
        )
        out.flush()
        answer = self.read_line(request.timeout_seconds)
        if answer is None:
            out.write("\n(no answer: denied)\n")
            return ApprovalDecision(False, "no answer in time")
        if answer.strip().lower() in ("y", "yes"):
            return ApprovalDecision(True, "approved in the terminal")
        return ApprovalDecision(False, "denied in the terminal")
