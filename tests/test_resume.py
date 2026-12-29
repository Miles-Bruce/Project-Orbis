"""Resume (M2 step 4, T30): an interrupted run continues from its latest checkpoint. Budgets are never
reset, a changed workspace blocks the resume, and a tool call the crash interrupted is never silently run
again. Every crash here is real: the run's process is killed (os._exit) at an exact trace event."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from orbis import ApprovalRequest, Harness, HarnessPolicy, ScriptedAdapter, __version__
from orbis.cli import main
from orbis.errors import ResumeRefused
from orbis.mcp import tool_pin

from . import fake_mcp_server
from .conftest import REPO_ROOT, make_genome, make_task

RUN_ID = "crashy"
FAKE = Path(fake_mcp_server.__file__)
ECHO = "mcp__fake__echo"
WRITE = {"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}
OPUS = {"provider": "anthropic", "model": "claude-opus-5-5"}


class PricedScript(ScriptedAdapter):
    """Scripted turns that are priced as Claude Opus 5.5: real budget arithmetic, nothing called or paid."""

    provider = "anthropic"
    model = "claude-opus-5-5"


def make_adapter(turns: list[dict[str, Any]], priced: bool) -> ScriptedAdapter:
    return PricedScript(turns) if priced else ScriptedAdapter(turns)


def _policy_data(echo_risk: str | None = None) -> dict[str, Any]:
    echo: dict[str, Any] = {"pin": tool_pin(fake_mcp_server.tool_definitions()["echo"])}
    if echo_risk:
        echo["risk"] = echo_risk
    return {"mcp_servers": {"fake": {"command": ["{python}", str(FAKE)], "tools": {"echo": echo}}}}


_CRASH = """
import json, os, sys
sys.path.insert(0, sys.argv[2])
from orbis import Harness, HarnessPolicy
from tests.conftest import make_genome, make_task
from tests.test_resume import make_adapter
cfg = json.loads(sys.argv[1])
want = cfg["crash_on"]

def crash(event):
    if event.type == want["type"] and all(event.payload.get(k) == v for k, v in want["payload"].items()):
        os._exit(9)  # like a power cut: no cleanup, no final events

h = Harness(state_dir=cfg["state"], policy=HarnessPolicy.model_validate(cfg["policy"]))
adapter = make_adapter(cfg["turns"], cfg["priced"])
h.run(make_task(**cfg["task"]), make_genome(**cfg["genome"]), adapter=adapter,
      run_id="crashy", on_event=crash, approver=lambda request: True)
