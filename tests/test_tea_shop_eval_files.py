"""The files of the tea shop test, with prepared turns in place of a real model."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

from orbis.harness import Harness
from orbis.models.recording import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter

from .test_delegation import DONE, turn, write

HERE = Path(__file__).resolve().parent.parent / "evaluations" / "tea-shop"
_spec = importlib.util.spec_from_file_location("tea_shop_run", HERE / "run.py")
assert _spec is not None and _spec.loader is not None
run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run)

DAY = "Blue Kettle, Saturday 8 May 2027, 10:00 to 18:00, 12 Park Street"
TEXTS = {
    "poster": DAY,
    "menu": "Masala chai: 40\nGreen tea: 35\nLemon ginger: 45\nDarjeeling: 60\n",
    "invitation": f"Dear neighbours, {DAY}. Masala chai costs 40 rupees.",
}


def one(name: str, *needs: str) -> dict[str, Any]:
    maker = {"name": f"{name}-writer", "purpose": f"Writes a {name}.", "instructions": "Use only the facts."}
    return {
        "id": name,
        "new_agent": maker,
        "objective": f"Write the {name}.",
        "reason": "Its own kind of text.",
        "files": ["facts.md"],
        "needs": list(needs),
        "deliverables": [f"{name}.md"],
    }


def scripted(texts: dict[str, str]) -> ScriptedAdapter:
    pieces = [one("poster"), one("menu"), one("invitation", "poster", "menu")]
    plan = {"name": "create_team", "arguments": {"reason": "Three kinds of text.", "pieces": pieces}}
    children = [
        {"agent": f"new:{n}-writer", "piece": n, "turns": [turn(write(f"{n}.md", t)), DONE]}
        for n, t in texts.items()
    ]
    return ScriptedAdapter([{"tool_calls": [plan]}, DONE, DONE], children=children)


def test_a_try_is_counted_kept_and_can_be_replayed(tmp_path: Path) -> None:
    wrong = {**TEXTS, "menu": "Coffee: 90\n"}
    said: list[str] = []
    found = run.test(
        tmp_path,
        "ollama/some-model",
        tries=2,
        adapter=lambda n: scripted(TEXTS if n == 1 else wrong),
        say=said.append,
    )
    assert [run.good(f) for f in found] == [True, False] and said[-1].startswith("1 of 2 tries")
    assert found[0]["agents_created"] == ["new:poster-writer", "new:menu-writer", "new:invitation-writer"]
    assert (tmp_path / "try-1" / "menu.md").read_text(encoding="utf-8") == TEXTS["menu"]
    assert run.test(tmp_path, "ollama/some-model", tries=2, say=said.append) == found  # nothing is run twice
    assert len(json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))) == 2

    task, genome, policy = run.load("ollama/some-model")
    with Harness(state_dir=tmp_path / "again", policy=policy) as h:
        again = h.run(task, genome, adapter=ReplayAdapter.from_file(tmp_path / "try-1.jsonl"))
    assert again.succeeded and len(again.children) == 3
