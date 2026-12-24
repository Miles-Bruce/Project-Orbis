"""M8 step 3: agents of a created team work at the same time. The budget, the records and the result must not
depend on who is faster. Waiting is done with barriers and events, not with sleeps a slow computer breaks."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import orbis.genesis
from orbis.models.base import ModelRequest, ModelResponse
from orbis.models.recording import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter
from orbis.store import Event, Store
from orbis.team_view import load_tree, render_tree, tree_problems

from .test_delegation import DONE, turn, write
from .test_genesis import Genesis, events, piece, planner, planner_task, team, told, works
from .test_genesis_replay_resume import unordered
from .test_team_replay_resume import everything

LONG = 60.0  # nobody waits this long unless something is broken


class Together(ScriptedAdapter):
    """Scripted agents that call ``at(piece, turn)`` before each answer, so a test decides who waits."""

    at: Callable[[str, int], None]
    piece = ""

    @classmethod
    def make(
        cls, turns: list[Any], children: list[Any], at: Callable[[str, int], None], piece: str = ""
    ) -> Together:
        adapter = cls(turns, children=children)
        adapter.at, adapter.piece = at, piece
        return adapter

    def for_child(self, agent: str, piece: str | None = None) -> ScriptedAdapter:
        child = super().for_child(agent, piece)
        return Together.make(child.turns, [], self.at, piece or "")

    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        if self.piece:
            self.at(self.piece, len(self.requests))
        return super().complete(request, timeout=timeout)


def go(g: Genesis, turns: list[Any], children: list[Any], at: Callable[[str, int], None], **more: Any) -> Any:
    g.adapter = Together.make(turns, children, at)
    return g.harness.run(planner_task(), planner(), adapter=g.adapter, **more)


ABC = [piece("a"), piece("b"), piece("c")]


def test_agents_really_work_at_the_same_time(tmp_path: Path) -> None:
    all_here = threading.Barrier(3)

    def at(_piece: str, n: int) -> None:
        if n == 0:
            all_here.wait(LONG)  # breaks unless all three are at work

    g = Genesis(tmp_path)
    result = go(g, [turn(team(*ABC)), turn(write()), DONE], [works(i) for i in "abc"], at)
    assert result.succeeded, result.reason
    assert [p["status"] for p in told(g)["pieces"]] == ["succeeded"] * 3
    assert g.harness.store.verify_chain(result.run_id).ok


@pytest.mark.parametrize("broken", ["__init__", "create_run"])
def test_one_that_cannot_start_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    g = Genesis(tmp_path)
    real = getattr(Store, broken)

    def fails_for_b(self: Store, *args: Any, **more: Any) -> None:
        if threading.current_thread().name == "orbis-b":
            raise sqlite3.OperationalError("database is locked")
        real(self, *args, **more)

    monkeypatch.setattr(Store, broken, fails_for_b)
    children = [works(i) for i in "abc"]
    result = g.run([turn(team(*ABC)), turn(write()), DONE], children, record=True)
    assert result.succeeded, result.reason
    ended = {p["id"]: p for p in told(g)["pieces"]}
    assert [ended[i]["status"] for i in "abc"] == ["succeeded", "failed", "succeeded"]
    assert ended["b"]["reason"] == "internal error: OperationalError: database is locked"
    assert ended["b"]["used"]["tokens"] == 0 and result.steps == 3 + 2 * 2
    tree = load_tree(g.harness.store, result.run_id)
    assert tree_problems(g.harness.store, tree) == [] and "never started" in render_tree(tree)


@pytest.mark.parametrize("most", [1, 2])
def test_no_more_than_allowed_work_at_once(tmp_path: Path, most: int) -> None:
    lock, seen, now = threading.Lock(), [0], set()

    def on_event(event: Event) -> None:
        with lock:
            if event.type == "run.started":
                now.add(event.run_id)
            elif event.type == "run.finished":
                now.discard(event.run_id)
            seen[0] = max(seen[0], len(now) - 1)

    g = Genesis(tmp_path, max_parallel=most)
    pieces = [piece(f"p{i}") for i in range(6)]
    children = [works(f"p{i}") for i in range(6)]
    result = go(g, [turn(team(*pieces)), turn(write()), DONE], children, lambda *_: None, on_event=on_event)
    assert result.succeeded and len(result.children) == 6 and seen[0] <= most


def test_a_piece_starts_as_soon_as_its_own_needs_are_met(tmp_path: Path) -> None:
    """d needs only b, so it must not wait for the slow a."""
    d_is_done = threading.Event()

    def at(name: str, n: int) -> None:
        if name == "a" and n == 0:
            assert d_is_done.wait(LONG)
        if name == "d" and n == 1:
            d_is_done.set()

    g = Genesis(tmp_path)
    form = team(piece("a"), piece("b"), piece("d", needs=["b"]))
    result = go(g, [turn(form), turn(write()), DONE], [works(i) for i in "abd"], at)
    assert result.succeeded and [p["id"] for p in told(g)["pieces"]] == ["a", "b", "d"]


def in_order(*names: str) -> Callable[[str, int], None]:
    """Makes the agents finish in this order."""
    done = {name: threading.Event() for name in names}

    def at(name: str, n: int) -> None:
        before = names.index(name) - 1
        if n == 1 and before >= 0:
            assert done[names[before]].wait(LONG)

    def on_event(event: Event) -> None:
        if event.type == "delegation.finished":
            done[event.payload["piece"]].set()

    at.on_event = on_event  # type: ignore[attr-defined]
    return at


def test_who_is_faster_changes_nothing_the_planner_sees(tmp_path: Path) -> None:
    prices = {"scripted/scripted": {"input_per_mtok": 0.1, "output_per_mtok": 0.7}}  # sums that round
    again = team(piece("late", objective="The rest."), piece("later", objective="And that."))
    turns = [turn(team(*ABC)), turn(again), turn(write()), DONE]
    children = [*(works(i, note=i * 50) for i in "abc"), works("late"), works("later")]
    seen, runs = [], []
    for n, order in enumerate(("abc", "cba", "bca")):
        g = Genesis(tmp_path / str(n), policy={"prices": prices})
        at = in_order(*order, "late", "later")
        result = go(g, turns, children, at, on_event=at.on_event, record=n == 0)  # type: ignore[attr-defined]
        assert result.succeeded, result.reason
        finished = [p["piece"] for p in events(result, "delegation.finished")]
        assert "".join(finished[:3]) == order
        seen.append((g.adapter.requests, result.cost_usd, result.children))
        runs.append(unordered(everything(g.harness, result)))
        if n == 0:
            recording = result.recording
    assert seen[0] == seen[1] == seen[2] and runs[0] == runs[1] == runs[2]

    g = Genesis(tmp_path / "replay", policy={"prices": prices})
    replayed = g.harness.run(planner_task(), planner(), adapter=ReplayAdapter.from_file(recording))
    assert replayed.succeeded and unordered(everything(g.harness, replayed)) == runs[0]


def test_one_that_breaks_does_not_stop_the_others(tmp_path: Path) -> None:
    def at(name: str, _n: int) -> None:
        if name == "b":
            raise RuntimeError("boom")

    g = Genesis(tmp_path)
    result = go(g, [turn(team(*ABC)), turn(write()), DONE], [works(i) for i in "abc"], at)
    assert result.succeeded
    answer = {p["id"]: p for p in told(g)["pieces"]}
    assert [answer[i]["status"] for i in "abc"] == ["succeeded", "failed", "succeeded"]
    assert "boom" in answer["b"]["reason"]


def test_ctrl_c_stops_everyone_and_charges_everyone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """b is stopped by Ctrl+C. a stops at its next step. c hangs in its model: it is given up on, and charged
    its whole part."""
    monkeypatch.setattr(orbis.genesis, "STOP_SECONDS", 1.0)
    let_c_go, c_hangs, a_waits = threading.Event(), threading.Event(), threading.Event()
    trees: list[Any] = []

    def at(name: str, n: int) -> None:
        if name == "c":
            c_hangs.set()
            assert let_c_go.wait(LONG)
        elif name == "a" and n == 0:
            a_waits.set()
            assert trees[0].stop.wait(LONG)
        elif name == "b":
            assert c_hangs.wait(LONG) and a_waits.wait(LONG)
            raise KeyboardInterrupt

    original = orbis.genesis._announce

    def announce(run: Any, *args: Any) -> None:
        trees.append(run.tree)
        original(run, *args)

    monkeypatch.setattr(orbis.genesis, "_announce", announce)
    g = Genesis(tmp_path)
    try:
        with pytest.raises(KeyboardInterrupt):
            go(g, [turn(team(*ABC)), DONE], [works(i) for i in "abc"], at)
    finally:
        let_c_go.set()
    root = next(r for r in g.harness.store.list_runs(10) if (r.agent_ref or "").startswith("planner"))
    trace = g.harness.store.events(root.run_id)
    children = trace[-1].payload["children"]
    assert root.status == "cancelled" and [c["status"] for c in children] == [
        "cancelled",
        "cancelled",
        "interrupted",
    ]
    part = next(e.payload["limits"] for e in trace if e.type == "delegation.started")
    assert children[2]["steps"] == part["max_steps"] and children[2]["total_tokens"] == part["max_tokens"]
    ended = {e.payload["piece"]: e.payload["status"] for e in trace if e.type == "delegation.finished"}
    assert ended == {"a": "cancelled", "b": "cancelled", "c": "interrupted"}
    for thread in threading.enumerate():
        if thread.name == "orbis-c":
            thread.join(LONG)


def test_many_agents_write_their_traces_at_once(tmp_path: Path) -> None:
    g = Genesis(tmp_path, max_agents=16, max_parallel=16)
    names = [f"p{i}" for i in range(13)]
    all_here = threading.Barrier(13)

    def at(_piece: str, n: int) -> None:
        if n == 0:
            all_here.wait(LONG)

    form = team(*(piece(n) for n in names))
    result = go(g, [turn(form), turn(write()), DONE], [works(n) for n in names], at)
    assert result.succeeded and [p["status"] for p in told(g)["pieces"]] == ["succeeded"] * 13
    for run in g.harness.store.list_runs(20):
        assert g.harness.store.verify_chain(run.run_id).ok
