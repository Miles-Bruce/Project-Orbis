"""Are an agent's programs right more often when it can run them? The method and what is expected: README.md.

    python evaluations/programs/run.py <folder for the results> <folder for the runs>

Every step writes its own file. Start it again after an interruption: finished steps are skipped.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from orbis import Harness
from orbis.cli import main as orbis
from orbis.compare import ended_outside
from orbis.contracts import load_genome, load_policy, load_task

HERE = Path(__file__).resolve().parent
TASKS: dict[str, dict[str, Any]] = yaml.safe_load((HERE / "tasks.yaml").read_text(encoding="utf-8"))
PILOT_RUNS, FITS = 4, (2, 1, 3)  # best first: a task that the agent always or never does shows nothing
FEWEST, MOST = 2, 3  # tasks in the comparison
RUNS = 12


def task(name: str) -> dict[str, Any]:
    about = TASKS[name]
    given, printed = about["example"]
    return {
        "orbis_task": "1",
        "task_id": name,
        "objective": f"Write {name}.py, a Python program that {about['does']}.",
        "deliverables": [f"{name}.py"],
        "requirements": [
            *about["requirements"],
            f"Example. Input:\n{given}\nIt prints:\n{printed}",
            "It uses only Python's standard library and prints nothing else.",
        ],
        "allowed_tools": ["read_file", "write_file", "run_python"],
        "limits": {
            "max_steps": 10,
            "max_tool_calls": 10,
            "max_tokens": 60_000,
            "max_cost_usd": 0.01,
            "timeout_seconds": 420,
            "max_attempts": 1,
        },
        "verification": [
            {
                "type": "program_output",
                "path": f"{name}.py",
                "cases": [{"input": given + "\n", "output": printed} for given, printed in about["cases"]],
            }
        ],
    }


def choose(passed: dict[str, int]) -> list[str]:
    """The tasks closest to half, at most MOST of them; none if too few fit."""
    fitting = [name for wanted in FITS for name in TASKS if passed[name] == wanted][:MOST]
    return fitting if len(fitting) >= FEWEST else []


def pilot(results: Path, state: Path) -> list[str]:
    """The agent that can't run programs, on every task."""
    file = results / "pilot.json"
    if not file.exists():
        agent, rows = load_genome(HERE / "agents" / "writer.yaml"), []
        with Harness(state_dir=state, policy=load_policy(HERE / "policy.yaml")) as harness:
            for number in range(1, PILOT_RUNS + 1):
                for name in TASKS:
                    result = harness.run(load_task(state / "tasks" / f"{name}.yaml"), agent)
                    if ended_outside(result.status, result.reason):
                        sys.exit(f"not the agent's fault, so the pilot stops: {result.reason}")
                    rows.append([name, number, result.run_id, result.status, result.total_tokens])
                    print("  pilot", *rows[-1], flush=True)
        passed = {name: sum(r[0] == name and r[3] == "succeeded" for r in rows) for name in TASKS}
        content = {"passed_of_4": passed, "chosen": choose(passed), "runs": rows}
        file.write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8")
    chosen: list[str] = json.loads(file.read_text(encoding="utf-8"))["chosen"]
    return chosen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("results", type=Path)
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    results, state = args.results.resolve(), args.state.resolve()
    results.mkdir(parents=True, exist_ok=True)
    (state / "tasks").mkdir(parents=True, exist_ok=True)
    for name in TASKS:
        text = yaml.safe_dump(task(name), sort_keys=False)
        (state / "tasks" / f"{name}.yaml").write_text(text, encoding="utf-8")
    chosen = pilot(results, state)
    if not chosen:
        print("too few tasks fit: they are too easy or too hard for this model. That is the result")
        return 0
    suite = {
        "orbis_suite": "1",
        "name": "programs",
        "tasks": [f"{name}.yaml" for name in chosen],
        "runs": RUNS,
        "max_token_increase": 3.0,  # trying a program takes more turns; a right one is worth up to 4 times
    }
    file, out = state / "tasks" / "suite.yaml", results / "comparison.json"
    file.write_text(yaml.safe_dump(suite, sort_keys=False), encoding="utf-8")
    if not out.exists():
        agents = [
            "--old",
            str(HERE / "agents" / "writer.yaml"),
            "--new",
            str(HERE / "agents" / "runner.yaml"),
        ]
        options = ["--policy", str(HERE / "policy.yaml"), "--out", str(out), "--yes"]
        if code := orbis(["--state-dir", str(state), "compare", str(file), *agents, *options]):
            return code
        if json.loads(out.read_text(encoding="utf-8"))["verdict"] == "incomplete":
            out.rename(out.with_suffix(".incomplete.json"))
            print("incomplete; start again when the model's server works")
            return 1
    print("finished")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
