"""Approvals (M2 step 3b, T18): in a supervised run, every sensitive tool call waits for a person. No answer
means no, invalid calls are never put to a person, waiting does not use up the run's time, and decisions
are traced and replayed."""

from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from orbis import ApprovalDecision, ApprovalRequest, Harness, HarnessPolicy, ReplayAdapter, ScriptedAdapter
from orbis.approvals import TerminalApprover
from orbis.cli import main
from orbis.mcp import tool_pin
from orbis.store import Store
from orbis.trace import comparable

from . import fake_mcp_server
from .conftest import EXAMPLES, REPO_ROOT, make_genome, make_task

FAKE = Path(fake_mcp_server.__file__)
DEFS = fake_mcp_server.tool_definitions()
ECHO = "mcp__fake__echo"


def _policy(**extra: Any) -> HarnessPolicy:
    tools = {"echo": {"pin": tool_pin(DEFS["echo"])}}  # risk not set: sensitive
    server = {"command": ["{python}", str(FAKE)], "tools": tools}
    return HarnessPolicy.model_validate({"mcp_servers": {"fake": server}, **extra})


def _turns(*texts: Any) -> list[dict[str, Any]]:
    turns: list[dict[str, Any]] = [
        {"tool_calls": [{"name": ECHO, "arguments": {"text": t} if isinstance(t, str) else t}]} for t in texts
    ]
    turns += [
        {"tool_calls": [{"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}]},
        {"text": "done"},
    ]
    return turns


def _run(
    tmp_path: Path,
    approver: Any,
    *texts: Any,
    policy: HarnessPolicy | None = None,
    record: bool = False,
    run_id: str | None = None,
    timeout: float = 60,
) -> tuple[Any, ScriptedAdapter]:
    adapter = ScriptedAdapter(_turns(*texts))
    task = make_task(
        allowed_tools=["write_file", ECHO],
        limits={"max_steps": 10, "max_tool_calls": 10, "timeout_seconds": timeout},
    )
    h = Harness(state_dir=tmp_path / "state", policy=policy or _policy())
    result = h.run(
        task,
        make_genome(tools=["write_file", ECHO]),
        adapter=adapter,
        approver=approver,
        record=record,
        run_id=run_id,
    )
    return result, adapter


def _shown(adapter: ScriptedAdapter) -> list[Any]:
    return [r for req in adapter.requests for r in getattr(req.messages[-1], "results", ())]


def _types(result: Any) -> list[str]:
    return [e.type for e in result.events()]


def test_an_approved_call_runs(tmp_path: Path) -> None:
    asked: list[ApprovalRequest] = []

    def approve(request: ApprovalRequest) -> bool:
        asked.append(request)
        return True

    result, adapter = _run(tmp_path, approve, "hi")
    assert result.status == "succeeded"
    assert len(asked) == 1
    request = asked[0]
    assert (request.tool, request.risk, request.source) == (ECHO, "sensitive", "MCP server 'fake'")
    assert request.arguments == '{"text": "hi"}' and request.run_id == result.run_id
    types = _types(result)
    order = [types.index(t) for t in ("approval.requested", "approval.granted", "tool.completed")]
    assert order == sorted(order)
    granted = next(e for e in result.events() if e.type == "approval.granted")
    assert granted.actor == "human"
    assert "echo: hi" in _shown(adapter)[0].content


@pytest.mark.parametrize(
    ("approver", "reason"),
    [
        (lambda r: False, "denied"),
        (lambda r: ApprovalDecision(False, "not today"), "not today"),
        (None, "no one was available to approve it (non-interactive run)"),
        (lambda r: 1 / 0, "the approver failed (ZeroDivisionError)"),
        (lambda r: "yes", "denied"),  # only True or an approving decision counts
    ],
)
def test_anything_but_a_clear_yes_is_a_no(tmp_path: Path, approver: Any, reason: str) -> None:
    result, adapter = _run(tmp_path, approver, "hi")
    assert result.status == "succeeded"  # the agent carries on without the tool
    denied = next(e for e in result.events() if e.type == "approval.denied")
    assert denied.payload["reason"] == reason
    assert "tool.completed" not in _types(result)[: _types(result).index("tool.requested", 5)]
    refused = _shown(adapter)[0]
    assert refused.is_error and f"not approved by a person: {reason}" in refused.content


def test_no_answer_in_time_is_a_no(tmp_path: Path) -> None:
    over, answered = threading.Event(), threading.Event()

    def slow(request: ApprovalRequest) -> bool:
        over.wait(100)
        answered.set()
        return True

    result, _ = _run(tmp_path, slow, "hi", policy=_policy(approval_timeout_seconds=0.5))
    assert not answered.is_set()  # the run didn't wait for it
    over.set()
    denied = next(e for e in result.events() if e.type == "approval.denied")
    assert denied.payload["reason"] == "no answer within 0.5s"


def test_waiting_for_a_person_does_not_use_up_the_run_time(tmp_path: Path) -> None:
    def thoughtful(request: ApprovalRequest) -> bool:
        time.sleep(12.5)
        return True

    result, _ = _run(tmp_path, thoughtful, "hi", timeout=12)
    assert result.status == "succeeded"
    assert "approval.granted" in _types(result)


def test_invalid_calls_are_never_put_to_a_person(tmp_path: Path) -> None:
    asked: list[ApprovalRequest] = []
    result, adapter = _run(tmp_path, lambda r: asked.append(r) or True, {"text": 5})
    assert asked == [] and "approval.requested" not in _types(result)
    assert "text: 5 is not of type 'string'" in _shown(adapter)[0].content


def test_status_shows_the_wait_and_cancel_works_while_waiting(tmp_path: Path) -> None:
    seen: list[str] = []
    over, answered = threading.Event(), threading.Event()

    def cancel_instead(request: ApprovalRequest) -> bool:
        with Store(tmp_path / "state") as store:
            seen.append(store.get_run(request.run_id).status)
            store.request_cancel(request.run_id)
        over.wait(100)
        answered.set()
        return True

    result, _ = _run(tmp_path, cancel_instead, "hi")
    assert not answered.is_set()  # the run didn't wait for it
    over.set()
    assert seen == ["awaiting_approval"]
    assert result.status == "cancelled"
    assert "tool.completed" not in _types(result)


def test_secrets_are_hidden_from_the_person_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A made-up key, built in two parts so the repository's own secret scan does not flag this file.
    fake_key = "sk-" + "ant-api03-supersecretvalue-0123456789"
    monkeypatch.setenv("ANTHROPIC_API_KEY", fake_key)
    asked: list[ApprovalRequest] = []
    _run(tmp_path, lambda r: asked.append(r) or False, f"key {fake_key}")
    assert "supersecretvalue" not in asked[0].arguments


def test_decisions_are_recorded_and_replayed_without_asking(tmp_path: Path) -> None:
    answers = iter([True, False])
    original, _ = _run(tmp_path, lambda r: next(answers), "one", "two", record=True)
    assert original.recording is not None
    decisions = [
        json.loads(line)["approval"]
        for line in original.recording.read_text(encoding="utf-8").splitlines()
        if line.startswith('{"approval"')
    ]
    assert [d["approved"] for d in decisions] == [True, False]

    def must_not_ask(request: ApprovalRequest) -> bool:
        raise AssertionError("replay asked a person")

    adapter = ReplayAdapter.from_file(original.recording)
    limits = {"max_steps": 10, "max_tool_calls": 10, "timeout_seconds": 60}
    task = make_task(allowed_tools=["write_file", ECHO], limits=limits)
    h = Harness(state_dir=tmp_path / "replay", policy=_policy())
    replay = h.run(task, make_genome(tools=["write_file", ECHO]), adapter=adapter, approver=must_not_ask)
    assert replay.status == original.status == "succeeded"
    assert comparable(replay.events()) == comparable(original.events())


def test_terminal_approver_needs_an_explicit_yes() -> None:
    request = ApprovalRequest(
        "run-1",
        "call_1",
        ECHO,
        "sensitive",
        "MCP server 'fake'",
        '{"text": "a\\u001b[2J"}',
        600,
        "bob\x1b[2J",
    )
    for typed, approved in (
        ("y", True),
        ("YES\n", True),
        ("", False),
        ("no", False),
        ("yy", False),
        (None, False),
    ):
        out = io.StringIO()
        decision = TerminalApprover(read_line=lambda _t, typed=typed: typed, out=out)(request)
        assert decision.approved is approved, typed
        assert "APPROVAL NEEDED" in out.getvalue() and ECHO in out.getvalue()
        assert "agent:     bob" in out.getvalue()
        assert "\x1b" not in out.getvalue()  # control characters never reach the terminal
        assert "Denied automatically after 10 min" in out.getvalue()
    out = io.StringIO()
    assert TerminalApprover(read_line=lambda _t: None, out=out)(request).reason == "no answer in time"


def test_cli_without_a_terminal_denies(tmp_path: Path) -> None:
    policy = tmp_path / "policy.yaml"
    policy.write_text(json.dumps(_policy().model_dump(mode="json") | {"orbis_policy": "1"}), encoding="utf-8")
    task = tmp_path / "task.yaml"
    task.write_text(
        json.dumps(make_task(allowed_tools=["write_file", ECHO]).model_dump(mode="json", exclude_none=True)),
        encoding="utf-8",
    )
    agent = tmp_path / "agent.yaml"
    agent.write_text(
        json.dumps(make_genome(tools=["write_file", ECHO]).model_dump(mode="json", exclude_none=True)),
        encoding="utf-8",
    )
    script = tmp_path / "script.yaml"
    script.write_text(json.dumps({"orbis_script": "1", "turns": _turns("hi")}), encoding="utf-8")
    state = tmp_path / "state"
    args = ["--state-dir", str(state), "run", str(task), "--agent", str(agent), "--policy", str(policy)]
    assert main([*args, "--script", str(script), "--quiet"]) == 0  # stdin is not a terminal under pytest
    with Store(state) as store:
        run = store.list_runs(1)[0]
        denied = [e for e in store.events(run.run_id) if e.type == "approval.denied"]
    assert denied and "non-interactive" in denied[0].payload["reason"]


def test_bounded_runs_cannot_use_sensitive_tools(tmp_path: Path) -> None:
    task = make_task(allowed_tools=["write_file", ECHO], autonomy="bounded")
    genome = make_genome(tools=["write_file", ECHO], autonomy="bounded")
    adapter = ScriptedAdapter(_turns("hi"))
    result = Harness(state_dir=tmp_path / "s", policy=_policy()).run(task, genome, adapter=adapter)
    assert result.status == "rejected" and "only be used in a supervised run" in result.reason
    assert adapter.requests == []


# ------------------------------------------------------------------------------- the approval demo

DEMO = EXAMPLES / "approval"


@pytest.mark.parametrize("answer", [True, False])
def test_approval_demo_writes_a_note_only_when_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: bool
) -> None:
    import orbis

    monkeypatch.chdir(REPO_ROOT)  # the example policy's paths are relative to the repository
    policy = orbis.load_policy(DEMO / "policy.yaml")
    data = policy.model_dump(mode="json")
    notes = tmp_path / "notes.txt"
    data["mcp_servers"]["notes"]["command"][-1] = str(notes)  # keep the test's note out of the repository
    policy = HarnessPolicy.model_validate(data)
    assert policy.mcp_servers["notes"].tools["add_note"].risk == "sensitive"
    task, genome = orbis.load_task(DEMO / "task.yaml"), orbis.load_genome(DEMO / "agent.yaml")
    asked: list[ApprovalRequest] = []
    result = Harness(state_dir=tmp_path / "s", policy=policy).run(
        task,
        genome,
        adapter=ScriptedAdapter.from_file(DEMO / "script.yaml"),
        approver=lambda r: asked.append(r) or answer,
    )
    assert result.status == "succeeded" and len(asked) == 1
    assert asked[0].arguments == '{"text": "Hello from the ORBIS approval demo"}'
    if answer:
        assert notes.read_text(encoding="utf-8") == "Hello from the ORBIS approval demo\n"
    else:
        assert not notes.exists()


def test_approval_demo_pin_matches_its_server() -> None:
    import importlib.util

    import orbis

    spec = importlib.util.spec_from_file_location("notes_server", DEMO / "notes_server.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    approval = orbis.load_policy(DEMO / "policy.yaml").mcp_servers["notes"].tools["add_note"]
    assert approval.pin == tool_pin(module.ADD_NOTE)
