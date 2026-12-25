"""The real-model test of M8 (evaluations/genesis), tried with scripted models: the tasks can be solved, only
right answers pass, and the runner measures, stops at its budget and goes on after an interruption."""

from __future__ import annotations

import importlib.util
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from orbis.models.scripted import ScriptedAdapter

from .conftest import REPO_ROOT

EVAL = REPO_ROOT / "evaluations" / "genesis"
LIMITS = {"max_tokens": 400_000, "max_cost_usd": 0.3, "timeout_seconds": 60}


def _module(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"genesis_eval_{name}", EVAL / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


tasks, runner = _module("tasks"), _module("run")


@pytest.fixture
def plans() -> Iterator[ModuleType]:
    """plans.py imports its two neighbours by their short names, which other evaluations use too."""
    before = {name: sys.modules.get(name) for name in ("tasks", "run")}
    sys.modules |= {"tasks": tasks, "run": runner}
    try:
        yield _module("plans")
    finally:
        for name, module in before.items():
            del sys.modules[name]
            if module is not None:
                sys.modules[name] = module


def follow(text: str) -> tuple[int, str]:
    """A second, separate reader of a diary, so that a mistake in tasks.py can't hide."""
    history: list[tuple[int, str]] = []
    for line in text.splitlines()[1:]:
        units, due = history[-1] if history else (0, "")
        if m := re.search(r"New order: (\d+) units, due (\S+)\.$", line):
            history.append((int(m[1]), m[2]))
        elif m := re.search(r"changed the order to (\d+) units", line):
            history.append((int(m[1]), due))
        elif m := re.search(r"wants (\d+) units more than agreed", line):
            history.append((units + int(m[1]), due))
        elif m := re.search(r"due date is now (\S+)\.$", line):
            history.append((units, m[1]))
        elif "is withdrawn" in line:
            history.pop()
    return history[-1]


@pytest.mark.parametrize("entries", [8, 15, 30, 60])
def test_the_answers_are_right_and_the_diaries_need_care(entries: int) -> None:
    seen = set()
    for seed in ("practice", "test-1", "test-2", "test-3"):
        for name in tasks.NAMES:
            d = tasks.diary(name, entries, seed)
            assert follow(d.text) == (d.units, d.due)
            assert d == tasks.diary(name, entries, seed)
            seen.add(d.text)
    assert len(seen) == 40


def writes(files: dict[str, str]) -> ScriptedAdapter:
    calls = [{"name": "write_file", "arguments": {"path": p, "content": t}} for p, t in files.items()]
    return ScriptedAdapter([{"tool_calls": calls}, {"text": "Done."}])


def answers(kind: str, entries: int, seed: str) -> dict[str, str]:
    _, right = tasks.make(kind, entries, seed, LIMITS)
    return {path: "\n".join(lines) + "\n" for path, lines in right.items()}


class Perfect:
    """Knows every answer, except in the practice runs with long diaries."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    def __call__(self, agent: str, kind: str, entries: int) -> ScriptedAdapter:
        self.calls.append((agent, kind, entries))
        n = len(self.calls)
        if n <= 9:  # the pilot: right for 15 entries, once of three for 30, never for 60
            right = entries == 15 or (entries == 30 and n % 3 == 0)
            return writes(answers(kind, entries, "practice") if right else {"answers.txt": "I don't know.\n"})
        return writes(answers(kind, entries, f"test-{(n - 10) // 9 + 1}"))


def test_the_runner_from_the_pilot_to_the_table(tmp_path: Path) -> None:
    said: list[str] = []
    model, out = Perfect(), tmp_path / "out.json"
    options: dict[str, Any] = {"repeats": 2, "limits": LIMITS, "budget": 100.0, "say": said.append}
    found = runner.test(out, "scripted/scripted", adapters=model, **options)
    assert "size for the test: 30 entries" in said
    assert len(found["pilot"]) == 9 and len(found["runs"]) == 18
    assert all(r["status"] == "succeeded" and r["right"] == r["of"] for r in found["runs"]), said
    assert {r["side"] for r in found["runs"]} == set(runner.SIDES)
    assert found["pilot"][-1]["status"] == "failed" and found["pilot"][-1]["right"] == 0
    text = runner.table(found["runs"])
    assert "| many | created team | 2 of 2 | 20 of 20 |" in text and text.count("\n") == 10
    # Started again, it has nothing left to do; with other settings it doesn't mix the results.
    assert runner.test(out, "scripted/scripted", adapters=model, **options) == found
    assert len(model.calls) == 27
    with pytest.raises(SystemExit):
        runner.test(out, "scripted/scripted", adapters=model, **{**options, "repeats": 3})


def test_it_stops_if_no_practice_run_passed(tmp_path: Path) -> None:
    said: list[str] = []
    found = runner.test(
        tmp_path / "out.json",
        "scripted/scripted",
        adapters=lambda *_: writes({"answers.txt": "I don't know.\n"}),
        repeats=1,
        limits=LIMITS,
        budget=100.0,
        say=said.append,
    )
    assert len(found["pilot"]) == 9 and not found["runs"] and "too hard" in said[-1]


def test_it_never_starts_a_run_that_could_go_over_the_budget(tmp_path: Path) -> None:
    said: list[str] = []
    model = Perfect()
    found = runner.test(
        tmp_path / "out.json",
        "scripted/scripted",
        adapters=model,
        repeats=1,
        limits=LIMITS,
        budget=0.2,
        say=said.append,
    )
    assert not model.calls and not found["pilot"] and "stopped" in said[0]


def test_nothing_starts_without_yes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert runner.main([str(tmp_path / "out.json"), "--model", "ollama/some-model"]) == 2
    out = capsys.readouterr().out
    assert "54 runs" in out and "at most $5.00" in out and "Nothing was run" in out
    assert not list(tmp_path.iterdir())


def test_what_was_refused_is_saved_and_records_can_be_kept(tmp_path: Path) -> None:
    def model(agent: str, kind: str, entries: int) -> ScriptedAdapter:
        wrong = {"tool_calls": [{"name": "write_file", "arguments": {"path": "../out.txt", "content": "x"}}]}
        return ScriptedAdapter([wrong, {"text": "Done."}])

    found = runner.test(
        tmp_path / "out.json",
        "scripted/scripted",
        adapters=model,
        repeats=1,
        limits=LIMITS,
        budget=100.0,
        say=lambda _text: None,
        keep=tmp_path / "records",
    )
    for r in [*found["pilot"], *found["runs"]]:
        assert [(p["tool"], p["how"]) for p in r["problems"]] == [("write_file", "failed")]
        assert "out.txt" in r["problems"][0]["why"] and r["plans_refused"] == 0
        assert len(list((tmp_path / "records").glob(f"*/runs/{r['run']}/recording.jsonl"))) == 1


def test_the_look_at_refused_plans(plans: ModuleType, tmp_path: Path, capsys: Any) -> None:
    def plan(name: str, **more: Any) -> dict[str, Any]:
        piece = {
            "id": "one",
            "new_agent": {"name": name, "purpose": "Reads.", "instructions": "Read."},
            "objective": "Read a diary.",
            "reason": "It is long.",
            "deliverables": ["one.txt"],
            **more,
        }
        return {"tool_calls": [{"name": "create_team", "arguments": {"reason": "Many.", "pieces": [piece]}}]}

    write = {"tool_calls": [{"name": "write_file", "arguments": {"path": "one.txt", "content": "x"}}]}
    children = [{"agent": "new:reader", "piece": "one", "turns": [write, {"text": "Done."}]}]
    script = [plan("A Reader"), plan("reader", files=["no.txt"]), plan("reader"), {"text": "Done."}]
    file = plans.look(
        tmp_path / "look",
        "scripted/scripted",
        runs=1,
        minutes=1,
        adapter=lambda _n: ScriptedAdapter(script, children=children),
        say=lambda _text: None,
    )
    text = file.read_text(encoding="utf-8")
    assert "**Failed: create_team: invalid arguments: pieces.0.new_agent.name" in text
    assert "**Refused: piece 'one'" in text and text.count("**Accepted.**") == 1
    assert '"name": "A Reader"' in text and text.count("- Turn ") == 4
    assert plans.main([str(tmp_path / "x"), "--model", "ollama/some-model"]) == 2
    assert "4 runs" in capsys.readouterr().out and not (tmp_path / "x").exists()
