"""The tasks for the next real-model test (evaluations/hard): right answers, and the pilot's rule."""

from __future__ import annotations

import csv
import importlib.util
import io
import re
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from orbis import Harness, ScriptedAdapter
from orbis.contracts import HarnessPolicy, load_genome, load_suite, load_task

from .conftest import REPO_ROOT


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("hard_run", REPO_ROOT / "evaluations" / "hard" / "run.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hard = _load()
NAMES = [*hard.JUDGED, *hard.PRACTICE]


def by_hand(task: dict[str, Any]) -> str:
    """The answer worked out again from what the agent sees: the files and the rules."""
    files = {i["path"]: list(csv.DictReader(io.StringIO(i["content"]))) for i in task["inputs"]}
    rules = " ".join(task["requirements"])
    prices = {row["product"]: Fraction(row["price"]) for row in files.get("prices.csv", [])}
    returned = {row["order"] for row in files.get("returned.csv", [])}
    assert ("returned.csv don't count" in rules) == bool(returned)

    def worth(row: dict[str, str]) -> Fraction:
        if row["order"] in returned:
            return Fraction(0)
        if "revenue" in row:
            return Fraction(row["revenue"])
        cut = "10 percent less" in rules and int(row["units"]) > 100
        return int(row["units"]) * prices[row["product"]] * (Fraction(9, 10) if cut else 1)

    totals: dict[tuple[str, str], Fraction] = {}
    for row in files["orders.csv"]:
        for field in ("month", "region", "product"):
            totals[field, row[field]] = totals.get((field, row[field]), Fraction(0)) + worth(row)
    if one := re.search(r"total revenue of the (\w+) (\w+),", task["objective"]):
        return f"Total: {totals[one[1], one[2]]}"
    field = re.search(r"with the (\w+) with the highest", task["objective"])
    assert field is not None
    found = sorted(((v, name) for (f, name), v in totals.items() if f == field[1]), reverse=True)
    assert found[0][0] > found[1][0], "two equally good answers"
    return f"Best {field[1]}: {found[0][1]}, {found[0][0]}"


@pytest.mark.parametrize("level", hard.LEVELS)
@pytest.mark.parametrize("name", NAMES)
def test_the_expected_answer_is_right_and_not_given_away(level: int, name: str) -> None:
    task = hard.task(name, level)
    answer = by_hand(task)
    assert task["verification"][0]["pattern"] == rf"\A{answer}\s*\Z"
    number = answer.split()[-1]
    assert int(number) > 0
    shown = task["objective"] + " ".join(task["requirements"])
    assert number not in shown


def test_a_level_runs_and_only_the_right_answer_passes(tmp_path: Path) -> None:
    hard.write_level(tmp_path / "4", 4)
    assert load_suite(tmp_path / "4" / "suite.yaml").runs == hard.RUNS
    agent = load_genome(hard.AGENTS / "hasty.yaml")
    with Harness(state_dir=tmp_path / "s", policy=HarnessPolicy()) as harness:
        for name in NAMES:
            task = load_task(tmp_path / "4" / f"{name}.yaml")
            answer = by_hand(hard.task(name, 4))
            for text, status in ((answer + "\n", "succeeded"), (answer + "0\n", "failed")):
                write = {"name": "write_file", "arguments": {"path": "report.txt", "content": text}}
                script = ScriptedAdapter([{"text": "", "tool_calls": [write]}, {"text": "Done."}])
                assert harness.run(task, agent, adapter=script).status == status


@pytest.mark.parametrize(
    ("passes", "chosen", "tried"),
    [
        ({3: 3}, 3, [3]),
        ({3: 6, 4: 2}, 4, [3, 4]),
        ({3: 0, 2: 5}, None, [3, 2]),  # 2 is too easy and 3 too hard: no level fits
        ({3: 6, 4: 5, 5: 6}, None, [3, 4, 5]),
        ({3: 1, 2: 0, 1: 4}, 1, [3, 2, 1]),
    ],
)
def test_the_pilot_moves_to_the_level_that_fits(
    passes: dict[int, int], chosen: int | None, tried: list[int]
) -> None:
    level, seen = hard.choose(passes.__getitem__)
    assert level == chosen and list(seen) == tried
