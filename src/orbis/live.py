"""The live view (M5): one block at the bottom of the terminal that changes while a run works.

It is fed by the run's own trace events, so it can't show anything that isn't in the trace. Text from models
and tools is cleaned before it is shown, and state words ("done", "refused") come from event types, never from
text: a model can't take over the terminal or fake a result (T49). Only ``Screen`` writes escape codes.

Without a terminal that can redraw, use the plain lines of ``orbis run`` instead (see ``can_redraw``).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TextIO

from .store import Event
from .trace import safe

MAX_ROWS = 12  # runs shown; a team's older ones are counted, not listed
MAX_LATEST = 5
TICK_SECONDS = 0.5
ENDS = {
    "succeeded": "done",
    "failed": "FAILED",
    "rejected": "REJECTED",
    "budget_exceeded": "STOPPED: budget",
    "timed_out": "STOPPED: time",
    "cancelled": "cancelled",
}


def clean(text: Any, limit: int = 200) -> str:
    """One line without control characters, and with invisible formatting characters shown."""
    return safe(text, limit)


def columns(text: str) -> int:
    """How wide the terminal shows it."""
    return sum(
        0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text
    )


def fit(text: str, width: int) -> str:
    """Cut to ``width`` columns, so a long line can't wrap and break the redrawing."""
    if columns(text) <= width:
        return text
    out, used = "", 0
    for c in text:
        used += columns(c)
        if used > width - 3:
            break
        out += c
    return out + "..."[: max(0, width)]


def pad(text: str, width: int) -> str:
    text = fit(text, width)
    return text + " " * (width - columns(text))


def bar(used: float, most: float, size: int = 6) -> str:
    share = min(1.0, used / most) if most > 0 else 0.0
    return "[" + "#" * int(share * size) + "-" * (size - int(share * size)) + "]"


@dataclass
class Row:
    """One run of the team, and what it used itself."""

    name: str
    depth: int = 0
    state: str = "starting"
    turns: int = 0
    tokens: int = 0
    cost: float = 0.0
    ended: bool = False
    piece: str = ""  # what it does in a created team; several rows can be the same agent
    planned: bool = False  # a piece of a created team that nobody works on yet


