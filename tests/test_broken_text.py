"""Text that is legal in JSON but awkward everywhere else must not stop a run or break a recording."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from orbis import Harness
from orbis.bundle import _read_events
from orbis.context import wrap_tool_output
from orbis.contracts import TaskContract
from orbis.models import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter
from orbis.trace import to_jsonl

from .conftest import make_genome, make_task

HALF = "a\ud800b"  # half of a surrogate pair: a JSON string can hold it, UTF-8 can't
BREAKS = "one\u2028two\u2029three\x85four\x0bfive\x0csix\x1cseven"  # line ends for str.splitlines(), not JSON


def _turns(text: str) -> list[dict[str, Any]]:
    def write(content: str) -> dict[str, Any]:
        call = {"name": "write_file", "arguments": {"path": "out.txt", "content": content}}
        return {"text": text, "tool_calls": [call], "input_tokens": 1, "output_tokens": 1}

    return [write(text), write("hello"), {"text": text, "input_tokens": 1, "output_tokens": 1}]


@pytest.mark.parametrize("text", [HALF, BREAKS])
def test_a_run_with_awkward_text_ends_well_and_replays(tmp_path: Path, text: str) -> None:
    with Harness(state_dir=tmp_path) as harness:
        first = harness.run(make_task(), make_genome(), adapter=ScriptedAdapter(_turns(text)), record=True)
        assert first.succeeded, first.reason
        assert harness.store.verify_chain(first.run_id).ok
        assert first.recording is not None
        again = harness.run(make_task(), make_genome(), adapter=ReplayAdapter.from_file(first.recording))
        assert again.succeeded, again.reason
        exported = tmp_path / "events.jsonl"
        exported.write_text(to_jsonl(first.events()), encoding="utf-8", newline="\n")
        assert [e.hash for e in _read_events(exported)] == [e.hash for e in first.events()]


def test_a_tools_output_is_made_valid() -> None:
    wrap_tool_output("read_file", HALF).encode("utf-8")


def test_a_path_must_be_valid_unicode() -> None:
    data = make_task().model_dump(mode="json", exclude_none=True)
    with pytest.raises(ValueError, match="not valid Unicode"):
        TaskContract.model_validate({**data, "deliverables": [f"{HALF}.txt"]})
