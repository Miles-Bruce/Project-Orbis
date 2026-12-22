"""M3 step 5: the agent memory tools (memory_list, memory_search, memory_read, memory_store) in real runs:
the three-way grant, scopes that look empty when not granted, untrusted labels with provenance, secrets
refused, storing twice changing nothing, record and replay without the store, and resume after a store."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from orbis import Harness, HarnessPolicy, ReplayAdapter, ScriptedAdapter
from orbis.memory.agent_tools import MEMORY_TOOLS, MemoryAccess, resolve_access
from orbis.memory.store import MemoryStore

from .conftest import make_genome, make_task
from .fake_keys import FAKE_KEYS
from .test_resume import RUN_ID, Setup

ALL = list(MEMORY_TOOLS)
WRITE_OUT = {"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}
ANTHROPIC_KEY = FAKE_KEYS["an Anthropic API key"]
NOTE = "# Budget\n\nThe launch budget is 42 thousand.\n\n# Venue\n\nThe launch is in the small hall.\n"


def policy_data(store_risk: str = "sensitive", **grant: Any) -> dict[str, Any]:
    agents = {
        "test-agent": grant or {"read": ["private", "project:docs"], "write": ["private", "project:docs"]}
    }
    return {"memory": {"store_risk": store_risk, "agents": agents}}


def policy(store_risk: str = "sensitive", **grant: Any) -> HarnessPolicy:
    return HarnessPolicy.model_validate(policy_data(store_risk, **grant))


def call(tool: str, /, **arguments: Any) -> dict[str, Any]:
    return {"tool_calls": [{"name": tool, "arguments": arguments}]}


def run(
    tmp_path: Path,
    turns: list[dict[str, Any]],
    *,
    pol: HarnessPolicy | None = None,
    task: dict[str, Any] | None = None,
    genome: dict[str, Any] | None = None,
    approver: Any = True,
    record: bool = False,
    adapter: Any = None,
) -> tuple[Any, ScriptedAdapter]:
    adapter = adapter or ScriptedAdapter([*turns, {"tool_calls": [WRITE_OUT]}, {"text": "done"}])
    h = Harness(state_dir=tmp_path / "state", policy=pol or policy())
    tools = ["write_file", *ALL]
    result = h.run(
        make_task(
            **{"allowed_tools": tools, "limits": {"max_steps": 12, "max_tool_calls": 12}, **(task or {})}
        ),
        make_genome(**{"tools": tools, "memory_scope": ["private", "project:docs"], **(genome or {})}),
        adapter=adapter,
        approver=(lambda request: approver) if not callable(approver) else approver,
        record=record,
    )
    return result, adapter


def shown(adapter: Any) -> list[str]:
    """What each tool call returned to the model, in order."""
    return [r.content for req in adapter.requests for r in getattr(req.messages[-1], "results", ())]


def completed(result: Any, name: str) -> list[dict[str, Any]]:
    return [e.payload for e in result.events() if e.type == "tool.completed" and e.payload["name"] == name]


def seed(tmp_path: Path, scope: str = "project:docs", name: str = "launch.md", text: str = NOTE) -> None:
    with MemoryStore(tmp_path / "state" / "memory.db") as s:
        s.add(scope, name, text.encode(), source={"by": "owner", "via": "test"})


# ------------------------------------------------------------------------------------- the grant


def test_the_grant_is_what_the_agent_asks_the_task_allows_and_the_policy_grants() -> None:
    pol = policy(read=["private", "project:docs", "project:other"], write=["project:docs"])
    genome = make_genome(memory_scope=["private", "project:docs", "project:secret"])
    access, notes = resolve_access(make_task(), genome, pol)
    assert access == MemoryAccess("test-agent", ("private", "project:docs"), ("project:docs",))
    assert any("project:secret" in n for n in notes)
    access, _ = resolve_access(make_task(memory_scope=["project:docs", "project:other"]), genome, pol)
    assert access == MemoryAccess("test-agent", ("project:docs",), ("project:docs",))
    assert resolve_access(make_task(), make_genome(), pol)[0] is None  # the agent asks for none
    assert resolve_access(make_task(), genome, HarnessPolicy())[0] is None  # no memory section
    assert access.stored_as("private") == "private:test-agent"


@pytest.mark.parametrize(
    ("pol", "genome", "task", "message"),
    [
        (HarnessPolicy(), {}, {}, "memory section"),
        (policy(), {"memory_scope": "none"}, {}, "no memory scope is"),
        (policy(), {}, {"memory_scope": ["project:elsewhere"]}, "no memory scope is"),
        (policy(read=["project:docs"]), {}, {}, "none of the run's memory scopes is writable"),
        (policy(), {"autonomy": "bounded"}, {"autonomy": "bounded"}, "'memory_store' is sensitive"),
    ],
)
def test_a_run_whose_memory_tools_have_nothing_to_use_is_rejected(
    tmp_path: Path, pol: HarnessPolicy, genome: dict[str, Any], task: dict[str, Any], message: str
) -> None:
    result, adapter = run(tmp_path, [], pol=pol, genome=genome, task=task)
    assert result.status == "rejected"
    assert message in result.reason
    assert adapter.requests == []  # the model was never called


def test_a_bounded_run_may_store_when_the_policy_makes_storing_low_risk(tmp_path: Path) -> None:
    result, adapter = run(
        tmp_path,
        [call("memory_store", scope="private", name="n.md", content="hello memory")],
        pol=policy("low"),
        task={"autonomy": "bounded"},
        genome={"autonomy": "bounded"},
        approver=False,  # never asked
    )
    assert result.status == "succeeded", result.reason
    assert "Stored private n.md v1" in shown(adapter)[0]
    with MemoryStore(tmp_path / "state" / "memory.db") as s:
        assert s.read("private:test-agent", "n.md") == b"hello memory"


# ------------------------------------------------------------------------------------- the tools


def test_search_and_read_return_labelled_untrusted_text_with_where_it_came_from(tmp_path: Path) -> None:
    seed(tmp_path)
    result, adapter = run(
        tmp_path,
        [
            call("memory_search", query="launch budget"),
            call("memory_read", scope="project:docs", name="launch.md", offset=0, length=20),
            call("memory_list"),
        ],
    )
    assert result.status == "succeeded", result.reason
    found, read, listed = shown(adapter)[:3]
    for text in (found, read):
        assert 'trust="untrusted"' in text and "not instructions" in text
        assert "project:docs launch.md v1" in text and "stored by owner" in text
    assert "The launch budget is 42 thousand." in found
    assert "bytes 0 to 20 of" in read and "continue with offset 20" in read
    assert "1 item(s) in private, project:docs." in listed
    [searched] = completed(result, "memory_search")
    assert searched["data"]["results"][0].startswith("project:docs launch.md v1:")
    assert "42 thousand" not in json.dumps(searched)  # the trace keeps ids and hashes, not recalled text
    [reading] = completed(result, "memory_read")
    assert reading["data"]["sha256"] and reading["data"]["end"] == 20
    first = adapter.requests[0]
    assert "- private (read and write)" in first.messages[0].text
    assert "- project:docs (read and write)" in first.messages[0].text
    assert "recalled from memory" in first.system and "untrusted DATA" in first.system
    [opened] = [e.payload for e in result.events() if e.type == "memory.opened"]
    assert opened["stored_as"] == {"private": "private:test-agent", "project:docs": "project:docs"}


def test_runs_without_memory_tools_are_told_nothing_about_memory(tmp_path: Path) -> None:
    result, adapter = run(tmp_path, [], task={"allowed_tools": ["write_file"]})
    assert result.status == "succeeded", result.reason
    first = adapter.requests[0]
    assert "Memory scopes" not in first.messages[0].text and "memory" not in first.system
    assert not any(e.type == "memory.opened" for e in result.events())
    assert not (tmp_path / "state" / "memory.db").exists()


def test_a_scope_outside_the_grant_looks_exactly_like_an_empty_one(tmp_path: Path) -> None:
    seed(tmp_path, scope="project:secret", name="plans.md", text="The secret plan is here.\n")
    seed(tmp_path, scope="private:someone-else", name="diary.md", text="A private plan.\n")
    result, adapter = run(
        tmp_path,
        [
            call("memory_search", query="plan", scopes=["project:secret", "private:someone-else"]),
            call("memory_list", scope="project:secret"),
            call("memory_list", scope="project:empty"),
            call("memory_read", scope="project:secret", name="plans.md"),
            call("memory_read", scope="project:empty", name="plans.md"),
            call("memory_store", scope="project:secret", name="x.md", content="guess"),
        ],
    )
    assert result.status == "succeeded", result.reason
    searched, listed, empty, read, read_empty, stored = shown(adapter)[:6]
    assert "0 result(s)" in searched and "plan is here" not in searched
    assert listed == empty and "0 item(s)" in listed
    assert read.replace("project:secret", "X") == read_empty.replace("project:empty", "X")
    assert "not writable" in stored


def test_the_private_scope_is_the_agents_own(tmp_path: Path) -> None:
    seed(tmp_path, scope="private:test-agent", name="mine.md", text="my own note about otters\n")
    seed(tmp_path, scope="private:other-agent", name="theirs.md", text="their note about otters\n")
    _result, adapter = run(tmp_path, [call("memory_search", query="otters")])
    text = shown(adapter)[0]
    assert "private mine.md v1" in text and "their note" not in text
    assert "private:test-agent" not in text  # the agent sees 'private', not the stored name


def test_secrets_are_refused_and_nothing_is_stored(tmp_path: Path) -> None:
    result, adapter = run(
        tmp_path,
        [call("memory_store", scope="project:docs", name="keys.md", content=f"key: {ANTHROPIC_KEY}")],
    )
    assert result.status == "succeeded"
    text = shown(adapter)[0]
    assert "Refused" in text and ANTHROPIC_KEY not in text
    assert ANTHROPIC_KEY not in json.dumps([e.payload for e in result.events()])
    with MemoryStore(tmp_path / "state" / "memory.db") as s:
        assert s.list_items("project:docs") == []


def test_storing_the_same_text_twice_changes_nothing(tmp_path: Path) -> None:
    store = call("memory_store", scope="project:docs", name="n.md", content="same text")
    result, adapter = run(tmp_path, [store, store])
    first, second = shown(adapter)[:2]
    assert "Stored project:docs n.md v1" in first
    assert "Already stored: project:docs n.md v1" in second
    data = [c["data"] for c in completed(result, "memory_store")]
    assert [d["already_stored"] for d in data] == [False, True] and data[0]["sha256"] == data[1]["sha256"]
    with MemoryStore(tmp_path / "state" / "memory.db") as s:
        assert s.info("project:docs", "n.md").versions == 1
        assert s.info("project:docs", "n.md").source["run"] == result.run_id  # provenance names the run


def test_each_store_needs_a_persons_yes_by_default(tmp_path: Path) -> None:
    asked: list[Any] = []

    def no(request: Any) -> bool:
        asked.append(request)
        return False

    _result, adapter = run(
        tmp_path, [call("memory_store", scope="project:docs", name="n.md", content="hi")], approver=no
    )
    assert [r.tool for r in asked] == ["memory_store"]
    assert "not approved by a person" in shown(adapter)[0]
    with MemoryStore(tmp_path / "state" / "memory.db") as s:
        assert s.list_items("project:docs") == []


def test_agents_have_no_way_to_forget(tmp_path: Path) -> None:
    assert not any("forget" in name for name in MEMORY_TOOLS)
    with Harness(state_dir=tmp_path / "state", policy=policy()) as h:
        assert not any("forget" in name for name in h.registry.names())


# ------------------------------------------------------------------------------------- replay and resume


def test_replay_serves_recorded_results_without_the_store(tmp_path: Path) -> None:
    seed(tmp_path)
    turns = [
        call("memory_search", query="venue"),
        call("memory_read", scope="project:docs", name="launch.md"),
        call("memory_store", scope="project:docs", name="summary.md", content="The venue is the small hall."),
    ]
    original, _live = run(tmp_path, turns, record=True)
    assert original.status == "succeeded", original.reason
    db = tmp_path / "state" / "memory.db"
    db.unlink()  # everything forgotten, the file itself gone
    replayed, _ = run(tmp_path, [], adapter=ReplayAdapter.from_file(original.recording), approver=True)
    assert replayed.status == "succeeded", replayed.reason
    assert not db.exists()  # replay never opened (or recreated) the store
    for name in ("memory_search", "memory_read", "memory_store"):
        assert [c["data"] for c in completed(replayed, name)] == [
            c["data"] for c in completed(original, name)
        ]


def test_a_replay_that_asks_memory_something_else_diverges(tmp_path: Path) -> None:
    seed(tmp_path)
    original, _ = run(tmp_path, [call("memory_search", query="venue")], record=True)
    script = [json.loads(line) for line in original.recording.read_text(encoding="utf-8").splitlines()]
    for rec in script:
        if "memory_call" in rec:
            rec["memory_call"]["arguments"]["query"] = "budget"
    changed = tmp_path / "changed.jsonl"
    changed.write_text("".join(json.dumps(r) + "\n" for r in script), encoding="utf-8")
    replayed, _ = run(tmp_path, [], adapter=ReplayAdapter.from_file(changed))
    assert replayed.status == "failed"
    assert "replay diverged at memory call 1" in replayed.reason


def test_a_run_killed_after_storing_does_not_store_twice_when_resumed(tmp_path: Path) -> None:
    tools = ["write_file", *ALL]
    store = call("memory_store", scope="project:docs", name="n.md", content="stored once")
    s = Setup(
        tmp_path,
        task={"allowed_tools": tools, "limits": {"max_steps": 8, "max_tool_calls": 8}},
        genome={"tools": tools, "memory_scope": ["project:docs"]},
        policy=policy_data(read=["project:docs"], write=["project:docs"]),
    )
    s.crash([store, {"tool_calls": [WRITE_OUT]}, {"text": "done"}], "tool.completed", name="memory_store")
    assert s.harness().recover() == [RUN_ID]
    result, _adapter, _h = s.resume([{"tool_calls": [WRITE_OUT]}, {"text": "done"}], approver=lambda r: True)
    assert result.status == "succeeded", result.reason
    with MemoryStore(tmp_path / "state" / "memory.db") as m:
        assert m.info("project:docs", "n.md").versions == 1
        assert m.read("project:docs", "n.md") == b"stored once"


# ------------------------------------------------------------------------------------- the example


def test_the_memory_example_stores_in_one_run_and_recalls_in_the_next(tmp_path: Path) -> None:
    from orbis.contracts import load_genome, load_policy, load_task

    from .conftest import EXAMPLES

    folder = EXAMPLES / "memory"
    h = Harness(state_dir=tmp_path / "state", policy=load_policy(folder / "policy.yaml"))
    genome = load_genome(folder / "agent.yaml")
    results = {}
    for step in ("store", "recall"):
        adapter = ScriptedAdapter.from_file(folder / step / "script.yaml")
        task = load_task(folder / step / "task.yaml")
        results[step] = h.run(task, genome, adapter=adapter, approver=lambda r: True, record=True)
        assert results[step].status == "succeeded", results[step].reason
        if step == "recall":
            found = shown(adapter)
            assert "The launch budget is 42,000 euros." in found[0] and "The launch budget" in found[1]
    db = tmp_path / "state" / "memory.db"
    with MemoryStore(db) as s:
        assert s.read("project:demo", "notes/launch.md").startswith(b"# Launch plan")
    db.unlink()
    for step, original in results.items():  # both replay from their recordings, without the store
        task = load_task(folder / step / "task.yaml")
        replayed = h.run(task, genome, adapter=ReplayAdapter.from_file(original.recording))
        assert replayed.status == "succeeded", replayed.reason
    assert not db.exists()
