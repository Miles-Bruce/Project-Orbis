"""M4 step 2: one recording replays a whole team, and a crash inside a team loses no budget and repeats no
work. As in test_resume.py, every crash is real: the process is killed at an exact trace event."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import HarnessPolicy
from orbis.errors import ModelError, ResumeRefused
from orbis.harness import Harness, RunResult
from orbis.models.recording import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter
from orbis.team import AgentRegistry
from orbis.trace import comparable

from .conftest import REPO_ROOT, make_genome, make_task
from .test_delegation import BUILT, DONE, ask, turn, write

TOOLS = ["read_file", "write_file", "delegate"]
LIMITS = {"max_steps": 20, "max_tool_calls": 20, "max_cost_usd": 1.0, "max_attempts": 1}


def team_harness(state: Path, purpose: str = "Builds.", **settings: Any) -> Harness:
    team = {
        "agents": {"builder": "builder.yaml", "checker": "checker.yaml"},
        "delegates": {"coordinator": ["builder"], "builder": ["checker"]},
        "max_depth": 2,
        **settings,
    }
    agents = {n: make_genome(name=n, purpose=purpose, tools=TOOLS) for n in ("builder", "checker")}
    policy = HarnessPolicy.model_validate(
        {
            "team": team,
            "prices": {"scripted/scripted": {"input_per_mtok": 1, "output_per_mtok": 5}},
        }
    )
    return Harness(state_dir=state, policy=policy, agents=AgentRegistry(agents))


def coordinator() -> Any:
    return make_genome(name="coordinator", tools=TOOLS)


def root_task(**changes: Any) -> Any:
    return make_task(**{"allowed_tools": TOOLS, "limits": LIMITS, **changes})


# ---------------------------------------------------------------------------------- record and replay

DEEP = [turn(ask(tools=TOOLS)), turn(write()), DONE]
CHILDREN = [
    {"agent": "builder", "turns": [turn(ask(agent="checker")), DONE]},
    {"agent": "checker", "turns": BUILT["turns"]},
]


def everything(h: Harness, result: RunResult) -> list[Any]:
    """The comparable events of every run of a team, depth first."""
    out: list[Any] = [comparable(result.events())]
    for e in result.events():
        if e.type == "delegation.started":
            out += _below(h, e.payload["child_run"])
    return out


def _below(h: Harness, run_id: str) -> list[Any]:
    events = h.store.events(run_id)
    out: list[Any] = [comparable(events)]
    for e in events:
        if e.type == "delegation.started":
            out += _below(h, e.payload["child_run"])
    return out


def record(tmp_path: Path) -> tuple[Harness, RunResult]:
    h = team_harness(tmp_path / "live")
    adapter = ScriptedAdapter(DEEP, children=CHILDREN)
    result = h.run(root_task(), coordinator(), adapter=adapter, record=True)
    assert result.succeeded and result.recording is not None
    return h, result


def test_one_recording_replays_the_whole_team_identically(tmp_path: Path) -> None:
    live, first = record(tmp_path)
    assert first.recording is not None
    h = team_harness(tmp_path / "replay")
    again = h.run(root_task(), coordinator(), adapter=ReplayAdapter.from_file(first.recording))
    assert again.succeeded
    before, after = everything(live, first), everything(h, again)
    assert len(before) == 3  # the root, its helper and the helper's helper
    assert before == after


def test_a_helper_that_changed_is_a_divergence(tmp_path: Path) -> None:
    _, first = record(tmp_path)
    assert first.recording is not None
    h = team_harness(tmp_path / "replay", purpose="Builds differently.")
    again = h.run(root_task(), coordinator(), adapter=ReplayAdapter.from_file(first.recording))
    assert again.status == "failed" and "replay diverged" in again.reason


def test_a_replay_never_makes_up_a_child_run(tmp_path: Path) -> None:
    _, first = record(tmp_path)
    assert first.recording is not None
    lines = [ln for ln in first.recording.read_text(encoding="utf-8").splitlines() if '"child_run"' not in ln]
    cut = tmp_path / "cut.jsonl"
    cut.write_text("\n".join(lines), encoding="utf-8")
    again = team_harness(tmp_path / "replay").run(
        root_task(), coordinator(), adapter=ReplayAdapter.from_file(cut)
    )
    assert again.status == "failed" and "diverged at child run 1: recorded none" in again.reason


def test_a_damaged_child_recording_is_refused(tmp_path: Path) -> None:
    replay = ReplayAdapter(
        {"provider": "scripted", "model": "scripted"},
        [],
        extras={"child_run": [{"agent": "builder", "records": "x"}, {"agent": "builder", "records": [{}]}]},
    )
    with pytest.raises(Exception, match="no valid recording"):
        replay.for_child("builder")
    with pytest.raises(Exception, match="not an ORBIS recording"):
        replay.for_child("builder")


def test_scripts_with_children_load_from_a_file(tmp_path: Path) -> None:
    file = tmp_path / "script.yaml"
    file.write_text(json.dumps({"orbis_script": "1", "turns": DEEP, "children": CHILDREN}), encoding="utf-8")
    adapter = ScriptedAdapter.from_file(file)
    result = team_harness(tmp_path / "state").run(root_task(), coordinator(), adapter=adapter)
    assert result.succeeded
    with pytest.raises(ModelError, match="no turns for a child run"):
        adapter.for_child("builder")  # each child's turns are used once


# ------------------------------------------------------------------------------------ crash and resume

_CRASH = """
import json, os, sys
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from orbis.models.scripted import ScriptedAdapter
from tests.test_team_replay_resume import coordinator, root_task, team_harness
cfg = json.loads(sys.argv[1])

