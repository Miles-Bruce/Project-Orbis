"""The flow on the page (docs/milestone-10.md): each beat repeats one event of the trace, and nothing else."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from orbis import flow
from orbis.live import LiveView
from orbis.page import show_task
from orbis.store import Event, Store

from .test_live import event
from .test_page import run_genesis


@pytest.fixture
def story(tmp_path: Path) -> dict[str, Any]:
    result = run_genesis(tmp_path)
    with Store(tmp_path, read_only=True) as store:
        return show_task(store, result.run_id)


def replayed(view: dict[str, Any]) -> dict[str, tuple[str, str]]:
    faces: dict[str, tuple[str, str]] = {}
    for beat in view["beats"]:
        for key, state, tone in beat["set"]:
            faces[key] = state, tone
    return faces


def test_playing_all_beats_ends_where_the_task_ended(story: dict[str, Any]) -> None:
    agents = {a["id"]: a for a in story["agents"]}
    assert replayed(story) == {key: (a["state"], a["tone"]) for key, a in agents.items()}
    assert {b["id"] for b in story["beats"]} == set(agents)  # planned pieces go by the run that did them
    assert all(b["to"] in agents for b in story["beats"] if "to" in b)
    times = [b["at"] for b in story["beats"]]
    assert times == sorted(times)


def test_the_beats_of_a_team(story: dict[str, Any]) -> None:
    beats, names = story["beats"], {a["id"]: a["piece"] or a["name"] for a in story["agents"]}
    kinds = [b["kind"] for b in beats if names[b["id"]] == "planner"]
    assert kinds[0] == "start" and kinds[-3:] == ["check", "checked", "end"]
    assert kinds.count("plan") == 2 and kinds.count("hand") == kinds.count("back") == 8
    asked = next(b for b in beats if b["kind"] == "question")
    assert (names[asked["id"]], names[asked["to"]]) == ("totals", "read-cedar")
    assert {a["round"] for a in story["agents"]} == {0, 1, 2}
    # Nobody who still waits for others is shown as if it had been left out.
    assert not [b for b in beats for change in b["set"] if change[1] == "Not started"]
    assert (story["asked"], story["approved"]) == (2, 2)


def test_a_very_long_task_keeps_its_newest_beats(
    story: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(flow, "MAX_BEATS", 20)
    with Store(tmp_path, read_only=True) as store:
        short = show_task(store, story["id"])
    assert len(short["beats"]) == 20 and short["skipped"] == len(story["beats"]) - 20
    assert replayed(short) == replayed(story)


def beats(*events: Event) -> list[dict[str, Any]]:
    view, told = LiveView("t"), flow.Flow(lambda row: (row.state, "work"))
    for e in events:
        view.update(e)
        told.add(e, view.rows)
    return told.story([])["beats"]


def test_text_from_a_model_stays_short_and_on_one_line() -> None:
    long = "a\nb\x1b[31m\u202e" * 500
    told = beats(
        event("run.started", inputs={long: 1}),
        event("model.response", text=long),
        event("tool.requested", name="read_file", arguments={"path": long}),
        event("tool.requested", name=long, arguments=["odd"]),
        event("tool.completed", name="write_file", data={"path": long}, summary=long),
        event("tool.denied", name="x", reason=long),
        event("question.asked", piece=long, question=long),
        event("question.answered", piece=long, text=long),
        event("delegation.started", kind="delegate", agent=long, child_run="r2", files=[long]),
        event("verification.result", checks=["odd", {"passed": "yes"}, {"passed": True}]),
        event("run.finished", status="failed", changes=None),
    )
    assert len(told) == 11
    assert told[-2]["passed"] == [False, True]  # only a plain "true" counts
    assert told[-1]["good"] is False
    words = json.dumps([{**b, "set": []} for b in told], ensure_ascii=False)
    assert "\x1b" not in words and "\u202e" not in words and "\\u001b" not in words
    assert max(len(b["text"]) for b in told) <= 260


def test_bookkeeping_is_not_shown() -> None:
    assert (
        beats(event("checkpoint.saved"), event("budget.nearly_out"), event("model.response", text="")) == []
    )
