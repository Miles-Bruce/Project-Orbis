"""An agent hears when few of its turns or tool calls are left. In a real test, small models kept trying their
programs until the last turn, never said that they were done, and so their work was not even checked."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from orbis.checkpoint import message_from_json, message_to_json
from orbis.context import nearly_out
from orbis.contracts import Endpoint
from orbis.harness import Harness, RunResult
from orbis.models import ModelRequest, ToolResult, ToolResultsMessage, UserMessage
from orbis.models.anthropic_adapter import AnthropicAdapter
from orbis.models.openai_compat import OpenAICompatAdapter
from orbis.models.recording import ReplayAdapter, normalize_request, request_hash
from orbis.models.scripted import ScriptedAdapter
from orbis.trace import summarize

from .conftest import make_genome, make_task

READ = {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]}
WRITE = {"tool_calls": [{"name": "write_file", "arguments": {"path": "hello.txt", "content": "x"}}]}
DONE = {"text": "Done."}


def task(**changes: Any) -> Any:
    limits = {"max_steps": 6, "max_tool_calls": 50, "max_attempts": 1, **changes.pop("limits", {})}
    inputs = [{"path": "a.txt", "content": "a"}]
    checks = [{"type": "file_exists", "path": "hello.txt"}]
    return make_task(**{"inputs": inputs, "verification": checks, "limits": limits, **changes})


def go(tmp_path: Path, turns: list[Any], **changes: Any) -> tuple[RunResult, ScriptedAdapter]:
    adapter = ScriptedAdapter(turns)
    with Harness(state_dir=tmp_path / "state") as h:
        result = h.run(task(**changes), make_genome(), adapter=adapter, record=True)
        result.events()
        return result, adapter


def notes(adapter: ScriptedAdapter) -> list[str]:
    return [m.note for m in adapter.requests[-1].messages if isinstance(m, ToolResultsMessage)]


def test_the_agent_hears_it_in_its_last_turns(tmp_path: Path) -> None:
    result, adapter = go(tmp_path, [READ, READ, READ, READ, WRITE, DONE])
    assert result.succeeded
    said = notes(adapter)
    assert said[:2] == ["", ""]
    assert "only 3 turns left" in said[2] and "only 2 turns left" in said[3] and "can't use tools" in said[4]


def test_tool_calls_count_too(tmp_path: Path) -> None:
    result, adapter = go(
        tmp_path, [READ, READ, READ, WRITE, DONE], limits={"max_steps": 30, "max_tool_calls": 4}
    )
    said = notes(adapter)
    assert result.succeeded and [s.split(".")[0] for s in said[:3]] == [
        "Note from ORBIS: only 3 tool calls left",
        "Note from ORBIS: only 2 tool calls left",
        "Note from ORBIS: only 1 tool call left",
    ]
    assert "can't use tools" in said[3]
    assert nearly_out(2, 1).startswith("Note from ORBIS: only 2 turns and 1 tool call left.")


def test_it_is_in_the_trace_and_after_a_failed_check(tmp_path: Path) -> None:
    turns = [READ, READ, DONE, WRITE, DONE]
    adapter = ScriptedAdapter(turns)
    with Harness(state_dir=tmp_path / "state") as h:
        result = h.run(task(limits={"max_attempts": 2}), make_genome(), adapter=adapter)
        told = [e for e in result.events() if e.type == "budget.nearly_out"]
    assert result.succeeded and [e.payload["turns_left"] for e in told] == [3, 2]
    assert "3 turns" in summarize(told[0])
    feedback = [m.text for m in adapter.requests[-1].messages if isinstance(m, UserMessage)][-1]
    assert "verification failed" in feedback and feedback.endswith("without tool calls.")


def test_a_replay_says_the_same_and_an_old_recording_stays_as_it_was(tmp_path: Path) -> None:
    turns = [READ, READ, READ, READ, WRITE, DONE]
    result, _ = go(tmp_path, turns)
    assert result.recording is not None
    with Harness(state_dir=tmp_path / "again") as h:
        assert h.run(task(), make_genome(), adapter=ReplayAdapter.from_file(result.recording)).succeeded

    # As a version before 0.7.0 recorded it: no notes, and nothing about them in the first line.
    lines = [json.loads(ln) for ln in result.recording.read_text(encoding="utf-8").splitlines()]
    assert lines[0].pop("tells_limits") is True
    for entry in lines[1:]:
        for message in entry["request"]["messages"]:
            message.pop("note", None)
        entry["request_hash"] = request_hash(entry["request"])
    with Harness(state_dir=tmp_path / "old") as h:
        old = h.run(task(), make_genome(), adapter=ReplayAdapter.from_records(lines))
        assert old.succeeded and not [e for e in old.events() if e.type == "budget.nearly_out"]


def test_a_checkpoint_keeps_the_note() -> None:
    message = ToolResultsMessage((ToolResult("1", "text"),), "Note from ORBIS: ...")
    assert message_from_json(json.loads(json.dumps(message_to_json(message)))) == message
    plain = ToolResultsMessage((ToolResult("1", "text"),))
    assert "note" not in message_to_json(plain) and message_from_json(message_to_json(plain)) == plain


def test_both_kinds_of_models_get_it_apart_from_the_results() -> None:
    message = ToolResultsMessage((ToolResult("1", "one"), ToolResult("2", "two")), "Note from ORBIS: ...")
    request = ModelRequest("system", (message,), (), 100)
    blocks = AnthropicAdapter._message(message)["content"]
    assert [b["type"] for b in blocks] == ["tool_result", "tool_result", "text"]
    assert blocks[-1]["text"] == message.note
    endpoint = Endpoint(kind="openai_compatible", base_url="http://localhost:1/v1")
    adapter = OpenAICompatAdapter("local", "some-model", endpoint)
    sent = adapter.build_body(request)["messages"]
    assert [m["role"] for m in sent] == ["system", "tool", "tool", "user"] and sent[-1][
        "content"
    ] == message.note
    assert normalize_request(request)["messages"][0]["note"] == message.note
