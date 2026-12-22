"""One agent or a team? Runs the same tasks both ways and compares turns, tokens, cost, time and checks.

``python -m orbis.team_bench``: the three built-in jobs with fixed scripts. Offline and free. This shows what
the harness adds when work goes through helpers; it can't show whether a team does better work.

``python -m orbis.team_bench --task T --policy P --one A --team B [--runs N]``: your own task with real
models. It prints the most this can cost and stops, unless you add ``--yes``. Method, expectations and
results: docs/milestone-4.md.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from statistics import median
from typing import Any

from .contracts import AgentGenome, HarnessPolicy, TaskContract, load_genome, load_policy, load_task
from .errors import OrbisError
from .harness import Harness
from .models.scripted import ScriptedAdapter
from .team import AgentRegistry

JOBS = (("A: 1 small file", 1, 1_000), ("B: 4 small files", 4, 1_000), ("C: 4 large files", 4, 40_000))
TOOLS = ["read_file", "write_file", "delegate"]


def _agent(name: str, tools: list[str]) -> AgentGenome:
    return AgentGenome.model_validate(
        {
            "orbis_genome": "1",
            "name": name,
            "version": "0.1.0",
            "purpose": "Summarises text files.",
            "model": {"provider": "scripted", "model": "scripted"},
            "tools": tools,
        }
    )


def _call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


def _summary(n: int) -> str:
    return f"Summary of file {n}. " + "It says what the file says, in a few words. " * 5


def scripted_job(files: int, size: int) -> tuple[TaskContract, list[Any], list[Any], list[Any]]:
    """The task, one agent's turns, the coordinator's turns, and the helpers' turns."""
    numbers = range(1, files + 1)
    text = "Some words that fill the file up to its size. "
    task = TaskContract.model_validate(
        {
            "orbis_task": "1",
            "task_id": "summaries",
            "objective": "Write a short summary of each input file, in<n>.txt, to out<n>.txt.",
            "deliverables": [f"out{n}.txt" for n in numbers],
            "inputs": [
                {"path": f"in{n}.txt", "content": f"File {n}. " + (text * (size // len(text) + 1))[:size]}
                for n in numbers
            ],
            "allowed_tools": TOOLS,
            "limits": {"max_steps": 50, "max_tool_calls": 50, "max_tokens": 500_000, "max_attempts": 1},
            "verification": [
                {"type": "file_contains", "path": f"out{n}.txt", "text": f"Summary of file {n}."}
                for n in numbers
            ],
        }
    )
    work = [
        [_call("read_file", path=f"in{n}.txt"), _call("write_file", path=f"out{n}.txt", content=_summary(n))]
        for n in numbers
    ]
    one = [turn for pair in work for turn in pair] + [{"text": "Every summary is written."}]
    lead = [
        _call(
            "delegate",
            agent="helper",
            objective=f"Write a short summary of in{n}.txt to out{n}.txt.",
            reason="Each file can be summarised on its own.",
            files=[f"in{n}.txt"],
            deliverables=[f"out{n}.txt"],
        )
        for n in numbers
    ] + [{"text": "Every summary is written."}]
    helpers = [
        {"agent": "helper", "turns": [*pair, {"text": f"out{n}.txt is written."}]}
        for n, pair in zip(numbers, work, strict=True)
    ]
    return task, one, lead, helpers


def measure(harness: Harness, task: TaskContract, agent: AgentGenome, adapter: Any = None) -> dict[str, Any]:
    start = time.perf_counter()
    result = harness.run(task, agent, adapter=adapter)
    return {
        "status": result.status,
        "checks_passed": sum(c.passed for c in result.checks),
        "turns": result.steps,
        "tokens": result.total_tokens,
        "cost_usd": round(result.cost_usd, 6),
        "seconds": round(time.perf_counter() - start, 3),
        "child_runs": len(result.children),
    }


def compare(name: str, one: list[dict[str, Any]], team: list[dict[str, Any]]) -> dict[str, Any]:
    def middle(runs: list[dict[str, Any]]) -> dict[str, Any]:
        numbers = ("turns", "tokens", "cost_usd", "seconds", "child_runs")
        passed = sum(r["status"] == "succeeded" for r in runs)
        return {"passed": passed, "runs": len(runs), **{k: median(r[k] for r in runs) for k in numbers}}

    a, b = middle(one), middle(team)
    ratio = round(b["tokens"] / a["tokens"], 2) if a["tokens"] else None
    return {"job": name, "one": a, "team": b, "tokens_team_vs_one": ratio}


def scripted(state: Path, runs: int) -> list[dict[str, Any]]:
    policy = HarnessPolicy.model_validate(
        {"team": {"agents": {"helper": "helper.yaml"}, "delegates": {"lead": ["helper"]}}}
    )
    agents = AgentRegistry({"helper": _agent("helper", ["read_file", "write_file"])})
    rows = []
    with Harness(state_dir=state, policy=policy, agents=agents) as harness:
        for name, files, size in JOBS:
            task, one, lead, helpers = scripted_job(files, size)
            rows.append(
                compare(
                    name,
                    [
                        measure(harness, task, _agent("solo", TOOLS[:2]), ScriptedAdapter(one))
                        for _ in range(runs)
                    ],
                    [
                        measure(
                            harness,
                            task,
                            _agent("lead", ["delegate"]),
                            ScriptedAdapter(lead, children=helpers),
                        )
                        for _ in range(runs)
                    ],
                )
            )
    return rows


def table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Job | Who | Passed | Model turns | Tokens | Est. cost | Seconds |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        for who, key in (("one agent", "one"), ("team", "team")):
            r = row[key]
            lines.append(
                f"| {row['job']} | {who} | {r['passed']}/{r['runs']} | {r['turns']:g} | {r['tokens']:,.0f} | "
                f"${r['cost_usd']:.4f} | {r['seconds']:.2f} |"
            )
        lines.append(f"| | tokens, team / one agent | | | **{row['tokens_team_vs_one']}** | | |")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m orbis.team_bench", description=__doc__.split("\n")[0])
    parser.add_argument("--task", type=Path)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--one", type=Path, help="agent file of the single agent")
    parser.add_argument("--team", type=Path, help="agent file of the team's coordinator")
    parser.add_argument("--runs", type=int, default=5, help="runs each way; the table shows medians")
    parser.add_argument(
        "--yes", action="store_true", help="really run the given agents, which can cost money"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    own = [args.task, args.policy, args.one, args.team]
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if any(own) and not all(own):
        parser.error("--task, --policy, --one and --team go together")
    try:
        with tempfile.TemporaryDirectory(prefix="orbis-team-bench-", ignore_cleanup_errors=True) as tmp:
            if not any(own):
                rows = scripted(Path(tmp), args.runs)
            else:
                task, policy = load_task(args.task), load_policy(args.policy)
                agents = AgentRegistry.load(policy, args.policy.parent)
                one, lead = load_genome(args.one), load_genome(args.team)
                ceiling = min(
                    policy.ceilings.max_cost_usd,
                    policy.defaults.max_cost_usd
                    if task.limits.max_cost_usd is None
                    else task.limits.max_cost_usd,
                )
                most = ceiling * args.runs * 2
                if not args.yes:
                    print(f"This makes {args.runs * 2} runs with the models in the agent files.")
                    print(f"The most it can cost, by the policy's prices: ${most:.2f}. Add --yes to do it.")
                    return 2
                with Harness(state_dir=Path(tmp), policy=policy, agents=agents) as harness:
                    rows = [
                        compare(
                            task.task_id or args.task.name,
                            [measure(harness, task, one) for _ in range(args.runs)],
                            [measure(harness, task, lead) for _ in range(args.runs)],
                        )
                    ]
    except OrbisError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rows, indent=1) if args.json else table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
