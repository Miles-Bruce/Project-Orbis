"""The real-model test of M11 (evaluations/questions), tried with scripted agents: a question can solve what
is missing, silence can't, and the runner measures and goes on after an interruption."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from .conftest import REPO_ROOT

EVAL = REPO_ROOT / "evaluations" / "questions"
LIMITS = {"max_tokens": 200_000, "max_cost_usd": 0.1, "timeout_seconds": 60}


def _module(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"questions_eval_{name}", EVAL / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner() -> ModuleType:
    before = sys.modules.pop("tasks", None)  # another evaluation has a file of this name too
    try:
        return _module("run")
    finally:
        sys.modules.pop("tasks", None)
        if before is not None:
            sys.modules["tasks"] = before


def lines_of(task: Any) -> list[str]:
    return list(task.verification[0].texts)


def writes(path: str, text: str) -> dict[str, Any]:
    return {"tool_calls": [{"name": "write_file", "arguments": {"path": path, "content": text}}]}


def agents(lines: list[str], ask: bool) -> list[dict[str, Any]]:
    if not ask:
        lines = [re.sub(r"\d+ years", "unknown years", line) for line in lines]
    question = {
        "tool_calls": [{"name": "ask_teammate", "arguments": {"piece": "read", "question": "Years?"}}]
    }
    turns = [*([question] if ask else []), writes("list.txt", "\n".join(lines)), {"text": "Done."}]
    return [
        {"agent": "new:reader", "piece": "read", "turns": [writes("facts.txt", "facts"), {"text": "Done."}]},
        {"agent": "new:list-writer", "piece": "list", "turns": turns},
        *([{"agent": "new:reader", "piece": "list?1", "turns": [{"text": "They are ..."}]}] if ask else []),
    ]


def test_the_right_answers_are_in_the_text_and_missing_only_where_they_should(runner: ModuleType) -> None:
    for n in range(20):
        for kind in runner.KINDS:
            task, team, right = runner.make(kind, f"test-{n}", LIMITS)
            text = task.inputs[0].content
            assert len(right) == 4
            for line in lines_of(task):
                name, price, weeks, years = re.fullmatch(  # type: ignore[union-attr]
                    r"(\w+): (\d+) euros, (\d+) weeks, (\d+) years", line
                ).groups()
                part = text.split(f"## {name}\n")[1].split("\n")[0]
                assert f"costs {price} euros" in part and f"takes {weeks} weeks" in part
                assert f"warranty is {years} years" in part and right[name] == int(years)
            assert ("warranty" in team["pieces"][0]["objective"]) == (kind == "complete")


def test_the_runner_measures_and_goes_on_after_an_interruption(runner: ModuleType, tmp_path: Path) -> None:
    n = {"runs": 0}

    def children(kind: str, side: str) -> list[dict[str, Any]]:
        n["runs"] += 1
        if n["runs"] <= 3:  # practice: only the last one is right
            lines = lines_of(runner.make(kind, "practice-3", LIMITS)[0])
            return [*agents(lines, False)[:1], {**agents(lines, True)[1], "turns": practice(lines)}]
        repeat = (n["runs"] - 4) // 4 + 1
        return agents(lines_of(runner.make(kind, f"test-{repeat}", LIMITS)[0]), side == "may ask")

    def practice(lines: list[str]) -> list[dict[str, Any]]:
        return [writes("../list.txt", "x"), writes("list.txt", "\n".join(lines)), {"text": "Done."}]

    file = tmp_path / "results.json"
    records = tmp_path / "records"
    options: dict[str, Any] = {
        "limits": LIMITS,
        "children": children,
        "say": lambda _text: None,
        "keep": records,
    }
    out = runner.test(file, "scripted/scripted", repeats=2, budget=5.0, **options)
    assert n["runs"] == 11 and len(out["runs"]) == 8
    assert [r["status"] for r in out["practice"]] == ["failed", "failed", "succeeded"]
    problem = out["practice"][0]["problems"][0]
    assert (problem["agent"], problem["tool"]) == ("list", "write_file") and "list.txt" in problem["why"]
    assert len(list(records.glob("*/runs/*/recording.jsonl"))) >= 11
    for run in out["runs"]:
        asks = run["side"] == "may ask"
        assert (run["status"] == "succeeded") == asks, run["reason"]
        assert (run["right"], run["open"], run["wrong"], run["asked"]) == (
            (4, 0, 0, 1) if asks else (0, 4, 0, 0)
        )
    assert "| missing | may ask | 2 of 2 | 8 | 0 | 0 | 2 |" in runner.table(out["runs"])
    assert runner.test(file, "scripted/scripted", repeats=2, budget=5.0, **options) == out and n["runs"] == 11
    with pytest.raises(SystemExit):
        runner.test(file, "scripted/scripted", repeats=3, budget=5.0, **options)


def test_it_stops_if_no_practice_run_passes(runner: ModuleType, tmp_path: Path) -> None:
    said: list[str] = []
    wrong = agents(["Nobody: 1 euros, 1 weeks, 1 years"], False)
    out = runner.test(
        tmp_path / "r.json",
        "scripted/scripted",
        repeats=2,
        budget=5.0,
        limits=LIMITS,
        children=lambda _kind, _side: wrong,
        say=said.append,
    )
    assert len(out["practice"]) == 3 and not out["runs"] and "no practice run passed" in said[-1]


def test_what_a_list_says(runner: ModuleType) -> None:
    text = "Alder: 5 euros, 2 weeks, 3 years\nBirch: 5 euros, 2 weeks, unknown years\nElm: 5 euros, 1 years\n"
    assert [runner.years_in(text, n) for n in ("Alder", "Birch", "Cedar", "Elm")] == [
        "3",
        "unknown",
        "nothing",
        "1",
    ]


def test_real_agents_get_the_chosen_model_and_nothing_starts_without_a_yes(
    runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for questions in runner.SIDES.values():
        genesis = runner.load("ollama/some-model", 2000, questions).genesis
        assert genesis.template.model.model == "some-model" and genesis.max_questions == questions
    team = runner.make("missing", "x", LIMITS)[1]
    assert runner.Planner(team, None).for_child("new:reader", "read") is None
    assert runner.main([str(tmp_path / "r.json"), "--model", "ollama/some-model"]) == 2
    assert "43 runs" in capsys.readouterr().out and not (tmp_path / "r.json").exists()
