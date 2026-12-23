"""Does ``orbis compare`` tell good changes from bad ones with a real, small model?

And can that model propose a better version? The method, and what was expected, are in README.md.

    python evaluations/compare/run.py <folder for the results> <folder for the runs>

Every step writes its own file. Start it again after an interruption: finished steps are skipped.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

import yaml

from orbis import Harness
from orbis.cli import main as orbis
from orbis.compare import ended_outside
from orbis.contracts import load_genome, load_policy, load_task

HERE = Path(__file__).resolve().parent
AGENTS = HERE / "agents"
ROWS = {"easy": 8, "medium": 16, "hard": 28}  # of the table: more rows, more to get wrong
REGIONS = ("North", "South", "East", "West")
PRODUCTS = ("lamp", "chair", "clock")
JUDGED = ("region-total", "large-orders", "best-region")
PRACTICE = ("product-total", "weakest-product")


def table(name: str, rows: int) -> list[tuple[str, str, int, int]]:
    """Always the same table for the same task and size."""
    rng = random.Random(f"{name}/{rows}")  # noqa: S311 (test data, not a secret)
    return [
        (rng.choice(REGIONS), rng.choice(PRODUCTS), rng.randrange(12, 240), rng.randrange(105, 995))
        for _ in range(rows)
    ]


def question(name: str, rows: int) -> tuple[str, str, str]:
    """What is asked, the form of the answer, and the right answer."""
    data = table(name, rows)

    def total(column: int, wanted: str, number: int) -> int:
        return sum(int(row[number]) for row in data if row[column] == wanted)

    if name == "region-total":
        region = data[0][0]
        return f"the total revenue of the region {region}", "Total: <number>", f"Total: {total(0, region, 3)}"
    if name == "large-orders":
        count = sum(row[2] > 100 for row in data)
        return "how many rows have more than 100 units", "Rows: <number>", f"Rows: {count}"
    if name == "best-region":
        best = max(REGIONS, key=lambda r: total(0, r, 3))
        return "the region with the highest total revenue", "Best region: <name>", f"Best region: {best}"
    if name == "product-total":
        product = data[0][1]
        return (
            f"the total units of the product {product}",
            "Units: <number>",
            f"Units: {total(1, product, 2)}",
        )
    worst = min(PRODUCTS, key=lambda p: total(1, p, 2))
    return (
        "the product with the fewest units in total",
        "Weakest product: <name>",
        f"Weakest product: {worst}",
    )


def task(name: str, rows: int) -> dict[str, Any]:
    asked, form, answer = question(name, rows)
    lines = ["row,region,product,units,revenue"]
    lines += [f"{n},{r},{p},{u},{v}" for n, (r, p, u, v) in enumerate(table(name, rows), start=1)]
    return {
        "orbis_task": "1",
        "task_id": name,
        "objective": f"Write report.txt with {asked}, according to data.csv.",
        "deliverables": ["report.txt"],
        "requirements": [f"report.txt holds exactly one line: '{form}'. No spaces or commas in numbers."],
        "inputs": [{"path": "data.csv", "content": "\n".join(lines) + "\n"}],
        "allowed_tools": ["read_file", "write_file"],
        "limits": {
            "max_steps": 8,
            "max_tool_calls": 8,
            "max_tokens": 40_000,
            "max_cost_usd": 0.01,
            "timeout_seconds": 300,
            "max_attempts": 1,
        },
        "verification": [{"type": "file_matches", "path": "report.txt", "pattern": rf"\A{answer}\s*\Z"}],
    }


def write_level(folder: Path, rows: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in (*JUDGED, *PRACTICE):
        (folder / f"{name}.yaml").write_text(
            yaml.safe_dump(task(name, rows), sort_keys=False), encoding="utf-8"
        )
    for name, runs in (("control", 5), ("broken", 3), ("proposal", 8)):
        suite = {
            "orbis_suite": "1",
            "name": name,
            "tasks": [f"{t}.yaml" for t in JUDGED],
            "practice": [f"{t}.yaml" for t in PRACTICE],
            "runs": runs,
            "max_token_increase": 1.0,  # working step by step is worth up to twice the tokens
        }
        (folder / f"{name}.yaml").write_text(yaml.safe_dump(suite, sort_keys=False), encoding="utf-8")


def pilot(results: Path, state: Path, tasks: Path) -> str:
    """The hasty agent on the practice tasks only. The table size at which it passes closest to half is used."""
    file = results / "pilot.json"
    if not file.exists():
        agent, passed, rows = load_genome(AGENTS / "hasty.yaml"), {}, []
        with Harness(state_dir=state, policy=load_policy(HERE / "policy.yaml")) as harness:
            for level in ROWS:
                passed[level] = 0
                for number in (1, 2):
                    for name in PRACTICE:
                        result = harness.run(load_task(tasks / level / f"{name}.yaml"), agent)
                        if ended_outside(result.status, result.reason):
                            sys.exit(f"the model's server failed: {result.reason}")
                        passed[level] += result.succeeded
                        rows.append([level, name, number, result.run_id, result.status, result.total_tokens])
                        print("  pilot", *rows[-1], flush=True)
        chosen = min(ROWS, key=lambda level: (abs(passed[level] - 2), -ROWS[level]))
        save(file, {"passed_of_4": passed, "chosen": chosen, "runs": rows})
    return str(json.loads(file.read_text(encoding="utf-8"))["chosen"])


def save(file: Path, data: Any) -> None:
    file.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("results", type=Path)
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    results, state = args.results.resolve(), args.state.resolve()
    results.mkdir(parents=True, exist_ok=True)
    tasks = state / "tasks"
    for level, rows in ROWS.items():
        write_level(tasks / level, rows)
    level = tasks / pilot(results, state, tasks)

    def compare(name: str, old: Path, new: Path) -> None:
        out = results / f"{name}.json"
        if out.exists():
            return
        files = [str(level / f"{name}.yaml"), "--old", str(old), "--new", str(new), "--out", str(out)]
        code = orbis(
            ["--state-dir", str(state), "compare", *files, "--policy", str(HERE / "policy.yaml"), "--yes"]
        )
        if code:
            sys.exit(code)
        if json.loads(out.read_text(encoding="utf-8"))["verdict"] == "incomplete":
            out.rename(out.with_suffix(".incomplete.json"))
            sys.exit(f"{name}: incomplete; start again when the model's server works")

    compare("control", AGENTS / "careful.yaml", AGENTS / "copy.yaml")
    compare("broken", AGENTS / "careful.yaml", AGENTS / "broken.yaml")
    proposed = results / "proposed.yaml"
    for attempt in (1, 2):
        if not proposed.exists():
            print(f"proposal, attempt {attempt}", flush=True)
            files = [str(level / "proposal.yaml"), "--agent", str(AGENTS / "hasty.yaml")]
            files += ["--by", str(AGENTS / "coach.yaml"), "--out", str(proposed)]
            orbis(
                ["--state-dir", str(state), "propose", *files, "--policy", str(HERE / "policy.yaml"), "--yes"]
            )
    if proposed.exists():
        compare("proposal", AGENTS / "hasty.yaml", proposed)
    print("finished")


if __name__ == "__main__":
    main()