class LiveView:
    """What the screen shows, worked out from events. Draws nothing itself."""

    def __init__(self, title: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.title = clean(title, 80)
        self.clock = clock
        self.start = clock()
        self.rows: dict[str, Row] = {}  # by run; planned pieces by "<planner's run>/<piece>"
        self.working: set[str] = set()  # the runs of a created team that are under way
        self.root: str | None = None
        self.state = "running"
        self.limits: dict[str, Any] = {}
        self.totals: tuple[int, int, float] | None = None  # the trace's own final count
        self.latest: deque[tuple[str, str]] = deque(maxlen=MAX_LATEST)  # (agent, what happened)

    def update(self, event: Event) -> None:
        p, t = event.payload, event.type
        row = self.rows.get(event.run_id)
        if row is None:
            agent = clean(str(p.get("agent", "agent")).split("@")[0], 24)
            parent = p.get("parent")
            depth = int(parent.get("depth", 1)) if isinstance(parent, dict) else 0
            row = self.rows[event.run_id] = Row(agent, depth)
            self.root = self.root or event.run_id
        if t == "run.started" and event.run_id == self.root:
            self.limits = p.get("limits") or {}
        elif t == "run.resumed":
            row.turns, row.cost = int(p.get("steps", 0)), float(p.get("cost_usd", 0))
            row.tokens = int(p.get("input_tokens", 0)) + int(p.get("output_tokens", 0))
        elif t == "model.request":
            row.turns += 1
            row.state = "thinking"
        elif t == "model.response":
            row.tokens += int(p.get("input_tokens", 0)) + int(p.get("output_tokens", 0))
            row.cost += float(p.get("cost_usd", 0))
        elif t == "question.asked":
            row.turns += 1
            row.state = f"asking {clean(p.get('piece'), 32)}"
            self.say(row, f"asks {clean(p.get('piece'), 32)}: {clean(p.get('question'), 160)}")
        elif t == "question.answered":
            row.tokens += int(p.get("input_tokens", 0)) + int(p.get("output_tokens", 0))
            row.cost += float(p.get("cost_usd", 0))
            if p.get("answered"):
                self.say(Row(clean(p.get("agent"), 24)), f"answers: {clean(p.get('text'), 160)}")
        elif t == "tool.requested":
            row.state = f"using {clean(p.get('name'), 40)}"
        elif t == "tool.completed":
            self.say(row, clean(p.get("summary"), 160))
            self.nobody_else(event.run_id)
        elif t == "tool.denied":
            self.say(row, f"REFUSED {clean(p.get('name'), 40)}: {clean(p.get('reason'), 160)}")
        elif t == "tool.failed":
            self.nobody_else(event.run_id)
            self.say(row, f"failed {clean(p.get('name'), 40)}: {clean(p.get('error'), 160)}")
        elif t == "approval.requested":
            row.state = "NEEDS YOUR YES"  # short, so that it is never cut off
            self.say(row, f"asks to use {clean(p.get('name'), 40)}")
        elif t in ("approval.granted", "approval.denied"):
            self.say(row, f"{clean(p.get('name'), 40)} {t.removeprefix('approval.')} by a person")
        elif t == "agent.created":
            self.say(row, f"created {clean(p.get('agent'), 68)}")
        elif t == "team.planned":
            self.plan(event.run_id, row, p)
        elif t == "delegation.started" and p.get("kind") == "piece":
            self.start_piece(event.run_id, row, p)
        elif t == "delegation.started":
            row.state = f"waiting for {clean(p.get('agent'), 24)}"
        elif t == "delegation.finished" and p.get("kind") == "review":
            self.review(p)
        elif t == "delegation.finished" and p.get("kind") == "piece":
            self.working.discard(str(p.get("child_run")))
            row.state = self.team_state()
        elif t == "verification.started":
            row.state = "being checked"
            if p.get("after"):
                self.say(row, f"did not finish ({clean(p.get('after'), 120)}); its work is checked anyway")
        elif t == "verification.result":
            checks = [c for c in p.get("checks") or [] if isinstance(c, dict)]
            passed = sum(bool(c.get("passed")) for c in checks)
            row.state = "checks passed" if p.get("passed") else "checks FAILED"
            self.say(row, f"{passed} of {len(checks)} checks passed")
        elif t in ("run.rejected", "run.cancelled"):
            self.say(row, f"{t.removeprefix('run.')}: {clean(p.get('reason'), 160)}")
        elif t == "run.finished":
            self.finish(event, row)

    def plan(self, run_id: str, row: Row, p: dict[str, Any]) -> None:
        """A row for every piece of the round, before anyone starts."""
        for piece in p.get("pieces") or []:
            needs = ", ".join(clean(n, 32) for n in piece.get("needs") or [])
            self.rows[f"{run_id}/{piece.get('id')}"] = Row(
                clean(piece.get("agent"), 68),
                row.depth + 1,
                f"waiting for {needs or 'its turn'}",
                piece=clean(piece.get("id"), 32),
                planned=True,
            )

    def start_piece(self, run_id: str, row: Row, p: dict[str, Any]) -> None:
        """The piece's row becomes the row of the run that does it, and keeps its place."""
        planned, child = f"{run_id}/{p.get('piece')}", str(p.get("child_run"))
        if planned in self.rows and child not in self.rows:
            self.rows = {child if key == planned else key: r for key, r in self.rows.items()}
            self.rows[child].planned, self.rows[child].state = False, "starting"
        self.working.add(child)
        row.state = self.team_state()

    def team_state(self) -> str:
        n = len(self.working)
        return f"{n} agent{'' if n == 1 else 's'} at work" if n else "reading results"

    def nobody_else(self, planner: str | None = None) -> None:
        """A round of this planner is over, or the whole task: what still waits will not start."""
        for key, row in self.rows.items():
            if row.planned and not row.ended and (planner is None or key.startswith(f"{planner}/")):
                row.state, row.ended = "NOT STARTED", True

    def review(self, p: dict[str, Any]) -> None:
        result = p.get("result")
        passed = isinstance(result, dict) and result.get("passed") is True
        reviewer = self.rows.get(str(p.get("child_run")))
        if reviewer is not None:
            reviewer.state = "review: passed" if passed else "review: NOT passed"
            self.say(reviewer, reviewer.state)

    def finish(self, event: Event, row: Row) -> None:
        p = event.payload
        row.state, row.ended = ENDS.get(str(p.get("status")), "ended"), True
        if event.run_id == self.root:
            self.nobody_else()
            self.state = row.state
            self.totals = (int(p.get("steps", 0)), int(p.get("total_tokens", 0)), float(p.get("cost_usd", 0)))

    def say(self, row: Row, text: str) -> None:
        self.latest.append((row.name, text))

    def used(self) -> tuple[int, int, float]:
        if self.totals is not None:
            return self.totals
        rows = self.rows.values()
        return sum(r.turns for r in rows), sum(r.tokens for r in rows), sum(r.cost for r in rows)

    def lines(self, width: int = 80) -> list[str]:
        out = [f"{self.title}   {self.state}   {self.clock() - self.start:.1f} s"]
        rows = list(self.rows.values())
        extra = max(0, len(rows) - MAX_ROWS)  # hide those that have ended first, then the oldest
        hidden = {id(r) for r in sorted(rows[1:], key=lambda r: not r.ended)[:extra]}
        shown = [r for r in rows if id(r) not in hidden]
        for i, row in enumerate(shown):
            if i == 1 and len(shown) < len(rows):
                out.append(f"  ... {len(rows) - len(shown)} earlier child run(s)")
            name = ("  " + "   " * (row.depth - 1) + "- " if row.depth else "") + row.name
            wide = min(28, max(20, *(columns(r.name) + 5 for r in shown)))
            if row.planned:  # it has used nothing, so there is room to say what it waits for
                out.append(f"  {pad(name, wide)}{row.piece}: {row.state}")
                continue
            use = f"turns {row.turns:>3}  tokens {row.tokens:>8,}  ${row.cost:.4f}"
            room = max(12, width - 2 - wide - columns(use) - 4)
            both = f"{row.piece}: {row.state}" if row.piece else row.state
            state = both if columns(both) <= room else row.state  # how it goes matters more than for what
            out.append(f"  {pad(name, wide)}{pad(state, room)}  {use}")
        turns, tokens, cost = self.used()
        most = self.limits
        if most:
            max_turns, max_tokens = int(most.get("max_steps", 0)), int(most.get("max_tokens", 0))
            out.append(
                f"all: turns {turns}/{max_turns} {bar(turns, max_turns)}  "
                f"tokens {tokens:,}/{max_tokens:,} {bar(tokens, max_tokens)}  "
                f"${cost:.4f}/${float(most.get('max_cost_usd', 0)):.2f}"
            )
        if self.latest:
            wide = min(24, max(14, *(columns(name) for name, _ in self.latest)))
            out += ["latest:", *(f"  {pad(name, wide)} {text}" for name, text in self.latest)]
        return [fit(line, width) for line in out]


class Screen:
    """Redraws a block of lines in place."""

    def __init__(
        self, stream: TextIO, size: Callable[[], os.terminal_size] = shutil.get_terminal_size
    ) -> None:
        self.stream = stream
        self.size = size
        self.drawn = 0

    def paint(self, view: LiveView) -> None:
        size = self.size()
        # One column and one row less than the terminal has: a full last line or row would scroll.
        lines = view.lines(max(20, size.columns - 1))[: max(3, size.lines - 1)]
        up = f"\x1b[{self.drawn}F" if self.drawn else ""
        self.stream.write(up + "".join(f"\x1b[2K{line}\n" for line in lines) + "\x1b[0J")
        self.stream.flush()
        self.drawn = len(lines)

    def leave(self) -> None:
        """Keep what is drawn; the next frame starts below it (and below anything printed meanwhile)."""
        self.drawn = 0


def can_redraw(stream: TextIO) -> bool:
    """True for a terminal that understands escape codes. NO_COLOR and TERM=dumb mean: plain lines, please."""
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    try:
        if not stream.isatty():
            return False
        return sys.platform != "win32" or _windows_escape_codes(stream)
    except (OSError, ValueError, AttributeError):
        return False


def _windows_escape_codes(stream: TextIO) -> bool:
    """Ask this console window to understand escape codes (older Windows consoles need asking)."""
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt

    handle = msvcrt.get_osfhandle(stream.fileno())
    mode = ctypes.c_ulong()
    kernel32 = ctypes.windll.kernel32
    if not kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)):
        return False
    return bool(mode.value & 4 or kernel32.SetConsoleMode(ctypes.c_void_p(handle), mode.value | 4))


