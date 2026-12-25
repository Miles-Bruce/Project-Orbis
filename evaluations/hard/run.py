"""Can a small model improve another agent's instructions, when there is room to improve?

The method, and what is expected, are in README.md. The agents and the policy are those of ../compare.

    python evaluations/hard/run.py <folder for the results> <folder for the runs>

Every step writes its own file. Start it again after an interruption: finished steps are skipped.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import yaml

from orbis import Harness
from orbis.cli import main as orbis
from orbis.compare import ended_outside
from orbis.contracts import load_genome, load_policy, load_task

HERE = Path(__file__).resolve().parent
COMPARE = HERE.parent / "compare"
AGENTS = COMPARE / "agents"
REGIONS = ("North", "South", "East", "West")
PRODUCTS = ("lamp", "chair", "clock")
MONTHS = ("January", "February", "March")
JUDGED = ("region-total", "product-total", "best-region")
PRACTICE = ("month-total", "best-product")
START, FITS, PILOT_ROUNDS = 3, range(2, 5), 3  # 2 to 4 of the 6 pilot runs passed: close enough to half
RUNS = 12


class Level(NamedTuple):
    orders: int
    prices: bool = False  # the revenue isn't given: units times the price in a second file
    returned: bool = False  # orders listed in a third file don't count
    discount: bool = False  # orders of more than 100 units cost 10 percent less


LEVELS = {
    1: Level(8),
    2: Level(8, prices=True),
    3: Level(12, prices=True, returned=True),
    4: Level(12, prices=True, returned=True, discount=True),
    5: Level(24, prices=True, returned=True, discount=True),
}


class Order(NamedTuple):
    number: int
    month: str
    region: str
    product: str
    units: int


class Data(NamedTuple):
    orders: list[Order]
    prices: dict[str, int]
    returned: list[int]


def data(name: str, level: int) -> Data:
    """Always the same for the same task and level."""
    rng, kind = random.Random(f"{name}/{level}"), LEVELS[level]  # noqa: S311 (test data, not a secret)
    orders = [
        Order(n, rng.choice(MONTHS), rng.choice(REGIONS), rng.choice(PRODUCTS), rng.randrange(12, 190))
        for n in range(1, kind.orders + 1)
    ]
    # Prices are multiples of 10, so the discount leaves whole numbers.
    prices = {p: rng.randrange(20, 95) * 10 for p in PRODUCTS}
    return Data(orders, prices, sorted(rng.sample(range(1, kind.orders + 1), kind.orders // 4)))


def revenue(order: Order, given: Data, level: int) -> int:
    full = order.units * given.prices[order.product]
    if LEVELS[level].returned and order.number in given.returned:
        return 0
    return full * 9 // 10 if LEVELS[level].discount and order.units > 100 else full


def question(name: str, level: int) -> tuple[str, str, str]:
    """What is asked, the form of the answer, and the right answer."""
    given = data(name, level)
    # Ask about something that has orders which count, so that the answer is never 0.
    first = next(o for o in given.orders if revenue(o, given, level))

    def total(field: str, value: str) -> int:
        return sum(revenue(o, given, level) for o in given.orders if getattr(o, field) == value)

    kind, _, field = name.rpartition("-")
    if field == "total":
        value = getattr(first, kind)
        return f"the total revenue of the {kind} {value}", "Total: <number>", f"Total: {total(kind, value)}"
    choices = {"region": REGIONS, "product": PRODUCTS}[field]
    best = max(choices, key=lambda value: total(field, value))
    return (
        f"the {field} with the highest total revenue, and that revenue",
        f"Best {field}: <name>, <number>",
        f"Best {field}: {best}, {total(field, best)}",
    )


def task(name: str, level: int) -> dict[str, Any]:
    (asked, form, answer), given, kind = question(name, level), data(name, level), LEVELS[level]
    header = "order,month,region,product,units" + ("" if kind.prices else ",revenue")
    lines = [
        ",".join(map(str, o)) + ("" if kind.prices else f",{revenue(o, given, level)}") for o in given.orders
    ]
    files = {"orders.csv": [header, *lines]}
    rules = []
    if kind.prices:
        files["prices.csv"] = ["product,price", *(f"{p},{price}" for p, price in given.prices.items())]
        rules.append("The revenue of an order is its units times the price of its product in prices.csv.")
    if kind.returned:
        files["returned.csv"] = ["order", *map(str, given.returned)]
        rules.append("Orders listed in returned.csv don't count.")
    if kind.discount:
        rules.append("An order of more than 100 units costs 10 percent less.")
    return {
        "orbis_task": "1",
        "task_id": name,
        "objective": f"Write report.txt with {asked}, according to orders.csv.",
        "deliverables": ["report.txt"],
        "requirements": [
            *rules,
            f"report.txt holds exactly one line: '{form}'. No spaces or commas inside a number.",
        ],
        "inputs": [{"path": path, "content": "\n".join(text) + "\n"} for path, text in files.items()],
        "allowed_tools": ["read_file", "write_file"],
        "limits": {
            "max_steps": 10,
            "max_tool_calls": 10,
            "max_tokens": 60_000,
            "max_cost_usd": 0.01,
            "timeout_seconds": 420,
            "max_attempts": 1,
        },
        "verification": [{"type": "file_matches", "path": "report.txt", "pattern": rf"\A{answer}\s*\Z"}],
    }


def write_level(folder: Path, level: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    suite = {
        "orbis_suite": "1",
        "name": "proposal",
        "tasks": [f"{t}.yaml" for t in JUDGED],
        "practice": [f"{t}.yaml" for t in PRACTICE],
        "runs": RUNS,
        "max_token_increase": 1.0,  # working step by step is worth up to twice the tokens
    }
    for name, content in {"suite": suite, **{t: task(t, level) for t in (*JUDGED, *PRACTICE)}}.items():
        (folder / f"{name}.yaml").write_text(yaml.safe_dump(content, sort_keys=False), encoding="utf-8")


def choose(passed: Callable[[int], int]) -> tuple[int | None, dict[int, int]]:
    """One level harder after more passes than fit, one easier after fewer. No level twice: then none fits."""
    level, seen = START, {}
    while level in LEVELS and level not in seen:
        seen[level] = passed(level)
        if seen[level] in FITS:
            return level, seen
        level += 1 if seen[level] >= FITS.stop else -1
    return None, seen


def pilot(results: Path, state: Path) -> int | None:
    """The hasty agent on the practice tasks only."""
    file = results / "pilot.json"
    if not file.exists():
        agent, rows = load_genome(AGENTS / "hasty.yaml"), []
        with Harness(state_dir=state, policy=load_policy(COMPARE / "policy.yaml")) as harness:

            def passed(level: int) -> int:
                before = len(rows)
                for number in range(1, PILOT_ROUNDS + 1):
                    for name in PRACTICE:
                        result = harness.run(load_task(state / "tasks" / str(level) / f"{name}.yaml"), agent)
                        if ended_outside(result.status, result.reason):
                            sys.exit(f"the model's server failed: {result.reason}")
                        rows.append([level, name, number, result.run_id, result.status, result.total_tokens])
                        print("  pilot", *rows[-1], flush=True)
                return sum(row[4] == "succeeded" for row in rows[before:])

            chosen, seen = choose(passed)
        save(file, {"passed_of_6": seen, "chosen": chosen, "runs": rows})
    level = json.loads(file.read_text(encoding="utf-8"))["chosen"]
    return None if level is None else int(level)


def save(file: Path, content: Any) -> None:
    file.write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("results", type=Path)
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    results, state = args.results.resolve(), args.state.resolve()
    results.mkdir(parents=True, exist_ok=True)
    for number in LEVELS:
        write_level(state / "tasks" / str(number), number)
    level = pilot(results, state)
    if level is None:
        print("no level fits: the tasks are too easy or too hard for this model. That is the result")
        return 0

    suite = str(state / "tasks" / str(level) / "suite.yaml")
    hasty, policy = str(AGENTS / "hasty.yaml"), ["--policy", str(COMPARE / "policy.yaml"), "--yes"]
    proposed, out = results / "proposed.yaml", results / "proposal.json"
    for attempt in (1, 2):
        if not proposed.exists():
            print(f"proposal, attempt {attempt}", flush=True)
            files = [suite, "--agent", hasty, "--by", str(AGENTS / "coach.yaml"), "--out", str(proposed)]
            orbis(["--state-dir", str(state), "propose", *files, *policy])
    if not proposed.exists():
        print("the coach made no usable proposal in two attempts. That is the result")
        return 0
    if not out.exists():
        files = [suite, "--old", hasty, "--new", str(proposed), "--out", str(out)]
        code = orbis(["--state-dir", str(state), "compare", *files, *policy])
        if code:
            return code
        if json.loads(out.read_text(encoding="utf-8"))["verdict"] == "incomplete":
            out.rename(out.with_suffix(".incomplete.json"))
            print("incomplete; start again when the model's server works")
            return 1
    print("finished")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
