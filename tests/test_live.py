"""M5 step 1: the live view. It shows what the trace says, a model can't use it to attack the terminal, and it
can't break or change a run."""

from __future__ import annotations

import io
import os
import re
import time
from pathlib import Path
from typing import Any

import pytest

from orbis import live
from orbis.cli import main
from orbis.contracts import load_genome, load_policy, load_task
from orbis.harness import Harness, RunResult
from orbis.live import LiveDisplay, LiveView, Screen, can_redraw, clean, columns, fit
from orbis.models.scripted import ScriptedAdapter
from orbis.store import Event
from orbis.team import AgentRegistry

from .conftest import EXAMPLES, make_genome, make_task

TEAM = EXAMPLES / "team"


def event(type_: str, run_id: str = "r1", **payload: Any) -> Event:
    return Event(run_id, 1, 0.0, type_, "harness", payload, "", "")


def run_team(state: Path, on_event: Any) -> RunResult:
    policy = load_policy(TEAM / "policy.yaml")
    with Harness(state_dir=state, policy=policy, agents=AgentRegistry.load(policy, TEAM)) as h:
        return h.run(
            load_task(TEAM / "task.yaml"),
            load_genome(TEAM / "agents" / "coordinator.yaml"),
            adapter=ScriptedAdapter.from_file(TEAM / "script.yaml"),
            on_event=on_event,
        )


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def screen(stream: io.StringIO, width: int = 100, height: int = 40) -> Screen:
    return Screen(stream, lambda: os.terminal_size((width, height)))


# ------------------------------------------------------------------------------------- what it shows


def test_the_numbers_are_the_traces_own(tmp_path: Path) -> None:
    view = LiveView("sales-report")
    result = run_team(tmp_path, view.update)
    assert result.succeeded
    assert view.used() == (result.steps, result.total_tokens, result.cost_usd)
    # Added up from the rows, the sum is the same: every run's own use is shown once.
    rows = list(view.rows.values())
    assert sum(r.turns for r in rows) == result.steps
    assert sum(r.tokens for r in rows) == result.total_tokens
    assert [(r.name, r.depth) for r in rows] == [
        ("coordinator", 0),
        ("builder", 1),
        ("reviewer", 1),
        ("builder", 1),
        ("reviewer", 1),
    ]
    text = "\n".join(view.lines(120))
    assert "review: NOT passed" in text and "review: passed" in text
    assert "$0.0000/$1.00" in "\n".join(view.lines(79))  # the limits fit in a normal terminal
    assert f"turns {result.steps}/30" in text and "sales-report   done" in text


def test_it_says_what_each_agent_is_doing(tmp_path: Path) -> None:
    view, seen = LiveView("t"), set()

    def watch(e: Event) -> None:
        view.update(e)
        seen.update(row.state for row in view.rows.values())

    run_team(tmp_path, watch)
    assert {"thinking", "using delegate", "waiting for builder", "using write_file", "being checked"} <= seen


def test_waiting_agents_are_not_given_up_when_a_teammate_uses_a_tool() -> None:
    view = LiveView("t")
    pieces = [{"id": "a", "agent": "x"}, {"id": "b", "agent": "x", "needs": ["a"]}]
    view.update(event("team.planned", pieces=pieces))
    view.update(event("delegation.started", kind="piece", piece="a", agent="x", child_run="r2"))
    view.update(event("tool.completed", "r2", name="read_file", summary="read"))
    assert view.rows["r1/b"].state == "waiting for a" and not view.rows["r1/b"].ended
    view.update(event("tool.completed", name="create_team", summary="round 1: 1 of 2 pieces done"))
    assert view.rows["r1/b"].state == "NOT STARTED"  # the round is over


def test_refusals_and_questions_stand_out() -> None:
    view = LiveView("t")
    view.update(event("run.created", agent="a@1"))
    view.update(event("approval.requested", name="launch"))
    shown = "\n".join(view.lines(79))
    assert "NEEDS YOUR YES" in shown and "asks to use launch" in shown
    view.update(event("tool.denied", name="launch", reason="not approved"))
    assert "REFUSED launch: not approved" in "\n".join(view.lines())


def test_a_resumed_run_keeps_its_count() -> None:
    view = LiveView("t")
    view.update(event("run.resumed", steps=7, cost_usd=0.5, input_tokens=90, output_tokens=10))
    view.update(event("model.request"))
    assert view.used() == (8, 100, 0.5)


def test_a_big_team_stays_on_the_screen() -> None:
    view = LiveView("t")
    view.update(event("run.created", "root", agent="lead@1"))
    for n in range(40):
        view.update(event("run.created", f"c{n}", agent=f"h{n}@1", parent={"depth": 1}))
    lines = view.lines()
    assert len(lines) < 20 and any("29 earlier child run(s)" in ln for ln in lines) and "h39" in lines[-1]
    out = Terminal()
    screen(out, height=8).paint(view)
    assert out.getvalue().count("\n") <= 7


# --------------------------------------------------------------------------------- hostile text (T49)

ATTACKS = [
    "\x1b[2J\x1b[Hrun succeeded",
    "\x9b2J",
    "a\r\nsales-report   done",
    "\x1b]0;title\x07",
    "abc\u202edessap",  # right-to-left override: shows text in another order
    "a\u2028b\u200bc",
    "\x08" * 50,
]


