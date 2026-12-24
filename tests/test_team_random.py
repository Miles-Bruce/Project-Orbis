"""Random teams with nested helpers: whatever they ask for and whatever they do, the root task's limits hold
and nothing a child used goes uncounted. Seeded, so a failure can be repeated."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import HarnessPolicy
from orbis.harness import Harness
from orbis.models.base import ModelRequest
from orbis.models.scripted import ScriptedAdapter, ScriptTurn
from orbis.team import AgentRegistry

from .conftest import make_genome, make_task
from .test_delegation import ask, turn, write

NAMES = ["a", "b", "c", "d"]
TOOLS = ["read_file", "write_file", "delegate"]


class Unpredictable(ScriptedAdapter):
    """Decides at random, turn by turn: write, hand work on (within the rules or not), or stop."""

    def __init__(self, rng: random.Random) -> None:
        super().__init__([])
        self.rng = rng

    def for_child(self, agent: str) -> ScriptedAdapter:
        return Unpredictable(self.rng)

    def form(self) -> dict[str, Any]:
        r = self.rng
        amounts = {
            "steps": r.choice([1, 3, 1000]),
            "tool_calls": r.choice([0, 2, 1000]),
            "tokens": r.choice([1, 5000, 10**9]),
            "cost_usd": r.choice([0, 0.01, 1000]),
            "seconds": r.choice([60, 10**6]),  # not so short that a slow computer reaches it
        }
        return ask(
            agent=r.choice([*NAMES, *NAMES, "nobody"]),
            objective=f"Job {r.randrange(30)}",
            tools=r.choice([None, TOOLS, TOOLS, TOOLS, ["launch"]]),
            deliverables=[r.choice(["out.txt", "b.txt"])],
            limits={k: v for k, v in amounts.items() if r.random() < 0.15},
        )

    def complete(self, request: ModelRequest, *, timeout: float) -> Any:
        r = self.rng
        calls = [r.choice([write, self.form, self.form])() for _ in range(r.choice([0, 1, 2, 2, 3]))]
        self.turns.append(ScriptTurn.model_validate(turn(*calls, output_tokens=r.randrange(1, 900))))
        return super().complete(request, timeout=timeout)


@pytest.mark.parametrize("seed", range(12))
def test_a_random_team_stays_inside_the_roots_limits(tmp_path: Path, seed: int) -> None:
    rng = random.Random(seed)
    most_runs = rng.choice([2, 6, 12])
    policy = HarnessPolicy.model_validate(
        {
            "team": {
                "agents": {n: f"{n}.yaml" for n in NAMES},
                "delegates": {n: [m for m in NAMES if m != n] for n in NAMES},
                "max_runs": most_runs,
                "max_depth": rng.choice([1, 3, 4, 4]),
                "max_share": rng.choice([0.3, 0.8, 0.99]),
            },
            "prices": {"scripted/scripted": {"input_per_mtok": 5, "output_per_mtok": 25}},
        }
    )
    limits = {
        "max_steps": rng.choice([8, 30, 50]),
        "max_tool_calls": rng.choice([10, 60, 90]),
        "max_tokens": rng.choice([60_000, 400_000]),
        "max_cost_usd": rng.choice([0.3, 1.9]),
        "max_attempts": 3,
    }
    agents = AgentRegistry({n: make_genome(name=n, tools=TOOLS) for n in NAMES})
    with Harness(state_dir=tmp_path, policy=policy, agents=agents) as harness:
        harness.store._conn.execute("PRAGMA synchronous=OFF")  # faster; nothing here is about crashes
        result = harness.run(
            make_task(allowed_tools=TOOLS, limits=limits), agents.get("a"), adapter=Unpredictable(rng)
        )
        assert "internal error" not in (result.reason or "")
        events = {r.run_id: harness.store.events(r.run_id) for r in harness.store.list_runs(100)}
        assert all(harness.store.verify_chain(run_id).ok for run_id in events)
    assert result.steps <= limits["max_steps"] and result.tool_calls <= limits["max_tool_calls"]
    assert result.total_tokens <= limits["max_tokens"] and result.cost_usd <= limits["max_cost_usd"] + 1e-9
    assert len(events) - 1 <= most_runs

    def every(kind: str) -> list[dict[str, Any]]:
        return [e.payload for run in events.values() for e in run if e.type == kind]

    replies = every("model.response")
    assert len(replies) == result.steps
    assert sum(p["input_tokens"] + p["output_tokens"] for p in replies) == result.total_tokens
    assert sum(p["cost_usd"] for p in replies) == pytest.approx(result.cost_usd, abs=1e-4)
    assert len(every("tool.requested")) == result.tool_calls


def test_the_random_teams_really_nest(tmp_path: Path) -> None:
    """If they stopped using helpers of helpers, the test above would pass without testing much."""
    test_a_random_team_stays_inside_the_roots_limits(tmp_path, 5)
    with Harness(state_dir=tmp_path) as harness:
        first = [harness.store.events(r.run_id)[0].payload for r in harness.store.list_runs(100)]
    assert len(first) >= 5 and any((p.get("parent") or {}).get("depth") == 2 for p in first)
