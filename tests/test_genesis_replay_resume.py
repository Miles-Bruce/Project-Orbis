"""M8: a created team replays from one recording, and a crash inside it loses no budget, no finished work, and
repeats nothing. Every crash is real: another process is killed at an exact trace event."""

from __future__ import annotations

import json
import random
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import HarnessPolicy
from orbis.errors import ResumeRefused
from orbis.harness import Harness
from orbis.models.base import ModelRequest
from orbis.models.recording import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter, ScriptTurn

from .conftest import REPO_ROOT
from .test_delegation import DONE, call, turn, write
from .test_genesis import (
    PRICES,
    TEMPLATE,
    Genesis,
    events,
    new,
    piece,
    planner,
    planner_task,
    team,
    told,
    works,
)
from .test_team_replay_resume import everything

FORM = turn(team(piece("a"), piece("b", new_agent=new("counter")), piece("out", needs=["a", "b"])))
CHILDREN = [works("a"), works("b", agent="new:counter"), works("out")]


def unordered(runs: list[Any]) -> list[str]:
    """Agents that work at the same time may start and end in another order in a replay. What each did, and
    what the planner's trace says about it, must be the same."""
    return sorted(json.dumps(sorted(json.dumps(e, sort_keys=True) for e in run)) for run in runs)


def test_one_recording_replays_a_created_team_identically(tmp_path: Path) -> None:
    live = Genesis(tmp_path / "live", ask_first=True)
    turns = [
        FORM,
        turn(team(piece("late", agent="new:counter", files=["a.txt"]))),
        DONE,
    ]
    children = [*CHILDREN, works("late", agent="new:counter")]
    first = live.run(turns, children, approver=lambda _r: True, record=True)
    assert first.succeeded and first.recording is not None

    def never(_request: Any) -> bool:
        raise AssertionError("a replay asks nobody")

    again = Genesis(tmp_path / "again", ask_first=True)
    replay = ReplayAdapter.from_file(first.recording)
    second = again.harness.run(planner_task(), planner(), adapter=replay, approver=never)
    assert second.succeeded, second.reason
    before, after = everything(live.harness, first), everything(again.harness, second)
    assert len(before) == 5 and unordered(before) == unordered(after)
    answers = [told(g, n) for g in (live,) for n in (0, 1)]
    assert [p["id"] for a in answers for p in a["pieces"]] == ["a", "b", "out", "late"]


def test_a_replay_with_another_template_is_a_divergence(tmp_path: Path) -> None:
    first = Genesis(tmp_path / "live").run([FORM, DONE], CHILDREN, record=True)
    assert first.recording is not None
    other = Genesis(tmp_path / "again", template={**TEMPLATE, "tools": ["write_file"]})
    replay = ReplayAdapter.from_file(first.recording)
    second = other.harness.run(planner_task(), planner(), adapter=replay)
    assert second.status == "failed" and "replay diverged" in second.reason


# ------------------------------------------------------------------------------------ crash and resume

_CRASH = """
import json, os, sys
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from orbis.models.scripted import ScriptedAdapter
from tests.test_genesis import Genesis, planner, planner_task
cfg = json.loads(sys.argv[1])

def crash(event):
    if [event.type, event.payload.get("piece")] == cfg["at"] or (
        cfg["at"][1] == event.payload.get("agent") and event.type == "run.created"
        and cfg["at"][0] == "run.created"
    ):
        os._exit(9)

g = Genesis(Path(cfg["state"]), max_parallel=1, ask_first=cfg["ask"])
adapter = ScriptedAdapter(cfg["turns"], children=cfg["children"])
g.harness.run(planner_task(), planner(), adapter=adapter, run_id="crashy", on_event=crash,
    approver=lambda _r: True)
raise SystemExit("the run finished without reaching the crash point")
"""


