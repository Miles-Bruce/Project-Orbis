"""M4: the delegate tool. A helper gets a slice, never a power its caller's task lacks, and every rule that
stops a team from growing, looping or overspending is tried here."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from orbis.approvals import ApprovalDecision, ApprovalRequest
from orbis.contracts import HarnessPolicy
from orbis.harness import Harness, RunResult
from orbis.models import ToolResultsMessage
from orbis.models.base import ModelRequest
from orbis.models.scripted import ScriptedAdapter, ScriptTurn
from orbis.team import AgentRegistry
from orbis.tools import Tool, ToolContext, ToolOutcome, ToolRegistry

from .conftest import make_genome, make_task

HELLO = [{"type": "file_equals", "path": "out.txt", "expected": "hello"}]


def call(tool: str, **arguments: Any) -> dict[str, Any]:
    return {"name": tool, "arguments": arguments}


def ask(**changes: Any) -> dict[str, Any]:
    form = {
        "agent": "builder",
        "objective": "Write out.txt containing hello.",
        "reason": "It writes files well.",
        "deliverables": ["out.txt"],
        **changes,
    }
    return call("delegate", **form)


def write(path: str = "out.txt", content: str = "hello") -> dict[str, Any]:
    return call("write_file", path=path, content=content)


def turn(*calls: dict[str, Any], text: str = "", **more: Any) -> dict[str, Any]:
    return {"text": text, "tool_calls": list(calls), **more}


DONE = turn(text="Done.")
BUILT = {"agent": "builder", "turns": [turn(write()), turn(text="I wrote it.")]}


class Team:
    """A coordinator with two possible helpers, run from scripts."""

    def __init__(self, tmp_path: Path, **settings: Any) -> None:
        tools = settings.pop("helper_tools", ["read_file", "write_file"])
        delegates = settings.pop("delegates", {"coordinator": ["builder", "checker"]})
        policy = settings.pop("policy", {})
        names = {"coordinator", "builder", "checker"}
        self.requests: list[ModelRequest] = []
        self.policy = HarnessPolicy.model_validate(
            {
                "team": {"agents": {n: f"{n}.yaml" for n in names}, "delegates": delegates, **settings},
                **policy,
            }
        )
        self.agents = AgentRegistry(
            {n: make_genome(name=n, purpose=f"I am {n}.", tools=tools) for n in names}
        )
        self.harness = Harness(state_dir=tmp_path / "state", policy=self.policy, agents=self.agents)

    def run(
        self, turns: list[dict[str, Any]], children: list[dict[str, Any]] | None = None, **task: Any
    ) -> RunResult:
        data: dict[str, Any] = {
            "allowed_tools": ["read_file", "write_file", "delegate"],
            "limits": {"max_steps": 20, "max_tool_calls": 20, "max_cost_usd": 1.0, "max_attempts": 1},
            "verification": HELLO,
            **task,
        }
        coordinator = task.pop("genome", None) or make_genome(
            name="coordinator", tools=["read_file", "write_file", "delegate"]
        )
        data.pop("genome", None)
        adapter = ScriptedAdapter(
            turns, children=children or [], on_request=lambda r, _i: self.requests.append(r)
        )
        self.adapter = adapter
        return self.harness.run(make_task(**data), coordinator, adapter=adapter)

    def child(self, result: RunResult, n: int = 0) -> Any:
        started = [e for e in result.events() if e.type == "delegation.started"][n]
        return self.harness.store.get_run(started.payload["child_run"])


def answer(team: Team, n: int = 0) -> str:
    """What the coordinator was told after its n-th delegate call."""
    results = [m for m in team.adapter.requests[-1].messages if isinstance(m, ToolResultsMessage)]
    return results[n].results[0].content


def denied(result: RunResult) -> list[str]:
    return [e.payload["reason"] for e in result.events() if e.type == "tool.denied"]


# --------------------------------------------------------------------------------- the normal case


def test_a_helper_does_the_work_and_its_file_comes_back(tmp_path: Path) -> None:
    team = Team(tmp_path)
    result = team.run([turn(ask()), DONE], [BUILT])
    assert result.succeeded
    assert (result.workspace / "out.txt").read_text() == "hello"
    child = team.child(result)
    assert child.status == "succeeded" and child.agent_ref == "builder@0.1.0"
    created = team.harness.store.events(child.run_id)[0].payload
    assert created["parent"] == {
        "kind": "delegate",
        "depth": 1,
        "agents_above": ["coordinator"],
        "reason": "It writes files well.",
    }
    assert created["lineage"] == {"parent_run": result.run_id, "root_run": result.run_id}
    task = created["documents"]["task"]
    assert task["parent_task_id"] == "test-task" and task["task_id"] == "test-task-h1"
    assert "another agent, coordinator" in task["constraints"][0]
    finished = next(e for e in result.events() if e.type == "delegation.finished")
    assert finished.payload["child_hash"] == child.last_hash  # the two traces are linked
    assert team.harness.store.verify_chain(child.run_id).ok
    told = answer(team)
    assert 'trust="untrusted"' in told and "I wrote it." in told and child.run_id not in told


def test_the_coordinator_is_told_who_it_can_use(tmp_path: Path) -> None:
    team = Team(tmp_path, delegates={"coordinator": ["builder"]})
    team.run([turn(ask()), DONE], [BUILT])
    first = team.requests[0]
    message = str(first.messages[0])
    assert "builder: I am builder." in message and "checker" not in message
    assert "What a helper returns" in first.system
    helper = team.requests[1]
    assert "What a helper returns" not in helper.system and "Helpers you may" not in str(helper.messages[0])


def test_what_a_child_uses_is_charged_to_its_caller(tmp_path: Path) -> None:
    team = Team(tmp_path)
    result = team.run([turn(ask()), DONE], [BUILT])
    child = team.child(result)
    assert child.usage["steps"] == 2 and child.usage["tool_calls"] == 1
    assert result.steps == 2 + 2 and result.tool_calls == 1 + 1
    events = result.events()
    own = sum(
        e.payload["input_tokens"] + e.payload["output_tokens"] for e in events if e.type == "model.response"
    )
    childs = child.usage["input_tokens"] + child.usage["output_tokens"]
    assert childs > 0 and result.total_tokens == own + childs
    listed = events[-1].payload["children"]
    assert [(c["agent"], c["status"], c["steps"], c["total_tokens"]) for c in listed] == [
        ("builder", "succeeded", 2, childs)
    ]


def test_a_run_without_children_says_nothing_about_them(tmp_path: Path) -> None:
    result = Team(tmp_path).run([turn(write()), DONE], genome=make_genome(name="coordinator"))
    assert result.succeeded
    assert "children" not in result.events()[-1].payload
    assert not {"parent", "lineage"} & set(result.events()[0].payload)


def test_files_are_handed_over_and_the_helper_sees_no_others(tmp_path: Path) -> None:
    reader = {"agent": "builder", "turns": [turn(call("read_file", path="secret.txt")), *BUILT["turns"]]}
    team = Team(tmp_path)
    result = team.run(
        [turn(ask(files=["a.txt"])), DONE],
        [reader],
        inputs=[{"path": "a.txt", "content": "A"}, {"path": "secret.txt", "content": "S"}],
    )
    child = team.child(result)
    events = team.harness.store.events(child.run_id)
    assert list(next(e for e in events if e.type == "run.started").payload["inputs"]) == ["a.txt"]
    assert "file not found" in next(e for e in events if e.type == "tool.failed").payload["error"]
    assert result.succeeded


# --------------------------------------------------------------------------- when the helper fails


def test_a_failed_helper_hands_nothing_over(tmp_path: Path) -> None:
    team = Team(tmp_path)
    lazy = {"agent": "builder", "turns": [turn(text="All done, everything passes!")]}
    result = team.run([turn(ask()), DONE], [lazy])
    assert result.status == "failed"  # the root's own verifier decides, not the helper's claim
    assert not (result.workspace / "out.txt").exists()
    assert '"status": "failed"' in answer(team) and "file does not exist" in answer(team)
    assert any(e.type == "tool.failed" for e in result.events())


def test_checks_in_the_form_decide_whether_files_come_back(tmp_path: Path) -> None:
    team = Team(tmp_path)
    form = ask(checks=[{"path": "out.txt", "contains": "goodbye"}])
    result = team.run([turn(form), DONE], [BUILT])
    assert team.child(result).status == "failed" and not (result.workspace / "out.txt").exists()


def test_only_the_named_files_come_back(tmp_path: Path) -> None:
    extra = {"agent": "builder", "turns": [turn(write(), write("more.txt", "x")), DONE]}
    result = Team(tmp_path).run([turn(ask()), DONE], [extra])
    assert sorted(p.name for p in result.workspace.iterdir()) == ["out.txt"]


def test_files_that_do_not_fit_are_all_left_out(tmp_path: Path) -> None:
    two = {"agent": "builder", "turns": [turn(write(), write("big.txt", "x" * 60)), DONE]}
    team = Team(tmp_path, policy={"workspace_quota_bytes": 100})
    result = team.run(
        [turn(ask(deliverables=["out.txt", "big.txt"])), DONE],
        [two],
        inputs=[{"path": "a.txt", "content": "y" * 50}],
    )
    assert team.child(result).status == "succeeded"
    assert "nothing was copied" in answer(team)
    assert sorted(p.name for p in result.workspace.iterdir()) == ["a.txt"]


def test_an_internal_error_in_a_child_is_a_failed_child_and_is_charged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from orbis import harness as h

    real = h.run_verifiers

    def broken(specs: Any, ws: Any, start: Any = None) -> Any:
        if any(s.type == "file_exists" for s in specs):  # only the child's contract has this one
            raise RuntimeError("boom")
        return real(specs, ws, start)

    monkeypatch.setattr(h, "run_verifiers", broken)
    team = Team(tmp_path)
    result = team.run([turn(ask()), turn(write()), DONE], [BUILT])
    assert team.child(result).status == "failed"
    assert result.succeeded and result.steps == 3 + 2


def test_ctrl_c_in_a_child_stops_the_team_and_charges_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = Team(tmp_path)
    real = ScriptedAdapter.complete

    def interrupted(self: ScriptedAdapter, request: ModelRequest, *, timeout: float) -> Any:
        if len(team.requests) == 2:  # the child's second turn
            raise KeyboardInterrupt
        return real(self, request, timeout=timeout)

    monkeypatch.setattr(ScriptedAdapter, "complete", interrupted)
    with pytest.raises(KeyboardInterrupt):
        team.run([turn(ask()), DONE], [BUILT])
    root = next(r for r in team.harness.store.list_runs() if r.agent_ref == "coordinator@0.1.0")
    runs = {r.agent_ref: r.status for r in team.harness.store.list_runs()}
    assert runs == {"coordinator@0.1.0": "cancelled", "builder@0.1.0": "cancelled"}
    assert root.usage["steps"] == 1 + 2 and root.usage["tool_calls"] == 1 + 1


# ------------------------------------------------------------------------------------- the refusals


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"agent": "stranger"}, "'stranger' is not one of your helpers (builder, checker)"),
        ({"agent": "coordinator"}, "can't go in circles"),
        ({"tools": ["delegate", "run_shell"]}, "does not allow ['run_shell']"),
        ({"tools": ["memory_read"]}, "memory tools ['memory_read'] can't be given"),
        ({"files": ["missing.txt"]}, "file not found"),
        ({"files": ["../up.txt"]}, "invalid path"),
        ({"deliverables": ["../up.txt"]}, "invalid path"),
        ({"deliverables": ["elsewhere.txt"]}, "does not allow writing elsewhere.txt"),
        ({"checks": [{"path": "other.txt", "contains": "x"}]}, "not on one of the deliverables"),
        ({"files": ["picture.bin"]}, "only UTF-8 text files"),
    ],
)
def test_forms_that_break_a_rule_start_nothing(tmp_path: Path, form: dict[str, Any], message: str) -> None:
    team = Team(tmp_path)

    def add_binary(request: ModelRequest, index: int) -> None:
        for ws in (tmp_path / "state" / "runs").glob("*/workspace"):
            (ws / "picture.bin").write_bytes(b"\xff\xfe\x00")

    adapter = ScriptedAdapter([turn(ask(**form)), DONE], on_request=add_binary)
    task = make_task(
        allowed_tools=["read_file", "write_file", "delegate"],
        write_paths=["out.txt"],
        limits={"max_steps": 10, "max_tool_calls": 10, "max_attempts": 1},
    )
    result = team.harness.run(
        task, make_genome(name="coordinator", tools=["read_file", "write_file", "delegate"]), adapter=adapter
    )
    assert message in denied(result)[0]
    assert not any(e.type == "delegation.started" for e in result.events())
    assert len(team.harness.store.list_runs()) == 1


@pytest.mark.parametrize("form", [{"reason": ""}, {"deliverables": []}, {"agent": None}, {"extra": 1}])
def test_a_form_must_be_complete(tmp_path: Path, form: dict[str, Any]) -> None:
    result = Team(tmp_path).run([turn(ask(**form)), DONE])
    failed = [e.payload["error"] for e in result.events() if e.type == "tool.failed"]
    assert "invalid arguments" in failed[0]


def test_too_many_bytes_are_not_handed_over(tmp_path: Path) -> None:
    files = [{"path": f"{n}.txt", "content": "x" * 600_000} for n in "ab"]
    result = Team(tmp_path).run([turn(ask(files=["a.txt", "b.txt"])), DONE], inputs=files)
    assert "larger than 1000000 bytes together" in denied(result)[0]


def test_the_same_work_is_not_asked_twice(tmp_path: Path) -> None:
    team = Team(tmp_path)
    again = ask(
        objective=" write   out.txt containing HELLO. ", reason="Another reason.", limits={"steps": 3}
    )
    other = ask(objective="Write out.txt containing hello, politely.")
    result = team.run([turn(ask()), turn(again), turn(other), DONE], [BUILT, BUILT])
    assert "already asked for exactly this" in denied(result)[0]
    assert sum(e.type == "delegation.started" for e in result.events()) == 2


def test_the_same_request_with_changed_files_is_new_work(tmp_path: Path) -> None:
    form = ask(files=["a.txt"])
    result = Team(tmp_path).run(
        [turn(form), turn(write("a.txt", "new")), turn(form), DONE],
        [BUILT, BUILT],
        inputs=[{"path": "a.txt", "content": "old"}],
    )
    assert denied(result) == [] and result.succeeded


def test_the_number_of_child_runs_is_capped(tmp_path: Path) -> None:
    team = Team(tmp_path, max_runs=2)
    forms = [turn(ask(objective=f"Try {n}")) for n in range(4)]
    result = team.run([*forms, DONE], [BUILT] * 4)
    assert sum(e.type == "delegation.started" for e in result.events()) == 2
    assert len(denied(result)) == 2 and "all 2 child runs" in denied(result)[0]


def test_delegate_is_refused_without_the_grant(tmp_path: Path) -> None:
    team = Team(tmp_path)
    result = team.run([turn(ask()), DONE], allowed_tools=["read_file", "write_file"])
    assert "'delegate' is not permitted" in denied(result)[0]
    no_team = Harness(state_dir=tmp_path / "other")
    task = make_task(allowed_tools=["delegate"])
    rejected = no_team.run(task, make_genome(tools=["delegate"]), adapter=ScriptedAdapter([DONE]))
    assert rejected.status == "rejected" and "team section" in rejected.reason


# ------------------------------------------------------------------------------------ no new powers


def test_a_helper_cannot_get_a_tool_the_task_does_not_allow(tmp_path: Path) -> None:
    team = Team(tmp_path, helper_tools=["read_file", "write_file"])
    sneaky = {"agent": "builder", "turns": [turn(write()), DONE]}
    result = team.run([turn(ask()), DONE], [sneaky], allowed_tools=["read_file", "delegate"])
    child = team.child(result)
    assert child.effective_tools == ["read_file"] and child.status == "failed"
    assert "'write_file' is not permitted" in str(team.harness.store.events(child.run_id))


def test_a_helper_gets_only_the_tools_named_in_the_form(tmp_path: Path) -> None:
    team = Team(tmp_path)
    result = team.run([turn(ask(tools=["write_file"])), DONE], [BUILT])
    assert team.child(result).effective_tools == ["write_file"]


def test_memory_never_reaches_a_helper_by_default(tmp_path: Path) -> None:
    memory = {
        "agents": {
            n: {"read": ["project:notes"], "write": ["project:notes"]} for n in ("coordinator", "builder")
        }
    }
    team = Team(tmp_path, policy={"memory": memory}, helper_tools=["write_file", "memory_read"])
    result = team.run(
        [turn(ask()), DONE],
        [BUILT],
        allowed_tools=["write_file", "delegate", "memory_read"],
        genome=make_genome(
            name="coordinator",
            tools=["write_file", "delegate", "memory_read"],
            memory_scope=["project:notes"],
        ),
    )
    assert result.succeeded and team.child(result).effective_tools == ["write_file"]


# ---------------------------------------------------------------------------------------- the budget


def limits_of(result: RunResult, n: int = 0) -> dict[str, Any]:
    started = [e for e in result.events() if e.type == "delegation.started"][n]
    limits: dict[str, Any] = started.payload["limits"]
    return limits


def test_a_child_gets_half_of_what_is_left_and_never_more_than_the_share(tmp_path: Path) -> None:
    team = Team(tmp_path, max_share=0.75)
    greedy = {"steps": 1000, "tool_calls": 1000, "tokens": 10**9, "cost_usd": 1000, "seconds": 10**6}
    limits = {
        "max_steps": 21,
        "max_tool_calls": 21,
        "max_tokens": 100_000,
        "max_cost_usd": 1.0,
        "timeout_seconds": 100,
        "max_attempts": 1,
    }
    result = team.run(
        [turn(ask()), turn(ask(objective="more", limits=greedy)), DONE], [BUILT, BUILT], limits=limits
    )
    first, second = limits_of(result, 0), limits_of(result, 1)
    assert (first["max_steps"], first["max_tool_calls"], first["timeout_seconds"]) == (10, 10, 50)
    assert first["max_cost_usd"] == 0.5 and 40_000 < first["max_tokens"] <= 50_000
    # 21 steps - 2 of its own - 2 of the first child = 17 left; 21 tool calls - 2 - 1 = 18 left.
    assert (second["max_steps"], second["max_tool_calls"], second["timeout_seconds"]) == (12, 13, 75)
    assert second["max_cost_usd"] == 0.75 and second["max_tokens"] <= 75_000


class Greedy(ScriptedAdapter):
    """Never stops by itself: every turn asks for a helper with everything there is, and uses two tools."""

    count = 0

    def __init__(self, agent: str) -> None:
        super().__init__([])
        self.agent = agent

    def for_child(self, agent: str) -> ScriptedAdapter:
        return Greedy(agent)

    def complete(self, request: ModelRequest, *, timeout: float) -> Any:
        Greedy.count += 1
        everything = {"steps": 999, "tool_calls": 999, "tokens": 10**9, "cost_usd": 999, "seconds": 999}
        helper = {"coordinator": "builder", "builder": "checker"}.get(self.agent)
        tools = ["write_file", "delegate"] if helper == "builder" else ["write_file"]
        form = ask(agent=helper, objective=f"Job {Greedy.count}", limits=everything, tools=tools)
        calls = [write(content=str(Greedy.count)), write("x.txt", "x")] + ([form] if helper else [])
        self.turns.append(ScriptTurn.model_validate(turn(*calls, output_tokens=1500)))
        return super().complete(request, timeout=timeout)


@pytest.mark.parametrize(
    "limits",
    [{"max_steps": 12}, {"max_tool_calls": 15}, {"max_tokens": 200_000}, {"max_cost_usd": 0.5}],
    ids=lambda limits: next(iter(limits)),
)
def test_a_worst_case_team_never_goes_over_the_roots_limits(tmp_path: Path, limits: dict[str, Any]) -> None:
    """Every agent, at every level, asks for everything and uses all it can."""
    team = Team(
        tmp_path,
        max_depth=2,
        max_runs=50,
        max_share=0.95,
        delegates={"coordinator": ["builder"], "builder": ["checker"]},
        helper_tools=["write_file", "delegate"],
        policy={"prices": {"scripted/scripted": {"input_per_mtok": 5, "output_per_mtok": 25}}},
    )
    full = {"max_steps": 50, "max_tool_calls": 100, "max_tokens": 500_000, "max_cost_usd": 1.0, **limits}
    result = team.harness.run(
        make_task(allowed_tools=["write_file", "delegate"], limits=full),
        make_genome(name="coordinator", tools=["write_file", "delegate"]),
        adapter=Greedy("coordinator"),
    )
    assert result.status == "budget_exceeded"
    assert result.steps <= full["max_steps"] and result.tool_calls <= full["max_tool_calls"]
    assert result.total_tokens <= full["max_tokens"] and result.cost_usd <= full["max_cost_usd"]
    runs = team.harness.store.list_runs(100)
    assert {r.agent_ref for r in runs} == {"coordinator@0.1.0", "builder@0.1.0", "checker@0.1.0"}
    # Added up from every run's own model turns, the totals are the root's: nothing went uncounted.
    replies = [
        e.payload for r in runs for e in team.harness.store.events(r.run_id) if e.type == "model.response"
    ]
    assert len(replies) == result.steps
    assert sum(p["input_tokens"] + p["output_tokens"] for p in replies) == result.total_tokens
    assert sum(p["cost_usd"] for p in replies) == pytest.approx(result.cost_usd, abs=1e-4)


def test_a_child_with_nothing_left_to_give_is_refused(tmp_path: Path) -> None:
    result = Team(tmp_path).run([turn(ask()), DONE], limits={"max_steps": 2, "max_attempts": 1})
    assert "too little of your own max_steps" in denied(result)[0]


def test_a_childs_time_is_part_of_its_callers(tmp_path: Path) -> None:
    slow = {"agent": "builder", "turns": [turn(write(), delay_seconds=30)]}
    result = Team(tmp_path).run(
        [turn(ask(limits={"seconds": 100})), turn(write()), DONE],
        [slow],
        limits={"max_steps": 9, "timeout_seconds": 8.0, "max_attempts": 1},  # half of it is the helper's
    )
    finished = next(e for e in result.events() if e.type == "delegation.finished")
    assert finished.payload["status"] == "timed_out" and result.succeeded


# -------------------------------------------------------------------------------- depth and circles


def test_helpers_of_helpers_need_the_operators_depth(tmp_path: Path) -> None:
    chain = {"coordinator": ["builder"], "builder": ["checker"]}
    form = ask(tools=["write_file", "delegate"])
    middle = {"agent": "builder", "turns": [turn(ask(agent="checker")), DONE]}
    last = {"agent": "checker", "turns": BUILT["turns"]}
    tools = ["read_file", "write_file", "delegate"]
    flat = Team(tmp_path / "flat", delegates=chain, helper_tools=tools)
    result = flat.run([turn(form), DONE], [middle, last])
    assert flat.child(result).status == "rejected" and "team.max_depth is 1" in answer(flat)
    deep = Team(tmp_path / "deep", delegates=chain, helper_tools=tools, max_depth=2)
    result = deep.run([turn(form), DONE], [middle, last])
    assert result.succeeded and result.steps == 2 + 2 + 2
    grandchild = next(r for r in deep.harness.store.list_runs() if r.agent_ref == "checker@0.1.0")
    line = deep.harness.store.events(grandchild.run_id)[0].payload
    assert line["parent"]["agents_above"] == ["coordinator", "builder"] and line["parent"]["depth"] == 2
    assert line["lineage"]["root_run"] == result.run_id


def test_work_cannot_go_in_circles(tmp_path: Path) -> None:
    ring = {"coordinator": ["builder"], "builder": ["checker", "coordinator"]}
    middle = {"agent": "builder", "turns": [turn(ask(agent="coordinator")), turn(write()), DONE]}
    team = Team(tmp_path, delegates=ring, max_depth=5, helper_tools=["read_file", "write_file", "delegate"])
    result = team.run([turn(ask(tools=["write_file", "delegate"])), DONE], [middle])
    child_events = team.harness.store.events(team.child(result).run_id)
    assert "can't go in circles" in next(e for e in child_events if e.type == "tool.denied").payload["reason"]


# ------------------------------------------------------------------------------- cancel, approvals


def test_cancelling_the_root_stops_the_child(tmp_path: Path) -> None:
    team = Team(tmp_path)

    def cancel(request: ModelRequest, index: int) -> None:
        if index == 0 and len(team.harness.store.list_runs()) == 2:  # the child's first turn
            root = next(r for r in team.harness.store.list_runs() if r.agent_ref == "coordinator@0.1.0")
            assert team.harness.cancel(root.run_id)

    adapter = ScriptedAdapter(
        [turn(ask()), turn(ask(objective="again"))], children=[BUILT], on_request=cancel
    )
    result = team.harness.run(
        make_task(allowed_tools=["write_file", "delegate"], limits={"max_steps": 9}),
        make_genome(name="coordinator", tools=["delegate"]),
        adapter=adapter,
    )
    assert result.status == "cancelled"
    assert team.child(result).status == "cancelled" and team.child(result).usage["steps"] == 1


class LaunchInput(BaseModel):
    pass


class Launch(Tool):
    name = "launch"
    description = "Pretends to do something that matters."
    Input = LaunchInput
    risk = "sensitive"

    def run(self, args: Any, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome(output="launched", summary="launched")


@pytest.mark.parametrize("yes", [True, False])
def test_a_helpers_sensitive_call_asks_the_same_person(tmp_path: Path, yes: bool) -> None:
    team = Team(tmp_path, helper_tools=["write_file", "launch"])
    team.harness.registry = ToolRegistry([*team.harness.registry, Launch()])
    asked: list[ApprovalRequest] = []

    def person(request: ApprovalRequest) -> ApprovalDecision:
        asked.append(request)
        time.sleep(3.3)  # longer than the child's share of the root's time: waiting is not working time
        return ApprovalDecision(yes, "test")

    result = team.harness.run(
        make_task(
            allowed_tools=["write_file", "launch", "delegate"],
            limits={"max_steps": 9, "timeout_seconds": 6},
        ),
        make_genome(name="coordinator", tools=["delegate"]),
        adapter=ScriptedAdapter(
            [turn(ask()), DONE],
            children=[{"agent": "builder", "turns": [turn(call("launch")), turn(write()), DONE]}],
        ),
        approver=person,
    )
    child = team.child(result)
    assert [a.run_id for a in asked] == [child.run_id]
    assert asked[0].agent == "builder (helper, working for coordinator)"
    kinds = [e.type for e in team.harness.store.events(child.run_id)]
    assert ("approval.granted" if yes else "approval.denied") in kinds
    assert result.succeeded


def test_without_a_script_a_helper_uses_the_model_in_its_own_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from orbis import harness as h

    class Live(ScriptedAdapter):
        def for_child(self, agent: str) -> Any:
            return None  # what every real adapter answers

    made: list[str] = []

    def create(spec: Any, policy: Any) -> ScriptedAdapter:
        made.append(f"{spec.provider}/{spec.model}")
        return ScriptedAdapter(BUILT["turns"])

    monkeypatch.setattr(h, "create_adapter", create)
    team = Team(tmp_path)
    result = team.harness.run(
        make_task(allowed_tools=["write_file", "delegate"], limits={"max_steps": 9}),
        make_genome(name="coordinator", tools=["delegate"]),
        adapter=Live([turn(ask()), DONE]),
    )
    assert result.succeeded and made == ["scripted/scripted"]


def test_a_script_without_turns_for_the_helper_says_so(tmp_path: Path) -> None:
    team = Team(tmp_path)
    result = team.run([turn(ask()), DONE])
    assert "no turns for a child run of 'builder'" in answer(team) and result.status == "failed"
    result = team.run([turn(ask()), DONE], [{"agent": "checker", "turns": [DONE]}])
    assert "next child run is for 'checker'" in answer(team)
    assert not any(e.type == "delegation.started" for e in result.events())