raise SystemExit("the run finished without reaching the crash point")
"""


class Setup:
    def __init__(
        self,
        tmp_path: Path,
        *,
        task: dict[str, Any] | None = None,
        genome: dict[str, Any] | None = None,
        policy: dict[str, Any] | None = None,
        priced: bool = False,
    ) -> None:
        self.state = tmp_path / "state"
        self.task = task or {}
        self.genome = genome or {}
        if priced:
            self.genome = {"model": OPUS, **self.genome}
        self.policy = policy or {}
        self.priced = priced

    def crash(self, turns: list[dict[str, Any]], event: str, **payload: Any) -> None:
        cfg = {
            "state": str(self.state),
            "policy": self.policy,
            "task": self.task,
            "genome": self.genome,
            "turns": turns,
            "priced": self.priced,
            "crash_on": {"type": event, "payload": payload},
        }
        proc = subprocess.run(
            [sys.executable, "-c", _CRASH, json.dumps(cfg), str(REPO_ROOT)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 9, proc.stderr

    def harness(self) -> Harness:
        return Harness(state_dir=self.state, policy=HarnessPolicy.model_validate(self.policy))

    def resume(
        self, turns: list[dict[str, Any]], approver: Any = None
    ) -> tuple[Any, ScriptedAdapter, Harness]:
        h = self.harness()
        adapter = make_adapter(turns, self.priced)
        return h.resume(RUN_ID, adapter=adapter, approver=approver), adapter, h


def _types(events: list[Any]) -> list[str]:
    return [e.type for e in events]


def _resumed(result: Any) -> dict[str, Any]:
    payload: dict[str, Any] = next(e for e in result.events() if e.type == "run.resumed").payload
    return payload


def _first_results(adapter: ScriptedAdapter) -> list[Any]:
    return list(getattr(adapter.requests[0].messages[-1], "results", ()))


# ----------------------------------------------------------------------------------- model calls


def test_a_model_call_lost_in_a_crash_is_charged_and_the_run_continues(tmp_path: Path) -> None:
    # Room in the budget: a lost call is charged the worst case its reply limit allowed, and that limit is
    # set so the worst case just fits what is left. With a tight budget the lost call uses up the rest.
    limits = {"max_steps": 5, "max_tool_calls": 5, "max_cost_usd": 1.00}
    s = Setup(
        tmp_path, task={"limits": limits}, genome={"model": {**OPUS, "max_output_tokens": 2000}}, priced=True
    )
    s.crash([{"tool_calls": [WRITE]}, {"text": "never answered"}], "model.request", step=2)
    with s.harness() as h:
        assert h.store.get_run(RUN_ID).status == "running"  # as the killed process left it
        assert h.recover() == [RUN_ID]  # found dead: interrupted
        before = {e.type: e for e in h.store.events(RUN_ID)}
    spent = before["model.response"].payload["cost_usd"]
    lost = before["model.request"].payload  # the last one: step 2
    assert lost["step"] == 2

    result, adapter, h = s.resume([{"text": "Done."}])
    assert result.status == "succeeded"
    # Budgets carry over: step 2 was lost but still counts, and is charged at the worst case.
    assert (result.steps, result.tool_calls) == (3, 1)
    worst = (lost["estimated_input_tokens"] * 4 + lost["max_output_tokens"] * 20) / 1_000_000
    charged = _resumed(result)["lost_model_call"]
    assert charged["basis"] == "worst_case" and charged["cost_usd"] == pytest.approx(worst, abs=1e-6)
    assert result.cost_usd > spent + worst and result.cost_conservative
    # The model sees the whole conversation so far, not a fresh start.
    first = adapter.requests[0]
    assert [type(m).__name__ for m in first.messages] == [
        "UserMessage",
        "AssistantMessage",
        "ToolResultsMessage",
    ]
    types = _types(result.events())
    assert types.index("run.interrupted") < types.index("run.resumed") < types.index("run.finished")
    assert h.store.verify_chain(RUN_ID).ok  # one unbroken hash chain across the crash and the resume
    h.close()


def test_used_budgets_are_never_reset(tmp_path: Path) -> None:
    s = Setup(tmp_path, task={"limits": {"max_steps": 2, "max_tool_calls": 5, "max_cost_usd": 0.10}})
    s.crash([{"tool_calls": [WRITE]}, {"text": "never answered"}], "model.request", step=2)
    result, adapter, h = s.resume([{"text": "Done."}])
    assert result.succeeded and "step limit of 2" in result.note  # the file from step 1 is right
    assert adapter.requests == []  # no model call: the lost step 2 used the last step
    h.close()


def test_time_already_used_still_counts(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "model.request", step=2)
    result, _, h = s.resume([{"text": "Done."}])
    assert result.status == "succeeded"
    saved = [e for e in result.events() if e.type == "checkpoint.saved"]
    elapsed = [e.payload["elapsed_seconds"] for e in saved]
    assert elapsed == sorted(elapsed)  # the clock continues; it does not restart at zero
    h.close()


# ---------------------------------------------------------------------------------- the workspace


@pytest.mark.parametrize("change", ["edit", "add", "delete"])
def test_a_changed_workspace_blocks_resume(tmp_path: Path, change: str) -> None:
    s = Setup(tmp_path)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "model.request", step=2)
    workspace = s.state / "runs" / RUN_ID / "workspace"
    if change == "edit":
        (workspace / "out.txt").write_text("HELLO", encoding="utf-8")
    elif change == "add":
        (workspace / "extra.txt").write_text("surprise", encoding="utf-8")
    else:
        (workspace / "out.txt").unlink()
    h = s.harness()
    with pytest.raises(ResumeRefused, match="changed after its last checkpoint"):
        h.resume(RUN_ID, adapter=ScriptedAdapter([{"text": "Done."}]))
    assert h.store.get_run(RUN_ID).status == "interrupted"  # refusing changed nothing
    assert "run.resumed" not in _types(h.store.events(RUN_ID))
    h.close()


# ----------------------------------------------------------------------------- interrupted calls


def test_an_interrupted_write_that_finished_is_not_repeated(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "tool.completed", name="write_file")
    result, adapter, h = s.resume([{"text": "Done."}])
    assert result.status == "succeeded" and result.tool_calls == 1
    assert _resumed(result)["in_flight"]["outcome"] == "completed"  # judged from the workspace hashes
    assert "Wrote 5 bytes to out.txt" in _first_results(adapter)[0].content
    after = _types(result.events())[_types(result.events()).index("run.resumed") :]
    assert "tool.requested" not in after
    h.close()


def test_an_interrupted_write_that_did_not_happen_runs_once(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "tool.requested", name="write_file")
    assert not (s.state / "runs" / RUN_ID / "workspace" / "out.txt").exists()
    result, _, h = s.resume([{"text": "Done."}])
    assert result.status == "succeeded"
    assert result.tool_calls == 1  # the same call: not counted twice
    assert _resumed(result)["in_flight"]["outcome"] == "not_run"
    after = _types(result.events())[_types(result.events()).index("run.resumed") :]
    assert after.count("tool.requested") == 1 and "tool.completed" in after
    h.close()


@pytest.mark.parametrize("approve", [False, True])
def test_an_interrupted_external_call_is_never_rerun_without_a_person(tmp_path: Path, approve: bool) -> None:
    """T30: the MCP tool is low risk, but after a crash its result is unknown, so repeating it needs a yes."""
    s = Setup(
        tmp_path,
        task={"allowed_tools": ["write_file", ECHO]},
        genome={"tools": ["write_file", ECHO]},
        policy=_policy_data(echo_risk="low"),
    )
    echo = {"name": ECHO, "arguments": {"text": "hi"}}
    s.crash([{"tool_calls": [echo]}, {"text": "x"}], "tool.requested", name=ECHO)

    asked: list[ApprovalRequest] = []

    def person(request: ApprovalRequest) -> bool:
        asked.append(request)
        return approve

    result, adapter, h = s.resume(
        [{"tool_calls": [echo]}, {"tool_calls": [WRITE]}, {"text": "Done."}], approver=person
    )
    assert result.status == "succeeded"
    assert _resumed(result)["in_flight"]["outcome"] == "unknown"
    told = _first_results(adapter)[0]
    assert told.is_error and "unknown" in told.content
    events = result.events()
    after = events[_types(events).index("run.resumed") :]
    assert len(asked) == 1 and "repeat of a call that a crash interrupted" in asked[0].risk
    echoed = [e for e in after if e.type == "tool.completed" and e.payload["name"] == ECHO]
    assert len(echoed) == (1 if approve else 0)
    if not approve:
        assert any(
            e.type == "tool.denied" and "not approved by a person" in e.payload["reason"] for e in after
        )
    h.close()


def test_an_interrupted_external_call_is_refused_when_no_one_can_approve(tmp_path: Path) -> None:
    s = Setup(
        tmp_path,
        task={"allowed_tools": ["write_file", ECHO]},
        genome={"tools": ["write_file", ECHO]},
        policy=_policy_data(echo_risk="low"),
    )
    echo = {"name": ECHO, "arguments": {"text": "hi"}}
    s.crash([{"tool_calls": [echo]}, {"text": "x"}], "tool.completed", name=ECHO)
    result, adapter, h = s.resume([{"tool_calls": [echo]}, {"tool_calls": [WRITE]}, {"text": "Done."}])
    assert _resumed(result)["in_flight"]["outcome"] == "completed_output_lost"
    assert "output was lost" in _first_results(adapter)[0].content
    after = result.events()[_types(result.events()).index("run.resumed") :]
    assert not [e for e in after if e.type == "tool.completed" and e.payload["name"] == ECHO]
    assert result.status == "succeeded"
    h.close()


def test_a_pending_approval_is_asked_again(tmp_path: Path) -> None:
    s = Setup(
        tmp_path,
        task={"allowed_tools": ["write_file", ECHO], "autonomy": "supervised"},
        genome={"tools": ["write_file", ECHO], "autonomy": "supervised"},
        policy=_policy_data(),  # echo is sensitive
    )
    echo = {"name": ECHO, "arguments": {"text": "hi"}}
    s.crash([{"tool_calls": [echo]}, {"text": "x"}], "approval.requested", name=ECHO)
    asked: list[ApprovalRequest] = []
    result, _, h = s.resume(
        [{"tool_calls": [WRITE]}, {"text": "Done."}], approver=lambda r: asked.append(r) or True
    )
    assert _resumed(result)["in_flight"]["outcome"] == "asked_again"
    assert [r.tool for r in asked] == [ECHO] and result.tool_calls == 2
    assert result.status == "succeeded"
    h.close()


# ------------------------------------------------------------------------------------ refusals


def test_only_interrupted_runs_can_be_resumed(tmp_path: Path) -> None:
    with Harness(state_dir=tmp_path / "state") as h:
        done = h.run(
            make_task(), make_genome(), adapter=ScriptedAdapter([{"tool_calls": [WRITE]}, {"text": "ok"}])
        )
        with pytest.raises(ResumeRefused, match="is succeeded"):
            h.resume(done.run_id, adapter=ScriptedAdapter([]))


def test_resume_needs_the_same_policy(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "model.request", step=2)
    other = Harness(state_dir=s.state, policy=HarnessPolicy.model_validate({"max_file_bytes": 1234}))
    with pytest.raises(ResumeRefused, match="same policy"):
        other.resume(RUN_ID, adapter=ScriptedAdapter([]))
    other.close()


def test_a_run_of_a_version_with_other_prices_is_refused_with_the_real_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = Setup(tmp_path)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "model.request", step=2)
    prices = {"some/new-model": {"input_per_mtok": 1.0, "output_per_mtok": 2.0}}
    newer = Harness(state_dir=s.state, policy=HarnessPolicy.model_validate({"prices": prices}))
    with pytest.raises(ResumeRefused, match="same policy file"):  # the same ORBIS: someone changed the file
        newer.resume(RUN_ID, adapter=ScriptedAdapter([]))
    started_by = __version__
    monkeypatch.setattr("orbis.harness.__version__", "99.0.0")
    with pytest.raises(ResumeRefused, match=f"pip install project-orbis=={started_by}"):
        newer.resume(RUN_ID, adapter=ScriptedAdapter([]))
    newer.close()
    other = Harness(state_dir=s.state, policy=HarnessPolicy.model_validate({"max_file_bytes": 1234}))
    with pytest.raises(ResumeRefused, match="same policy file"):  # more than the prices is different
        other.resume(RUN_ID, adapter=ScriptedAdapter([]))
    other.close()


def test_an_edited_checkpoint_is_refused(tmp_path: Path) -> None:
    s = Setup(tmp_path, priced=True)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "model.request", step=2)
    with sqlite3.connect(s.state / "orbis.db") as db:
        (data,) = db.execute("SELECT data FROM checkpoints WHERE run_id=?", (RUN_ID,)).fetchone()
        cheaper = json.loads(data)
        cheaper["counters"]["cost_usd"] = 0.0  # try to wipe the money already spent
        db.execute("UPDATE checkpoints SET data=? WHERE run_id=?", (json.dumps(cheaper), RUN_ID))
    h = s.harness()
    with pytest.raises(ResumeRefused, match="does not match the run's trace"):
        h.resume(RUN_ID, adapter=PricedScript([]))
    h.close()


def test_a_run_that_crashed_before_its_first_checkpoint_cannot_resume(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.crash([{"text": "x"}], "run.started")
    h = s.harness()
    with pytest.raises(ResumeRefused, match="nothing to resume"):
        h.resume(RUN_ID, adapter=ScriptedAdapter([]))
    h.close()


# ------------------------------------------------------------------------------------------ CLI


def test_cli_resume(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s = Setup(tmp_path)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "model.request", step=2)
    script = tmp_path / "rest.yaml"
    script.write_text('orbis_script: "1"\nturns:\n  - text: Done.\n', encoding="utf-8")
    assert main(["--state-dir", str(s.state), "resume", RUN_ID, "--script", str(script)]) == 0
    out = capsys.readouterr().out
    assert "run.resumed" in out and "status: succeeded" in out
    assert main(["--state-dir", str(s.state), "resume", RUN_ID, "--script", str(script)]) == 2
    assert "cannot resume" in capsys.readouterr().err
    assert main(["--state-dir", str(s.state), "trace", RUN_ID, "--verify"]) == 0


def test_with_a_tight_budget_a_lost_call_uses_up_what_was_left(tmp_path: Path) -> None:
    s = Setup(tmp_path, priced=True)  # $0.10: each reply limit is sized so its worst case just fits
    s.crash([{"tool_calls": [WRITE]}, {"text": "never answered"}], "model.request", step=2)
    result, adapter, h = s.resume([{"text": "Done."}])
    assert result.succeeded and "cost limit" in result.note  # the file from step 1 is right
    assert adapter.requests == [] and result.cost_conservative
    assert result.cost_usd <= 0.10 + 1e-9  # charged up to the limit, never past it
    h.close()


def test_checkpoints_keep_the_conversation_exactly() -> None:
    from pydantic import BaseModel

    from orbis.checkpoint import message_from_json, message_to_json
    from orbis.models import ToolCall, ToolResult, ToolResultsMessage, UserMessage
    from orbis.models.base import AssistantMessage

    class Block(BaseModel):  # stands in for a provider SDK object, e.g. a thinking block
        type: str
        signature: str | None = None

    messages = [
        UserMessage("task"),
        AssistantMessage(
            "hi", (ToolCall("c1", "write_file", {"path": "a", "content": "é"}),), [Block(type="x")]
        ),
        ToolResultsMessage((ToolResult("c1", "ok"), ToolResult("c2", "bad", is_error=True))),
    ]
    back = [message_from_json(json.loads(json.dumps(message_to_json(m)))) for m in messages]
    assert back[0] == messages[0] and back[2] == messages[2]
    assert isinstance(back[1], AssistantMessage) and back[1].tool_calls == messages[1].tool_calls
    assert back[1].provider_content == [{"type": "x"}]  # plain JSON the adapter can send back as-is


def test_a_resumed_run_still_knows_its_starting_files(tmp_path: Path) -> None:
    # files_unchanged compares with the workspace as it was when the run first started, not as it was
    # when the run was resumed.
    task = {
        "inputs": [{"path": "data.txt", "content": "keep me"}],
        "verification": [
            {"type": "file_equals", "path": "out.txt", "expected": "hello"},
            {"type": "files_unchanged", "paths": ["data.txt"]},
        ],
    }
    s = Setup(tmp_path, task=task)
    s.crash([{"tool_calls": [WRITE]}, {"text": "x"}], "tool.completed", name="write_file")
    result, _, h = s.resume([{"text": "Done."}])
    assert result.status == "succeeded"
    checks = next(e for e in result.events() if e.type == "verification.result").payload["checks"]
    assert checks[1] == {
        "check": "files_unchanged",
        "passed": True,
        "detail": "all listed files are as they were at the start",
    }
    h.close()