def crash(state: Path, event: str, where: str | None, ask: bool = False) -> Genesis:
    cfg = {"state": str(state), "at": [event, where], "turns": [FORM, DONE], "children": CHILDREN, "ask": ask}
    done = subprocess.run(
        [sys.executable, "-c", _CRASH, json.dumps(cfg), str(REPO_ROOT)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 9, done.stderr
    return Genesis(state, max_parallel=1, ask_first=ask)


def resume(g: Genesis, turns: list[Any], children: Any = (), approver: Any = None) -> Any:
    g.adapter = ScriptedAdapter(turns, children=children)
    return g.harness.resume("crashy", adapter=g.adapter, approver=approver)


def test_a_crash_keeps_finished_pieces_and_charges_the_one_cut_short(tmp_path: Path) -> None:
    g = crash(tmp_path, "run.created", "new:counter@0.1.0")
    result = resume(g, [turn(write()), DONE])
    assert result.succeeded, result.reason
    answer = {p["id"]: p["status"] for p in told(g)["pieces"]}
    assert answer == {"a": "succeeded", "b": "interrupted", "out": "not_started"}
    assert (result.workspace / "a.txt").read_text() == "made by a"
    assert [c["status"] for c in result.children] == ["succeeded", "interrupted"]
    assert result.steps == 1 + 2 + 2  # b had not called its model yet, so it cost nothing
    assert g.harness.store.verify_chain("crashy").ok


def test_files_of_a_piece_that_had_just_finished_still_arrive(tmp_path: Path) -> None:
    g = crash(tmp_path, "delegation.finished", "b")
    assert not (tmp_path / "state" / "runs" / "crashy" / "workspace" / "b.txt").exists()
    result = resume(g, [turn(write()), DONE])
    assert result.succeeded and (result.workspace / "b.txt").read_text() == "made by b"
    assert {p["id"]: p["status"] for p in told(g)["pieces"]}["b"] == "succeeded"


@pytest.mark.parametrize("yes", [True, False])
def test_a_team_cut_short_is_not_started_again_without_a_person(tmp_path: Path, yes: bool) -> None:
    g = crash(tmp_path, "delegation.started", "b")
    form = turn(team(piece("out", agent="new:reader", files=["a.txt"])))
    result = resume(g, [form, DONE], [works("out")], approver=lambda _r: yes)
    assert result.succeeded == yes
    rounds = [p["round"] for p in events(result, "delegation.started")]
    assert rounds == ([1, 1, 2] if yes else [1, 1])  # the created agent and the count of rounds are kept


def test_a_team_that_had_not_started_is_asked_for_once(tmp_path: Path) -> None:
    g = crash(tmp_path, "tool.requested", None)
    result = resume(g, [DONE], CHILDREN)
    assert result.succeeded and len(events(result, "agent.created")) == 2


def test_a_person_reads_the_instructions_again_if_the_team_was_never_planned(tmp_path: Path) -> None:
    g = crash(tmp_path, "agent.created", None, ask=True)
    asked: list[str] = []

    def yes(request: Any) -> bool:
        asked.append("\n".join(request.details))
        return True

    result = resume(g, [DONE], CHILDREN, approver=yes)
    assert result.succeeded, result.reason
    assert "You are a reader. Be exact." in asked[0] and "You are a counter. Be exact." in asked[0]
    made = [p["agent"] for p in events(result, "agent.created")]
    assert sorted(made) == ["new:counter", "new:reader"]  # recorded once each


def test_a_changed_file_of_a_finished_piece_stops_the_resume(tmp_path: Path) -> None:
    g = crash(tmp_path, "delegation.finished", "a")
    g.harness.recover()
    run_id = next(
        e.payload["child_run"] for e in g.harness.store.events("crashy") if e.type == "delegation.started"
    )
    (tmp_path / "state" / "runs" / run_id / "workspace" / "a.txt").write_text("other", encoding="utf-8")
    with pytest.raises(ResumeRefused, match="no longer the file"):
        resume(g, [DONE])


# ------------------------------------------------------------------------------------------ at random


class Unpredictable(ScriptedAdapter):
    """A planner that asks for random teams, within the rules or not, and agents that do random things. Each
    has its own source of chance, so what one does doesn't depend on when the others run."""

    def __init__(self, seed: str, child: bool = False, asks: bool = False) -> None:
        super().__init__([])
        self.asks = asks  # agents ask each other questions (M11), within the rules or not
        self.seed, self.rng, self.child = seed, random.Random(seed), child
        self.born: Counter[str | None] = Counter()

    def for_child(self, agent: str, piece: str | None = None) -> ScriptedAdapter:
        self.born[piece] += 1
        return Unpredictable(f"{self.seed}/{self.born[piece]}/{piece}", child=True, asks=self.asks)

    def form(self) -> dict[str, Any]:
        r, ids = self.rng, "abcdefgh"[: self.rng.choice([2, 3, 4] if self.asks else [1, 2, 3, 5, 8])]
        amounts = {
            "steps": r.choice([1, 3, 1000]),
            "tool_calls": r.choice([0, 2, 1000]),
            "tokens": r.choice([1, 5000, 10**9]),
            "cost_usd": r.choice([0, 0.01, 1000]),
            "seconds": r.choice([60, 10**6]),  # not so short that a slow computer reaches it
        }
        pieces = []
        for n, i in enumerate(ids):
            pool = ids[:n] if r.random() < 0.97 else ids
            who: dict[str, Any] = {"new_agent": new(r.choice(["x", "y", f"z{r.randrange(99)}"]))}
            if r.random() < 0.05:
                who = {"new_agent": new(tools=[r.choice(["create_team", "delegate", "launch"])])}
            elif r.random() < 0.2:
                who = {"agent": r.choice(["writer", "writer", "judge", "new:x"])}
            pieces.append(
                piece(
                    i,
                    objective=f"Job {r.randrange(1000)}",
                    needs=[p for p in pool if r.random() < (0.7 if self.asks else 0.3)],
                    limits={k: v for k, v in amounts.items() if r.random() < 0.04},
                    **who,
                )
            )
        return team(*pieces)

    def complete(self, request: ModelRequest, *, timeout: float) -> Any:
        r = self.rng
        mine = next((t for t in "abcdefgh" if f"- {t}.txt" in str(request.messages[0])), "out")
        options = [write(f"{mine}.txt", str(r.random())), call("read_file", path="a.txt"), self.form()]
        weights = [6, 1, 1] if self.child else [2, 1, 5]
        if self.asks and self.child:
            planner = "- planner (" in str(request.messages[0])
            options.append(
                call(
                    "ask_teammate",
                    piece=r.choice([*"aaaabbbc", *(["planner"] * 3 if planner else [])]),
                    question=f"Why {r.random()}?",
                )
            )
            # Most do their work first, or there would be nobody left to ask.
            weights = [1, 0, 0, 3] if self.requests else [1, 0, 0, 0]
        some = r.choice([0, 1, 1, 2])
        if self.asks and self.child:
            can = any(t.name == "ask_teammate" for t in request.tools)
            some = 1 if not self.requests else some if can or r.random() < 0.1 else 0
        calls = r.choices(options, weights, k=some)
        text = r.choice(["", "Because."]) if self.asks else ""
        self.turns.append(
            ScriptTurn.model_validate(turn(*calls, text=text, output_tokens=r.randrange(1, 900)))
        )
        return super().complete(request, timeout=timeout)


PAID = ("model.response", "question.answered")


def random_team(state: Path, seed: int, questions: int = 0, ask_planner: bool = False) -> list[Any]:
    """Run one, check every limit, and return the events of all its runs."""
    rng = random.Random(seed)
    most = 30 if questions else rng.choice([4, 12, 30])
    policy = HarnessPolicy.model_validate(
        {
            "genesis": {
                "planners": ["planner"],
                "template": TEMPLATE,
                "ask_first": False,
                "max_agents": most,
                "max_parallel": rng.choice([1, 3, 8]),
                "max_share": rng.choice([0.3, 0.7, 0.99]),
                "max_questions": questions,
                "ask_planner": ask_planner,
            },
            "team": {"agents": {"writer": "w", "judge": "j"}, "delegates": {"planner": ["writer"]}},
            "prices": {k: {**v, "output_per_mtok": 25} for k, v in PRICES.items()},
        }
    )
    limits = {
        "max_steps": rng.choice([20, 50]),
        "max_tool_calls": rng.choice([20, 90]),
        "max_tokens": rng.choice([60_000, 400_000]),
        "max_cost_usd": rng.choice([0.2, 1.9]),
        "max_attempts": 3,
    }
    if questions:  # room for a talk; the pieces still get small and strange limits
        limits |= {"max_steps": 50, "max_tool_calls": 90, "max_cost_usd": 1.9}
    g = Genesis(state)
    with Harness(state_dir=state / "random", policy=policy, agents=g.agents) as h:
        h.store._conn.execute("PRAGMA synchronous=OFF")  # faster; nothing here is about crashes
        result = h.run(
            planner_task(limits=limits), planner(), adapter=Unpredictable(str(seed), asks=questions > 0)
        )
        assert "internal error" not in result.reason, result.reason
        runs = h.store.list_runs(200)
        all_events = {r.run_id: h.store.events(r.run_id) for r in runs}
        assert all(h.store.verify_chain(run_id).ok for run_id in all_events)
        tools = {"read_file", "write_file", *(["ask_teammate"] if questions else [])}
        assert all(set(r.effective_tools) <= tools for r in runs[:-1])
        assert all(r.status not in ("running", "created", "verifying") for r in runs)
        compared = everything(h, result)
    assert result.steps <= limits["max_steps"] and result.tool_calls <= limits["max_tool_calls"]
    assert result.total_tokens <= limits["max_tokens"] and result.cost_usd <= limits["max_cost_usd"] + 1e-9
    assert len(all_events) - 1 <= most
    replies = [e.payload for run in all_events.values() for e in run if e.type in PAID]
    assert len(replies) == result.steps
    assert sum(p["input_tokens"] + p["output_tokens"] for p in replies) == result.total_tokens
    assert sum(p["cost_usd"] for p in replies) == pytest.approx(result.cost_usd, abs=1e-4)
    return compared


@pytest.mark.parametrize("seed", range(16))
def test_a_random_created_team_stays_inside_the_roots_limits(tmp_path: Path, seed: int) -> None:
    first = random_team(tmp_path / "1", seed)
    assert unordered(first) == unordered(random_team(tmp_path / "2", seed))  # whoever is faster


def test_the_random_teams_are_really_teams(tmp_path: Path) -> None:
    sizes = [len(random_team(tmp_path / str(seed), seed)) for seed in range(6)]
    assert max(sizes) >= 6