class LiveDisplay:
    """Connects a view to the screen: ``with LiveDisplay(view, screen) as show: harness.run(on_event=show)``.
    Between events a small thread keeps the clock moving. While a person is being asked something, nothing is
    drawn over the question."""

    def __init__(self, view: LiveView, screen: Screen, tick: float = TICK_SECONDS) -> None:
        self.view = view
        self.screen = screen
        self.tick = tick
        self.asking = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._keep_time, daemon=True, name="orbis-live")

    def __enter__(self) -> LiveDisplay:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(2)
        with self._lock, contextlib.suppress(OSError, ValueError):
            self.screen.paint(self.view)
            self.screen.leave()

    def __call__(self, event: Event) -> None:
        with self._lock:
            self.view.update(event)
            if event.type == "approval.requested":
                self.screen.paint(self.view)
                self.screen.leave()
                self.asking = True
                return
            if event.type.startswith(("approval.", "run.")):  # answered, or the run ended while waiting
                self.asking = False
            if not self.asking:
                self.screen.paint(self.view)

    def _keep_time(self) -> None:
        while not self._stop.wait(self.tick):
            with (
                self._lock,
                contextlib.suppress(Exception),
            ):  # a drawing problem must not end the thread loudly
                if not self.asking:
                    self.screen.paint(self.view)