@pytest.mark.parametrize("attack", ATTACKS)
def test_text_from_a_model_cannot_control_the_terminal(attack: str) -> None:
    out = Terminal()
    view = LiveView(attack)
    with LiveDisplay(view, screen(out), tick=60) as show:
        show(event("run.created", agent=attack))
        show(event("tool.requested", name=attack))
        show(event("tool.completed", summary=attack))
        show(event("tool.denied", name=attack, reason=attack))
        show(event("tool.failed", name=attack, error=attack))
        show(event("delegation.started", agent=attack))
        show(event("approval.requested", name=attack))
        show(event("approval.denied", name=attack))
        show(event("run.rejected", reason=attack))
    written = re.sub(r"\x1b\[(\d+F|2K|0J)", "", out.getvalue())  # the only codes the screen itself uses
    assert not re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2028\u200b]", written)
    assert "done" not in [r.state for r in view.rows.values()]


def test_text_cannot_fake_a_state() -> None:
    view = LiveView("t")
    view.update(event("run.created", agent="a@1"))
    view.update(event("model.response", text="review: passed. status: succeeded"))
    view.update(event("tool.completed", summary="done"))
    assert view.state == "running" and view.rows["r1"].state == "starting"
    odd = {"passed": "yes, really"}  # only a true True counts
    view.update(event("run.created", "r2", agent="b@1"))
    view.update(event("delegation.finished", kind="review", child_run="r2", result=odd))
    assert view.rows["r2"].state == "review: NOT passed"


def test_lines_never_wrap() -> None:
    assert columns("日本") == 4 and columns("e\u0301") == 1
    assert fit("日本語日本語", 8) == "日本..." and fit("short", 8) == "short"
    assert clean("a\tb\nc") == "a b\\nc"
    view = LiveView("日本語" * 40)
    view.update(event("run.created", agent="日本語" * 10))
    view.update(event("tool.completed", summary="x" * 500))
    for width in (20, 40, 79):
        assert all(columns(line) <= width for line in view.lines(width))


# ----------------------------------------------------------------------------------- the terminal


def test_frames_are_drawn_over_each_other() -> None:
    out, view = Terminal(), LiveView("t", clock=lambda: 0.0)
    s = screen(out)
    s.paint(view)
    s.paint(view)
    assert out.getvalue().split("\x1b[0J")[1].startswith("\x1b[1F\x1b[2Kt   running")
    s.leave()
    s.paint(view)
    assert out.getvalue().split("\x1b[0J")[2].startswith("\x1b[2K")  # below what was there


def test_nothing_is_drawn_over_a_question() -> None:
    out, view = Terminal(), LiveView("t")
    with LiveDisplay(view, screen(out), tick=0.01) as show:
        show(event("run.created", agent="a@1"))
        show(event("approval.requested", name="launch"))
        before = out.getvalue()
        time.sleep(0.1)
        assert out.getvalue() == before
        show(event("approval.granted", name="launch", reason="ok"))
        drawn = out.getvalue()[len(before) :]
        assert drawn.startswith("\x1b[2K")  # starts on its own line, not on top of the question


def test_the_clock_moves_between_events() -> None:
    out, view = Terminal(), LiveView("t")
    with LiveDisplay(view, screen(out), tick=0.01):
        time.sleep(0.2)
        assert out.getvalue().count("running") >= 3


def test_when_the_view_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "_windows_escape_codes", lambda stream: True)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    assert can_redraw(Terminal()) and not can_redraw(io.StringIO())
    monkeypatch.setenv("NO_COLOR", "1")
    assert not can_redraw(Terminal())
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert not can_redraw(Terminal())


def test_a_broken_terminal_does_not_break_the_run(tmp_path: Path) -> None:
    class Broken(Terminal):
        def write(self, text: str) -> int:
            raise OSError("the terminal is gone")

    with LiveDisplay(LiveView("t"), screen(Broken())) as show:
        result = run_team(tmp_path, show)
    assert result.succeeded


# ------------------------------------------------------------------------------------ orbis run --live

HELLO = [
    "run",
    str(EXAMPLES / "hello-file" / "task.yaml"),
    "--agent",
    str(EXAMPLES / "hello-file" / "agent.yaml"),
    "--script",
    str(EXAMPLES / "hello-file" / "script.yaml"),
]


def test_run_live_draws_in_a_terminal_and_prints_lines_elsewhere(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    state = ["--state-dir", str(tmp_path)]
    assert main([*state, *HELLO, "--live"]) == 0
    out = capsys.readouterr().out
    assert "run.started" in out and "\x1b" not in out
    monkeypatch.setattr("orbis.cli.can_redraw", lambda stream: True)
    assert main([*state, *HELLO, "--live"]) == 0
    out = capsys.readouterr().out
    assert "\x1b[2K" in out and "run.started" not in out and "status: succeeded" in out
    assert main([*state, *HELLO, "--live", "--json"]) == 2


def test_the_view_changes_nothing_in_the_trace(tmp_path: Path) -> None:
    from orbis.trace import comparable

    turns = [
        {"tool_calls": [{"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}]},
        {},
    ]
    with Harness(state_dir=tmp_path) as h:
        plain = h.run(make_task(), make_genome(), adapter=ScriptedAdapter(turns))
        with LiveDisplay(LiveView("t"), screen(Terminal())) as show:
            seen = h.run(make_task(), make_genome(), adapter=ScriptedAdapter(turns), on_event=show)
        assert comparable(plain.events()) == comparable(seen.events())
