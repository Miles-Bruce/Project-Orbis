"""The tasks for the real-model test of the sandbox (evaluations/programs): each can be solved from its rules
alone, a careless program fails, and the pilot's rule does what the README says."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from orbis import Harness, ScriptedAdapter
from orbis.contracts import TaskContract, load_genome, load_policy, parse_document
from orbis.sandbox import Box

from .conftest import REPO_ROOT
from .test_sandbox import box, write

__all__ = ["box"]  # the fixture
FOLDER = REPO_ROOT / "evaluations" / "programs"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("programs_run", FOLDER / "run.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


programs = _load()
SOLVED = {
    "duration": """
n = int(input())
parts = [(n // 3600, "hour"), (n // 60 % 60, "minute"), (n % 60, "second")]
words = [f"{k} {w}{'' if k == 1 else 's'}" for k, w in parts if k] or ["0 seconds"]
print(" and ".join([", ".join(words[:-1]), words[-1]] if words[1:] else words))
""",
    "ranges": """
runs = []
for n in sorted(set(map(int, input().split()))):
    if runs and runs[-1][-1] == n - 1: runs[-1].append(n)
    else: runs.append([n])
print(", ".join(f"{r[0]}-{r[-1]}" if len(r) > 2 else ", ".join(map(str, r)) for r in runs))
""",
    "ranking": """
import sys
rows = [line.rsplit(None, 1) for line in sys.stdin if line.strip()]
rows = sorted((-int(points), name) for name, points in rows)
for points, name in rows:
    print(f"{1 + sum(p < points for p, _ in rows)}. {name} {-points}")
""",
    "brackets": """
stack, quoted = [], False
for at, c in enumerate(input(), 1):
    if c == '"': quoted = not quoted
    elif not quoted and c in "([{": stack.append(")]}"["([{".index(c)])
    elif not quoted and c in ")]}" and (not stack or stack.pop() != c):
        print(at); break
else: print("open" if stack else "ok")
""",
    "roman": """
def roman(n):
    out = ""
    for v, s in zip((1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1),
                    "M CM D CD C XC L XL X IX V IV I".split()):
        out += s * (n // v); n %= v
    return out
x = input().strip().upper()
print(roman(int(x)) if x.isdigit() else {roman(n): n for n in range(1, 4000)}.get(x, "invalid"))
""",
    "sums": """
import csv, sys
from decimal import Decimal
totals = {}
for row in csv.DictReader(sys.stdin):
    totals[row["customer"]] = totals.get(row["customer"], 0) + Decimal(row["amount"] or 0)
for name in sorted(totals): print(f"{name}: {totals[name]:.2f}")
""",
}


def attempt(name: str, program: str, state: Path) -> Any:
    task = parse_document(programs.task(name))
    assert isinstance(task, TaskContract)
    policy = load_policy(FOLDER / "policy.yaml")
    policy = policy.model_copy(update={"allowed_providers": ["scripted"]})
    genome = load_genome(FOLDER / "agents" / "runner.yaml")
    model = genome.model.model_copy(update={"provider": "scripted", "model": "scripted"})
    adapter = ScriptedAdapter([write(f"{name}.py", program), {"text": "done"}])
    with Harness(state_dir=state, policy=policy) as h:
        return h.run(task, genome.model_copy(update={"model": model}), adapter=adapter)


@pytest.mark.parametrize("name", list(programs.TASKS))
def test_each_task_can_be_solved_and_not_by_printing_the_example(box: Box, tmp_path: Path, name: str) -> None:
    result = attempt(name, SOLVED[name], tmp_path / "right")
    assert result.status == "succeeded", result.reason
    given, printed = programs.TASKS[name]["example"]
    assert box.run("p.py", {"p.py": SOLVED[name].encode()}, stdin=given + "\n").stdout == printed + "\n"
    assert attempt(name, f"print({printed!r})", tmp_path / "wrong").status == "failed"


def test_the_two_agents_differ_only_in_running_programs() -> None:
    old, new = (load_genome(FOLDER / "agents" / f"{n}.yaml").model_dump() for n in ("writer", "runner"))
    assert {k for k in old if old[k] != new[k]} == {"version", "instructions", "tools"}
    assert set(new["tools"]) - set(old["tools"]) == {"run_python"}


def test_the_examples_are_not_among_the_cases() -> None:
    for about in programs.TASKS.values():
        assert about["example"][0] not in [given for given, _ in about["cases"]]
        assert len(about["cases"]) == 5


@pytest.mark.parametrize(
    ("passes", "chosen"),
    [
        ([4, 1, 2, 3, 2, 0], ["ranking", "roman", "ranges"]),
        ([4, 4, 4, 3, 1, 0], ["roman", "brackets"]),
        ([4, 4, 4, 2, 0, 0], []),
    ],
)
def test_the_pilot_takes_the_tasks_closest_to_half(passes: list[int], chosen: list[str]) -> None:
    assert programs.choose(dict(zip(programs.TASKS, passes, strict=True))) == chosen
