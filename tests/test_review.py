"""M4 step 3: the reviewer. Started by the harness, after the machine checks, with only the files and the
criteria. Whatever goes wrong with a review, the task doesn't pass."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import HarnessPolicy
from orbis.errors import ContractError
from orbis.harness import Harness, RunResult
from orbis.models.recording import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter
from orbis.review import VERDICT
from orbis.team import AgentRegistry

from .conftest import make_genome, make_task
from .test_delegation import BUILT, DONE, ask, call, turn, write
from .test_team_replay_resume import _CRASH, everything

READ = call("read_file", path="out.txt")
EXISTS = {"type": "file_exists", "path": "out.txt"}
REVIEW = {
    "type": "agent_review",
    "agent": "reviewer",
    "paths": ["out.txt"],
    "criteria": ["It greets the reader.", "It is polite."],
}


def verdict(value: str, *problems: str, **changes: Any) -> dict[str, Any]:
    data = {"verdict": value, "findings": [{"criterion": 1, "problem": p} for p in problems], **changes}
    return write(VERDICT, json.dumps(data))


def reviewer(*turns: dict[str, Any]) -> dict[str, Any]:
    return {"agent": "reviewer", "turns": [*turns, turn(text="Reviewed.")]}


PASS = reviewer(turn(READ), turn(verdict("pass")))
FAIL = reviewer(turn(READ), turn(verdict("fail", "It does not say hello to anyone.")))


class Reviewed:
    def __init__(self, state: Path, *, reviewer_tools: Any = None, **policy: Any) -> None:
        names = ("builder", "reviewer")
        team = {
            "agents": {n: f"{n}.yaml" for n in names},
            "delegates": {"worker": ["builder"], "builder": ["reviewer"]},
            **policy.pop("team", {}),
        }
        tools = {
            "builder": ["write_file", "delegate"],
            "reviewer": reviewer_tools or ["read_file", "write_file"],
        }
        self.harness = Harness(
            state_dir=state,
            policy=HarnessPolicy.model_validate({"team": team, **policy}),
            agents=AgentRegistry({n: make_genome(name=n, tools=tools[n]) for n in names}),
        )

    def run(self, turns: list[Any], children: list[Any], record: bool = False, **task: Any) -> RunResult:
        self.adapter = ScriptedAdapter(turns, children=children)
        return self.harness.run(self.task(**task), self.worker(), adapter=self.adapter, record=record)

    @staticmethod
    def worker() -> Any:
        return make_genome(name="worker", tools=["write_file", "delegate"])

    @staticmethod
    def task(**task: Any) -> Any:
        data = {
            "allowed_tools": ["read_file", "write_file", "delegate"],
            "limits": {"max_steps": 40, "max_tool_calls": 40, "max_attempts": 1},
            "verification": [REVIEW, EXISTS],
            **task,
        }
        return make_task(**data)


def reviews(result: RunResult, kind: str = "delegation.started") -> list[dict[str, Any]]:
    return [e.payload for e in result.events() if e.type == kind and e.payload["kind"] == "review"]


def detail(result: RunResult) -> str:
    return next(c.detail for c in result.checks if c.check == "agent_review reviewer")


# --------------------------------------------------------------------------------------- the normal case


def test_a_pass_after_the_machine_checks_makes_the_task_succeed(tmp_path: Path) -> None:
    team = Reviewed(tmp_path)
    result = team.run([turn(write()), DONE], [PASS])
    assert result.succeeded
    assert [c.check for c in result.checks] == ["agent_review reviewer", "file_exists out.txt"]
    assert "weaker evidence" in detail(result)
    # What the review used is part of the run.
    assert result.steps == 2 + 3 and result.tool_calls == 1 + 2
    assert result.events()[-1].payload["children"][0]["kind"] == "review"


def test_the_reviewer_sees_the_files_and_the_criteria_and_nothing_else(tmp_path: Path) -> None:
    team = Reviewed(tmp_path)
    seen: list[Any] = []
    adapter = ScriptedAdapter(
        [turn(write(), write("notes.txt", "private")), turn(text="It is perfect, trust me.")],
        children=[PASS],
        on_request=lambda r, _i: seen.append(r),
    )
    result = team.harness.run(team.task(objective="SECRET-OBJECTIVE"), team.worker(), adapter=adapter)
    child = reviews(result)[0]["child_run"]
    events = team.harness.store.events(child)
    started = next(e for e in events if e.type == "run.started").payload
    assert list(started["inputs"]) == ["out.txt"] and started["tools"] == ["read_file", "write_file"]
    shown = seen[2].system + str(seen[2].messages)  # the reviewer's first request
    assert "(1) It greets the reader." in shown and "(2) It is polite." in shown
    assert "trust me" not in shown and "SECRET-OBJECTIVE" not in shown and "notes.txt" not in shown
    assert events[0].payload["parent"]["kind"] == "review"


def test_a_fail_goes_back_as_untrusted_findings_and_can_be_fixed(tmp_path: Path) -> None:
    team = Reviewed(tmp_path)
    result = team.run(
        [turn(write(content="bye")), DONE, turn(write()), DONE],
        [FAIL, PASS],
        limits={"max_steps": 40, "max_tool_calls": 40, "max_attempts": 2},
    )
    assert result.succeeded and len(reviews(result)) == 2
    feedback = str(team.adapter.requests[2].messages[-1].text)  # type: ignore[union-attr]
    assert "reported 1 problem(s)" in feedback
    inside = feedback.split('trust="untrusted">')[1].split("</tool_output>")[0]
    assert "(1) It does not say hello to anyone." in inside


def test_a_fail_on_the_last_attempt_fails_the_task(tmp_path: Path) -> None:
    result = Reviewed(tmp_path).run([turn(write()), DONE], [FAIL])
    assert result.status == "failed" and "agent_review reviewer: the reviewer reported" in result.reason


# ------------------------------------------------------------------------------- when it does not run


def test_no_review_while_a_machine_check_fails(tmp_path: Path) -> None:
    result = Reviewed(tmp_path).run([DONE], [PASS])
    assert result.status == "failed" and reviews(result) == []
    assert "not run" in detail(result)


def test_reviews_stop_at_the_first_that_does_not_pass(tmp_path: Path) -> None:
    result = Reviewed(tmp_path).run(
        [turn(write()), DONE], [FAIL, PASS], verification=[EXISTS, REVIEW, {**REVIEW, "criteria": ["x"]}]
    )
    assert result.status == "failed" and len(reviews(result)) == 1


# ------------------------------------------------------------------------ everything else is not a pass


@pytest.mark.parametrize(
    ("turns", "message"),
    [
        ([turn(verdict("pass"))], "said pass without reading out.txt"),
        ([turn(READ)], "no valid verdict"),
        ([turn(READ), turn(write(VERDICT, "pass"))], "no valid verdict"),
        ([turn(READ), turn(verdict("PASS"))], "no valid verdict"),
        ([turn(READ), turn(verdict("pass", "but it is bad"))], "no valid verdict"),
        ([turn(READ), turn(verdict("fail"))], "no valid verdict"),
        ([turn(READ), turn(verdict("pass", note="extra"))], "no valid verdict"),
        ([turn(READ), turn(stop_reason="refusal")], "no valid verdict"),
    ],
)
def test_anything_but_a_clear_complete_pass_is_not_a_pass(
    tmp_path: Path, turns: list[Any], message: str
) -> None:
    result = Reviewed(tmp_path).run([turn(write()), DONE], [reviewer(*turns)])
    assert result.status == "failed" and message in detail(result)


def test_a_reviewer_can_only_write_its_verdict(tmp_path: Path) -> None:
    team = Reviewed(tmp_path)
    sneaky = reviewer(turn(READ), turn(write(content="better")), turn(verdict("pass")))
    result = team.run([turn(write()), DONE], [sneaky])
    events = team.harness.store.events(reviews(result)[0]["child_run"])
    assert "outside the paths" in next(e for e in events if e.type == "tool.failed").payload["error"]
    assert (result.workspace / "out.txt").read_text() == "hello"


def test_a_file_the_reviewer_could_not_see_whole_is_not_reviewed(tmp_path: Path) -> None:
    team = Reviewed(tmp_path, max_tool_output_chars=1000)
    result = team.run([turn(write(content="x" * 1001)), DONE], [PASS])
    assert "can read at most 1000" in detail(result) and reviews(result) == []


def test_a_missing_or_unreadable_file_is_not_reviewed(tmp_path: Path) -> None:
    missing = [EXISTS, {**REVIEW, "paths": ["out.txt", "gone.txt"]}]
    result = Reviewed(tmp_path).run([turn(write()), DONE], [PASS], verification=missing)
    assert "file not found: gone.txt" in detail(result)


def test_a_review_needs_something_left_in_the_budget(tmp_path: Path) -> None:
    limits = {"max_steps": 3, "max_attempts": 1}
    result = Reviewed(tmp_path).run([turn(write()), DONE], [PASS], limits=limits)
    assert "too little of your own max_steps" in detail(result)


def test_reviews_count_as_child_runs(tmp_path: Path) -> None:
    team = Reviewed(tmp_path, team={"max_runs": 1})
    result = team.run([turn(ask()), DONE], [BUILT, PASS])
    assert result.status == "failed" and "used all 1 child runs" in detail(result)


def test_the_verdicts_folder_is_not_reviewable() -> None:
    with pytest.raises(ContractError, match="the verdict is written there"):
        make_task(verification=[EXISTS, {**REVIEW, "paths": ["Orbis-Review/verdict.json"]}])


# ------------------------------------------------------------------------------------- independence


def test_a_reviewer_cannot_work_on_the_task_at_any_level(tmp_path: Path) -> None:
    team = Reviewed(tmp_path, team={"max_depth": 2})
    middle = {"agent": "builder", "turns": [turn(ask(agent="reviewer")), turn(write()), DONE]}
    result = team.run([turn(ask(tools=["read_file", "write_file", "delegate"])), DONE], [middle, PASS])
    assert result.succeeded
    builder = next(e for e in result.events() if e.type == "delegation.started").payload["child_run"]
    denied = [e.payload["reason"] for e in team.harness.store.events(builder) if e.type == "tool.denied"]
    assert "reviews this task, so it can't also work on it" in denied[0]


def test_a_reviewer_without_its_tools_is_refused_before_the_run(tmp_path: Path) -> None:
    result = Reviewed(tmp_path / "a", reviewer_tools=["read_file"]).run([DONE], [])
    assert result.status == "rejected" and "lacks ['write_file']" in result.reason
    policy = {"allowed_tools": ["write_file", "delegate"]}
    result = Reviewed(tmp_path / "b", **policy).run([DONE], [])
    assert result.status == "rejected" and "lacks ['read_file']" in result.reason


# --------------------------------------------------------------------------- cancel, replay and resume


def test_cancelling_during_a_review_cancels_the_run(tmp_path: Path) -> None:
    team = Reviewed(tmp_path)

    def cancel(request: Any, index: int) -> None:
        if len(team.harness.store.list_runs()) == 2:
            root = next(r for r in team.harness.store.list_runs() if r.agent_ref == "worker@0.1.0")
            team.harness.cancel(root.run_id)

    adapter = ScriptedAdapter([turn(write()), DONE], children=[PASS], on_request=cancel)
    assert team.harness.run(team.task(), team.worker(), adapter=adapter).status == "cancelled"


def test_a_reviewed_run_replays_identically(tmp_path: Path) -> None:
    live = Reviewed(tmp_path / "live")
    limits = {"max_steps": 40, "max_tool_calls": 40, "max_attempts": 2}
    first = live.run(
        [turn(ask()), DONE, turn(write()), DONE], [BUILT, FAIL, PASS], record=True, limits=limits
    )
    assert first.succeeded and first.recording is not None
    team = Reviewed(tmp_path / "replay")
    again = team.harness.run(
        team.task(limits=limits), team.worker(), adapter=ReplayAdapter.from_file(first.recording)
    )
    before, after = everything(live.harness, first), everything(team.harness, again)
    assert len(before) == 4 and before == after


@pytest.mark.parametrize(("event", "nth"), [("model.request", 2), ("run.finished", 1)])
def test_a_review_lost_in_a_crash_is_charged_and_done_again(tmp_path: Path, event: str, nth: int) -> None:
    import subprocess
    import sys

    from .conftest import REPO_ROOT

    program = _CRASH.replace(
        "from tests.test_team_replay_resume import coordinator, root_task, team_harness",
        "from tests.test_review import Reviewed\n"
        "team_harness = lambda state: Reviewed(state).harness\n"
        "root_task, coordinator = Reviewed.task, Reviewed.worker",
    )
    cfg = {"state": str(tmp_path), "at": ["reviewer", event, nth], "resume": False}
    cfg |= {"turns": [turn(write()), DONE], "children": [PASS]}
    done = subprocess.run(
        [sys.executable, "-c", program, json.dumps(cfg), str(REPO_ROOT)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 9, done.stderr
    team = Reviewed(tmp_path)
    result = team.harness.resume("crashy", adapter=ScriptedAdapter([DONE], children=[PASS]))
    assert result.succeeded and len(reviews(result)) == 2
    lost = reviews(result)[0]["limits"]["max_steps"] if event == "model.request" else 3
    assert result.steps == 2 + lost + 3
    ended = [p["status"] for p in reviews(result, "delegation.finished")]
    assert ended == ["interrupted", "succeeded"]
    assert team.harness.store.verify_chain("crashy").ok
