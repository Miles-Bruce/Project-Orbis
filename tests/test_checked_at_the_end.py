"""An agent that runs out of turns, tool calls or budget may have done its work and only not said so. Its
work is checked then too. Only the checks decide, as always, and a run that went over a limit still
doesn't pass."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from orbis.context import nearly_out
from orbis.harness import Harness, RunResult
from orbis.models.recording import ReplayAdapter, request_hash
from orbis.models.scripted import ScriptedAdapter
from orbis.trace import summarize

from .conftest import make_genome, make_task
from .test_delegation import DONE, turn, write
from .test_genesis import Genesis, events, piece, team, told, works
from .test_review import READ, Reviewed, detail, verdict

RIGHT = turn(write("out.txt", "right"))
WRONG = turn(write("out.txt", "wrong"))
IS_RIGHT = [{"type": "file_equals", "path": "out.txt", "expected": "right"}]


def go(tmp_path: Path, turns: list[Any], **limits: Any) -> tuple[RunResult, list[Any]]:
    task = make_task(verification=IS_RIGHT, limits={"max_steps": 2, "max_attempts": 2, **limits})
    with Harness(state_dir=tmp_path / "state") as h:
        result = h.run(task, make_genome(), adapter=ScriptedAdapter(turns), record=True)
        return result, result.events()


@pytest.mark.parametrize("limits", [{}, {"max_steps": 9, "max_tool_calls": 2}])
def test_right_work_passes_although_the_agent_never_said_so(tmp_path: Path, limits: dict[str, int]) -> None:
    result, trace = go(tmp_path, [WRONG, RIGHT, WRONG], **limits)
    assert result.succeeded and result.exit_code == 0 and result.reason == ""
    assert result.note.startswith("the agent did not finish by itself (") and "limit of 2" in result.note
    kinds = [e.type for e in trace if not e.type.startswith(("checkpoint", "tool", "model", "budget"))]
    end = ["limit.exceeded", "verification.started", "verification.result", "run.finished"]
    assert kinds[-4:] == end and "agent.claimed_done" not in kinds
    said = [summarize(e) for e in trace[-3:]]
    assert "although the agent did not finish" in said[0] and "did not finish by itself" in said[2]


def test_wrong_work_still_ends_at_the_limit_and_says_what_is_wrong(tmp_path: Path) -> None:
    result, trace = go(tmp_path, [RIGHT, WRONG])
    assert result.status == "budget_exceeded" and result.exit_code == 3 and result.note == ""
    assert result.reason.startswith("step limit of 2 reached; ORBIS checked the work anyway")
    assert "file_equals" in result.reason and [c.passed for c in result.checks] == [False]
    assert "note" not in trace[-1].payload


def test_it_also_counts_after_a_failed_try(tmp_path: Path) -> None:
    result, trace = go(tmp_path, [WRONG, DONE, RIGHT], max_steps=3)
    assert result.succeeded and result.note
    tries = [e.payload for e in trace if e.type == "verification.result"]
    assert [(p["attempt"], p["passed"]) for p in tries] == [(1, False), (2, True)]


def test_a_run_that_went_over_a_limit_does_not_pass(tmp_path: Path) -> None:
    over = {**RIGHT, "input_tokens": 9000, "output_tokens": 200}
    result, trace = go(tmp_path, [over], max_steps=9, max_tokens=8000)
    assert result.reason == "token limit of 8000 exceeded" and not result.checks
    assert not [e for e in trace if e.type == "verification.started"]


def test_a_replay_ends_the_same_and_an_old_recording_as_it_did_then(tmp_path: Path) -> None:
    result, _ = go(tmp_path, [WRONG, RIGHT])
    assert result.recording is not None
    task = make_task(verification=IS_RIGHT, limits={"max_steps": 2, "max_attempts": 2})
    with Harness(state_dir=tmp_path / "again") as h:
        again = h.run(task, make_genome(), adapter=ReplayAdapter.from_file(result.recording))
    assert again.succeeded and again.note == result.note

    # As 0.8.0 recorded it: other words before the last turn, and no check after it.
    lines = [json.loads(ln) for ln in result.recording.read_text(encoding="utf-8").splitlines()]
    assert lines[0].pop("checks_at_limits") is True
    for entry in lines[1:]:
        for message in entry["request"]["messages"]:
            if message.get("note"):
                message["note"] = nearly_out(1, 99, before_0_9=True)
        entry["request_hash"] = request_hash(entry["request"])
    assert "without your work being checked" in json.dumps(lines)
    with Harness(state_dir=tmp_path / "old") as h:
        old = h.run(task, make_genome(), adapter=ReplayAdapter.from_records(lines))
    assert (old.status, old.reason) == ("budget_exceeded", "step limit of 2 reached")


def test_a_reviewer_still_has_to_finish(tmp_path: Path) -> None:
    unfinished = {"agent": "reviewer", "turns": [turn(READ), turn(verdict("pass")), *[turn(READ)] * 60]}
    result = Reviewed(tmp_path).run([turn(write("out.txt", "hi")), DONE], [unfinished])
    assert result.status == "failed" and "its run ended budget_exceeded" in detail(result)


def test_a_review_is_part_of_the_last_check(tmp_path: Path) -> None:
    says = {"agent": "reviewer", "turns": [turn(READ), turn(verdict("fail", "Too short.")), DONE]}
    limits = {"max_steps": 40, "max_tool_calls": 1, "max_attempts": 1}
    result = Reviewed(tmp_path).run(
        [turn(write("out.txt", "hi")), turn(write("out.txt", "x"))], [says], limits=limits
    )
    assert result.status == "budget_exceeded" and not result.checks[0].passed


def test_a_team_goes_on_with_right_work_and_the_planner_hears_how_it_ended(tmp_path: Path) -> None:
    g = Genesis(tmp_path)
    busy = [turn(write("a.txt", str(i))) for i in range(60)]
    result = g.run(
        [turn(team(piece("a"), piece("out", needs=["a"]))), DONE], [works("a", *busy), works("out")]
    )
    assert result.succeeded and not result.note
    first, second = told(g)["pieces"]
    assert first["status"] == second["status"] == "succeeded"
    assert "did not finish by itself" in first["reason"] and second["reason"] == ""
    assert [e["status"] for e in events(result, "delegation.finished")] == ["succeeded"] * 2


def test_the_command_line_and_the_page_say_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from orbis.cli import _report
    from orbis.page import show_task

    with Harness(state_dir=tmp_path / "state") as h:
        task = make_task(verification=IS_RIGHT, limits={"max_steps": 1})
        result = h.run(task, make_genome(), adapter=ScriptedAdapter([RIGHT]))
        _report(result, False)
        assert "note: the agent did not finish by itself" in capsys.readouterr().out
        _report(result, True)
        assert json.loads(capsys.readouterr().out)["note"] == result.note
        shown = show_task(h.store, result.run_id)
    assert shown["tone"] == "good" and shown["agents"][0]["note"] == result.note
    assert "its work anyway" in json.dumps(shown)