def crash(event):
    agent = agents.setdefault(event.run_id, str(event.payload.get("agent", "")).split("@")[0])
    if [agent, event.type] == cfg["at"][:2]:
        cfg["at"][2] -= 1
        if cfg["at"][2] == 0:
            os._exit(9)

agents = {}
adapter = ScriptedAdapter(cfg["turns"], children=cfg["children"])
h = team_harness(Path(cfg["state"]))
if cfg["resume"]:
    h.resume("crashy", adapter=adapter, on_event=crash)
else:
    h.run(root_task(), coordinator(), adapter=adapter, run_id="crashy", on_event=crash)
raise SystemExit("the run finished without reaching the crash point")
"""


def crash(
    state: Path,
    agent: str,
    event: str,
    nth: int = 1,
    turns: Any = None,
    children: Any = None,
    again: bool = False,
) -> None:
    """Run (or resume) the usual team in another process and kill it at the nth such event of that agent's
    run."""
    cfg = {
        "state": str(state),
        "at": [agent, event, nth],
        "turns": turns or [turn(ask()), DONE],
        "children": children or [BUILT],
        "resume": again,
    }
    done = subprocess.run(
        [sys.executable, "-c", _CRASH, json.dumps(cfg), str(REPO_ROOT)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 9, done.stderr


def resume(h: Harness, turns: list[Any], children: Any = (), approver: Any = None) -> Any:
    adapter = ScriptedAdapter(turns, children=children)
    return h.resume("crashy", adapter=adapter, approver=approver), adapter


def started(h: Harness) -> dict[str, Any]:
    payload: dict[str, Any] = next(
        e.payload for e in h.store.events("crashy") if e.type == "delegation.started"
    )
    return payload


def told(adapter: ScriptedAdapter) -> str:
    text: str = adapter.requests[0].messages[-1].results[0].content  # type: ignore[union-attr]
    return text


def test_a_helper_cut_short_is_charged_its_whole_slice(tmp_path: Path) -> None:
    crash(tmp_path, "builder", "model.request", 2)
    h = team_harness(tmp_path)
    result, adapter = resume(h, [turn(write()), DONE])
    assert result.succeeded  # the coordinator did the work itself
    slice_ = started(h)["limits"]
    assert result.steps == 1 + slice_["max_steps"] + 2
    assert result.tool_calls == 1 + slice_["max_tool_calls"] + 1
    assert result.total_tokens > slice_["max_tokens"] and result.cost_usd > slice_["max_cost_usd"]
    assert result.cost_conservative
    assert '"status": "interrupted"' in told(adapter) and "None of its files were copied" in told(adapter)
    ended = [e.payload["status"] for e in result.events() if e.type == "delegation.finished"]
    assert ended == ["interrupted"]
    assert result.events()[-1].payload["children"][0]["status"] == "interrupted"
    assert h.store.get_run(started(h)["child_run"]).status == "interrupted"
    assert h.store.verify_chain("crashy").ok


@pytest.mark.parametrize("yes", [True, False])
def test_a_helper_cut_short_is_not_started_again_without_a_person(tmp_path: Path, yes: bool) -> None:
    crash(tmp_path, "builder", "model.request", 1)
    h = team_harness(tmp_path)
    result, _ = resume(h, [turn(ask()), DONE], [BUILT], approver=lambda request: yes)
    runs = sum(e.type == "delegation.started" for e in result.events())
    assert (result.status, runs) == (("succeeded", 2) if yes else ("failed", 1))


def test_a_helper_that_never_called_a_model_costs_nothing(tmp_path: Path) -> None:
    crash(tmp_path, "coordinator", "delegation.started")
    result, _ = resume(team_harness(tmp_path), [turn(write()), DONE])
    assert result.succeeded and result.steps == 1 + 2 and not result.cost_conservative


def test_a_delegation_that_had_not_started_is_simply_done(tmp_path: Path) -> None:
    crash(tmp_path, "coordinator", "tool.requested")
    result, _ = resume(team_harness(tmp_path), [DONE], [BUILT])
    assert result.succeeded and result.tool_calls == 1 + 1


def test_a_finished_helper_is_charged_what_it_used(tmp_path: Path) -> None:
    """Killed after the child ended, before its caller wrote that down."""
    crash(tmp_path, "builder", "run.finished")
    h = team_harness(tmp_path)
    result, _ = resume(h, [turn(write()), DONE])
    assert result.succeeded and result.steps == 1 + 2 + 2
    slice_ = started(h)["limits"]
    assert result.total_tokens < slice_["max_tokens"]


@pytest.mark.parametrize("event", ["delegation.finished", "tool.completed"])
def test_files_of_a_finished_helper_still_arrive(tmp_path: Path, event: str) -> None:
    crash(tmp_path, "coordinator", event)
    out = tmp_path / "runs" / "crashy" / "workspace" / "out.txt"
    assert out.exists() == (event == "tool.completed")
    h = team_harness(tmp_path)
    result, adapter = resume(h, [turn(ask()), DONE])
    assert result.succeeded and out.read_text() == "hello"
    assert "I wrote it." in told(adapter) and result.steps == 1 + 2 + 2
    denied = [e.payload["reason"] for e in result.events() if e.type == "tool.denied"]
    assert len(denied) == 1 and "already asked for exactly this" in denied[0]


def test_changed_files_stop_the_resume(tmp_path: Path) -> None:
    crash(tmp_path, "coordinator", "delegation.finished")
    h = team_harness(tmp_path)
    h.recover()
    child = tmp_path / "runs" / started(h)["child_run"] / "workspace" / "out.txt"
    child.write_text("HELLO", encoding="utf-8")
    with pytest.raises(ResumeRefused, match="no longer the file the helper builder handed in"):
        resume(h, [DONE])
    child.write_text("hello", encoding="utf-8")
    mine = tmp_path / "runs" / "crashy" / "workspace" / "out.txt"
    mine.write_text("mine", encoding="utf-8")
    with pytest.raises(ResumeRefused, match="changed after its last checkpoint"):
        resume(h, [DONE])
    assert h.store.get_run("crashy").status == "interrupted" and mine.read_text() == "mine"


def test_a_crash_two_levels_down_charges_the_middle_slice_once(tmp_path: Path) -> None:
    crash(tmp_path, "checker", "model.request", turns=[turn(ask(tools=TOOLS)), DONE], children=CHILDREN)
    h = team_harness(tmp_path, max_runs=2)
    with pytest.raises(ResumeRefused, match="operator policy"):
        resume(h, [DONE])
    h = team_harness(tmp_path)
    result, _ = resume(h, [turn(write()), DONE])
    assert result.succeeded and result.steps == 1 + started(h)["limits"]["max_steps"] + 2


def test_a_child_is_not_resumed_on_its_own(tmp_path: Path) -> None:
    crash(tmp_path, "builder", "model.request", 1)
    h = team_harness(tmp_path)
    h.recover()
    with pytest.raises(ResumeRefused, match="Resume the root run instead: crashy"):
        h.resume(started(h)["child_run"], adapter=ScriptedAdapter([DONE]))


def test_a_changed_agent_file_stops_the_resume(tmp_path: Path) -> None:
    crash(tmp_path, "builder", "model.request", 1)
    with pytest.raises(ResumeRefused, match="agent file of the run's team"):
        resume(team_harness(tmp_path, purpose="Something else."), [DONE])


@pytest.mark.parametrize("event", ["delegation.finished", "checkpoint.saved", "model.request"])
def test_a_run_interrupted_twice_charges_the_helper_once(tmp_path: Path, event: str) -> None:
    crash(tmp_path, "builder", "model.request", 1)
    crash(
        tmp_path, "", event, turns=[turn(write()), DONE], again=True
    )  # "": a resumed run has no first event
    h = team_harness(tmp_path)
    result, _ = resume(h, [turn(write()), DONE])
    assert result.succeeded
    lost_turn = 1 if event == "model.request" else 0
    assert result.steps == 1 + started(h)["limits"]["max_steps"] + lost_turn + 2
    children = result.events()[-1].payload["children"]
    assert [c["status"] for c in children] == ["interrupted"]
