"""M4's exit test, first part: examples/team runs offline inside its budget, replays identically from one
recording, and `orbis trace --tree` shows who did what. Through the command line, as a person would."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from orbis.cli import main
from orbis.store import Store
from orbis.team_view import load_tree, render_tree, tree_problems
from orbis.trace import comparable

from .conftest import EXAMPLES

TEAM = EXAMPLES / "team"
RUN = [
    "run",
    str(TEAM / "task.yaml"),
    "--agent",
    str(TEAM / "agents" / "coordinator.yaml"),
    "--policy",
    str(TEAM / "policy.yaml"),
]


def run(state: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> str:
    assert main(["--state-dir", str(state), *RUN, *extra]) == 0
    return capsys.readouterr().out


def run_id(out: str) -> str:
    found = re.search(r"^run id: (\S+)$", out, re.M)
    assert found
    return found[1]


def children(store: Store, root: str) -> list[str]:
    return [e.payload["child_run"] for e in store.events(root) if e.type == "delegation.started"]


def test_the_team_corrects_its_report_after_a_review_and_replays(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = run(tmp_path / "live", capsys, "--script", str(TEAM / "script.yaml"), "--record")
    root = run_id(out)
    assert "child runs: 4 (delegate builder, review reviewer, delegate builder, review reviewer)" in out
    assert "[builder] run.started" in out and "review NOT passed" in out and "review passed" in out
    folder = tmp_path / "live" / "runs" / root
    report = (folder / "workspace" / "report.md").read_text(encoding="utf-8")
    assert "South, with 5200" in report
    again = run(tmp_path / "again", capsys, "--replay", str(folder / "recording.jsonl"), "--json")
    result = json.loads(again)
    assert result["status"] == "succeeded" and len(result["children"]) == 4
    with Store(tmp_path / "live") as a, Store(tmp_path / "again") as b:
        limits = next(e for e in a.events(root) if e.type == "run.started").payload["limits"]
        assert result["steps"] <= limits["max_steps"] and result["tool_calls"] <= limits["max_tool_calls"]
        pairs = [(root, result["run_id"])]
        pairs += zip(children(a, root), children(b, result["run_id"]), strict=True)
        for before, after in pairs:
            assert comparable(a.events(before)) == comparable(b.events(after))


def test_the_tree_shows_the_team_and_checks_every_trace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = run_id(run(tmp_path, capsys, "--quiet", "--script", str(TEAM / "script.yaml")))
    tree = ["--state-dir", str(tmp_path), "trace", root, "--tree"]
    assert main(tree) == 0
    out = capsys.readouterr().out
    assert out.count("- delegate: builder@0.1.0  succeeded") == 2
    assert "review not passed: the reviewer reported 1 problem(s)" in out and "review passed: " in out
    assert "why: The review found that the named region" in out and "4 child run(s)" in out
    assert main([*tree, "--verify"]) == 0
    assert "all traces intact, and linked" in capsys.readouterr().out
    assert main([*tree, "--json"]) == 2
    with Store(tmp_path) as store:
        child = children(store, root)[1]

    # Rewriting a child's trace, even with a hash chain that fits, breaks the link from its caller's trace.
    db = sqlite3.connect(tmp_path / "orbis.db")
    db.execute("UPDATE runs SET last_hash='0' WHERE run_id=?", (child,))
    db.commit()
    db.close()
    capsys.readouterr()
    assert main([*tree, "--verify"]) == 1
    out = capsys.readouterr().out
    assert f"run {child} is not the one its caller's trace recorded" in out


def test_the_tree_of_a_run_without_a_team(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    hello = EXAMPLES / "hello-file"
    args = ["run", str(hello / "task.yaml"), "--agent", str(hello / "agent.yaml"), "--quiet"]
    assert main(["--state-dir", str(tmp_path), *args, "--script", str(hello / "script.yaml")]) == 0
    root = run_id(capsys.readouterr().out)
    assert main(["--state-dir", str(tmp_path), "trace", root, "--tree", "--verify"]) == 0
    out = capsys.readouterr().out
    assert "child run" not in out and "all traces intact" in out


def test_a_tampered_trace_that_goes_in_circles_is_reported() -> None:
    """Whoever can write to the database can make a run its own child. The check must say so, not hang."""

    class Tampered:
        def get_run(self, run_id: str) -> Any:
            return SimpleNamespace(agent_ref="a@1", status="succeeded", usage={}, cost_usd=0.0, last_hash="h")

        def events(self, run_id: str) -> list[Any]:
            below = {"r1": "r2", "r2": "r1"}[run_id]
            payload = {"child_run": below, "kind": "delegate", "reason": "x", "agent_ref": "a@1"}
            return [SimpleNamespace(type="delegation.started", payload=payload)]

        def verify_chain(self, run_id: str) -> Any:
            return SimpleNamespace(ok=True)

    store: Any = Tampered()
    node = load_tree(store, "r1")
    assert tree_problems(store, node) == ["run r1 is listed as its own child"]
    assert "r2" in render_tree(node)
