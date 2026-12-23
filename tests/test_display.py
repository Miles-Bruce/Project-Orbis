"""What a person reads before saying yes, and in a run's trace, must be what is really there."""

from __future__ import annotations

import io
import json
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

import pytest

from orbis.approvals import ApprovalRequest, TerminalApprover
from orbis.cli import main
from orbis.project import _safe
from orbis.store import Event
from orbis.trace import safe, summarize

REVERSED = "notes/\u202egnp.exe"  # a terminal may show: notes/exe.png


def _hidden(text: str) -> list[str]:
    """Characters that a terminal obeys or hides instead of showing. A line break is fine."""
    return [c for c in text if c != "\n" and unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")]


def _event(type_: str, payload: Any) -> Event:
    return Event("r", 1, 0.0, type_, "harness", payload, "", "")


def test_an_approval_shows_characters_that_reorder_text() -> None:
    out = io.StringIO()
    request = ApprovalRequest("r", "c", "send\u200b", "sensitive", "x", json.dumps(REVERSED), 60, "a\u2066")
    # Arguments reach an approver as JSON that keeps other alphabets readable, so nothing is escaped yet.
    request = ApprovalRequest(**{**request.__dict__, "arguments": f'{{"path": "{REVERSED}"}}'})
    TerminalApprover(lambda _t: None, out)(request)
    assert "notes/<U+202E>gnp.exe" in out.getvalue()
    assert not _hidden(out.getvalue())


def test_a_diff_shows_characters_that_reorder_code() -> None:
    assert _safe("if a: # \u202e\u2066x\n\tb\r\n") == "if a: # <U+202E><U+2066>x\n\tb\r\n"


def test_other_alphabets_are_left_alone() -> None:
    assert safe("नमस्ते 日本語 é 🎉") == "नमस्ते 日本語 é 🎉"


@pytest.mark.parametrize("bad", ["\x1b[2J", "\u202e", "\n"])
def test_nothing_in_an_event_reaches_the_terminal_uncleaned(bad: str) -> None:
    for payload in (
        {"name": "t", "arguments": {f"k{bad}": "v"}},
        {"served_by": f"m{bad}", "limit": f"l{bad}", "status": f"s{bad}", "step": f"1{bad}"},
    ):
        for type_ in ("tool.requested", "model.response", "limit.exceeded", "run.finished", "model.request"):
            shown = summarize(_event(type_, payload))
            assert not _hidden(shown)
            assert "\n" not in shown


TYPES = [
    "run.created",
    "run.started",
    "mcp.connected",
    "approval.requested",
    "run.resumed",
    "model.response",
    "tool.requested",
    "delegation.started",
    "delegation.finished",
    "verification.result",
    "mcp.result_returned",
    "run.applied",
    "run.finished",
]
FIELDS = [
    "limits",
    "cost_usd",
    "tool_calls",
    "used",
    "result",
    "files",
    "checks",
    "changes",
    "project",
    "origin",
    "parent",
    "server_info",
    "lost_model_call",
]


@pytest.mark.parametrize("value", [None, "x", 3, [1], {"a": None}, [{"name": []}]])
def test_a_damaged_event_does_not_stop_the_trace(value: Any) -> None:
    for type_ in TYPES:
        for payload in (value, {f: value for f in FIELDS}, {"kind": "review", "used": {"cost_usd": value}}):
            assert isinstance(summarize(_event(type_, payload)), str)


@pytest.mark.parametrize("payload", ["[1]", "null", '{"data":[1]}', '{"data":{"op":"search","results":3}}'])
def test_forgetting_works_with_a_damaged_run_history(
    tmp_path: Path, payload: str, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "policy.yaml").write_text("orbis_policy: '1'\nmemory: {}\n", encoding="utf-8")
    note = tmp_path / "note.txt"
    note.write_text("hello", encoding="utf-8")
    state = ["--state-dir", str(tmp_path)]
    assert main([*state, "memory", "add", "project:docs", "note", str(note)]) == 0
    with sqlite3.connect(tmp_path / "orbis.db") as db:
        db.execute("CREATE TABLE IF NOT EXISTS events (run_id, seq, type, payload)")
        db.execute("INSERT INTO events VALUES ('r', 1, 'memory.opened', ?)", (payload,))
        db.execute(
            "INSERT INTO events VALUES ('r', 2, 'tool.completed', ?)",
            (payload.replace("{", '{"name":"memory_read",', 1),),
        )
    db.close()
    capsys.readouterr()
    assert main([*state, "memory", "forget", "project:docs", "note", "--yes"]) == 0
    assert "forgot project:docs note" in capsys.readouterr().out
