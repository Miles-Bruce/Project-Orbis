"""ORBIS as an MCP server, the tool (M2.5 step 2): run_task_contract, in-process and as a real
`orbis mcp serve` process driven by ORBIS's own MCP client in both protocol versions."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
import yaml

from orbis import Harness
from orbis.contracts import HarnessPolicy, McpServer, document_data, load_policy
from orbis.mcp import McpConnection, tool_pin
from orbis.serve import SENSITIVE_REFUSED, VERIFIER_NOTE, ServeConfig, TaskService, load_serve_config
from orbis.store import Store
from orbis.trace import render

from . import fake_mcp_server
from .conftest import EXAMPLES, make_genome

AGENT = EXAMPLES / "hello-file" / "agent.yaml"
SCRIPT = EXAMPLES / "hello-file" / "script.yaml"
HELLO = yaml.safe_load((EXAMPLES / "hello-file" / "task.yaml").read_text(encoding="utf-8"))
FAKE = Path(fake_mcp_server.__file__)
ECHO = "mcp__fake__echo"


def _write(path: Path, data: Any) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def _service(
    tmp_path: Path,
    *,
    section: dict[str, Any] | None = None,
    script: Path | None = SCRIPT,
    **policy: Any,
) -> TaskService:
    data = {
        "orbis_policy": "1",
        "mcp_server": {"agents": {"writer": str(AGENT)}, **(section or {})},
        **policy,
    }
    config = load_serve_config(HarnessPolicy.model_validate(data), tmp_path, tmp_path / "state", script)
    return TaskService(config)


def _call(service: TaskService, arguments: Any, **kw: Any) -> tuple[str, bool]:
    result = service.call(
        arguments,
        client=kw.get("client"),
        progress=kw.get("progress"),
        cancelled=kw.get("cancelled") or threading.Event(),
    )
    return result["content"][0]["text"], result["isError"]


def _events(state: Path, run_id: str) -> list[Any]:
    with Store(state) as store:
        return store.events(store.find_run(run_id).run_id)


def _run_id(text: str) -> str:
    return text.split()[2].rstrip(":")


# ---------------------------------------------------------------------------------- happy path


def test_hello_file_runs_and_the_answer_says_who_wrote_the_verifiers(tmp_path: Path) -> None:
    sent: list[str] = []
    text, is_error = _call(
        _service(tmp_path),
        {"agent": "writer", "task": HELLO},
        client={"name": "tester", "verified": False},
        progress=sent.append,
    )
    assert not is_error
    assert ": succeeded" in text.splitlines()[0]
    assert VERIFIER_NOTE in text  # D-018 change 2
    assert "PASS file_equals" in text
    assert "--- fizzbuzz.txt" in text and "FizzBuzz" in text
    assert sent == [
        "started",
        "step 1: asking the model",
        "tool call: write_file",
        "step 2: asking the model",
        "verification: passed",
        "finished: succeeded",
    ]
    events = _events(tmp_path / "state", _run_id(text))
    origin = events[0].payload["origin"]
    assert origin["via"] == "mcp_server" and origin["verifiers_written_by"] == "caller"
    assert origin["client"] == {"name": "tester", "verified": False}
    assert origin["note"] == VERIFIER_NOTE
    returned = events[-1]
    assert returned.type == "mcp.result_returned" and returned.payload["files"] == {"fizzbuzz.txt": 58}
    with Store(tmp_path / "state") as store:
        record = store.find_run(_run_id(text))
        assert store.verify_chain(record.run_id).ok
        assert record.last_hash in text  # the hash reported includes the events added after the run
        shown = render(record, store.events(record.run_id))
    assert "via mcp_server (caller says it is tester, unverified); verifiers written by the caller" in shown
    assert "sent to the caller: fizzbuzz.txt (58 chars)" in shown


def test_the_tool_definition_lists_only_the_operators_agents_and_fits_clients(tmp_path: Path) -> None:
    definition = _service(tmp_path).definition()
    schema = definition["inputSchema"]
    assert definition["name"] == "run_task_contract"
    assert schema["properties"]["agent"]["enum"] == ["writer"]
    assert schema["required"] == ["agent", "task"] and schema["additionalProperties"] is False
    assert "TaskContract" in schema["$defs"]
    assert "verifiers" in definition["description"] and "none" in definition["description"]
    assert len(tool_pin(definition)) > 0
    assert len(json.dumps(definition)) < 50_000  # ORBIS's own client caps schemas at 50,000 bytes


# ---------------------------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ("text", "must be an object"),
        ({"agent": "writer", "task": HELLO, "policy": {}}, "unknown argument"),
        ({"agent": "admin", "task": HELLO}, "agent must be one of ['writer']"),
        ({"agent": "writer", "task": "do it"}, "Task Contract object"),
        ({"agent": "writer", "task": {"orbis_policy": "1", "allowed_providers": ["evil"]}}, "orbis_task"),
        ({"agent": "writer", "task": {**HELLO, "endpoint": "http://evil"}}, "endpoint"),
    ],
)
def test_bad_arguments_are_refused_without_a_run(tmp_path: Path, arguments: Any, message: str) -> None:
    text, is_error = _call(_service(tmp_path), arguments)
    assert is_error and message in text and "did not run" in text
    assert not (tmp_path / "state" / "runs").exists()


def test_a_limit_above_the_policy_ceiling_is_rejected_and_recorded(tmp_path: Path) -> None:
    task = {**HELLO, "limits": {**HELLO["limits"], "max_cost_usd": 50}}
    text, is_error = _call(_service(tmp_path), {"agent": "writer", "task": task})
    assert is_error and ": rejected" in text
    assert [e.type for e in _events(tmp_path / "state", _run_id(text))][:2] == ["run.created", "run.rejected"]


def test_project_folders_need_listing_for_the_server_and_none_are_listed_by_default(tmp_path: Path) -> None:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "secret-notes.txt").write_text("private", encoding="utf-8")
    task = {**HELLO, "project": {"root": "proj"}, "write_paths": ["fizzbuzz.txt"]}
    task.pop("inputs", None)
    service = _service(tmp_path, project_roots={"proj": str(folder)})  # in the policy, not for callers
    text, is_error = _call(service, {"agent": "writer", "task": task})
    assert is_error and "'proj' is not available to callers" in text and "(available: none)" in text
    assert not (tmp_path / "state" / "runs").exists()  # refused before any run, so nothing was copied


def test_a_listed_project_folder_works_on_a_copy_and_the_real_folder_is_untouched(tmp_path: Path) -> None:
    folder = tmp_path / "proj"
    folder.mkdir()
    (folder / "readme.txt").write_text("hello", encoding="utf-8")
    task = {**HELLO, "project": {"root": "proj"}, "write_paths": ["fizzbuzz.txt"]}
    task.pop("inputs", None)
    service = _service(tmp_path, section={"project_roots": ["proj"]}, project_roots={"proj": str(folder)})
    text, is_error = _call(service, {"agent": "writer", "task": task})
    assert not is_error and ": succeeded" in text
    assert "Changed in the copy of the project folder" in text and "fizzbuzz.txt" in text
    assert sorted(p.name for p in folder.iterdir()) == ["readme.txt"]  # no apply through the server


def test_sensitive_tools_are_refused_and_the_refusal_is_in_the_trace(tmp_path: Path) -> None:
    pin = tool_pin(fake_mcp_server.tool_definitions()["echo"])
    genome = _write(tmp_path / "agent.yaml", document_data(make_genome(tools=["write_file", ECHO])))
    script = _write(
        tmp_path / "script.yaml",
        {
            "orbis_script": "1",
            "turns": [
                {"tool_calls": [{"name": ECHO, "arguments": {"text": "hi"}}]},
                {"tool_calls": [{"name": "write_file", "arguments": {"path": "out.txt", "content": "x"}}]},
                {"text": "done"},
            ],
        },
    )
    data = {
        "mcp_server": {"agents": {"writer": str(genome)}},
        "mcp_servers": {"fake": {"command": ["{python}", str(FAKE)], "tools": {"echo": {"pin": pin}}}},
    }
    config = load_serve_config(HarnessPolicy.model_validate(data), tmp_path, tmp_path / "state", script)
    task = {
        "orbis_task": "1",
        "objective": "Write out.txt",
        "deliverables": ["out.txt"],
        "allowed_tools": ["write_file", ECHO],
        "verification": [{"type": "file_exists", "path": "out.txt"}],
    }
    text, _ = _call(TaskService(config), {"agent": "writer", "task": task})
    denied = [e for e in _events(tmp_path / "state", _run_id(text)) if e.type == "approval.denied"]
    assert len(denied) == 1 and denied[0].payload["reason"] == SENSITIVE_REFUSED


def test_the_session_budget_is_checked_against_the_worst_case_before_a_run(tmp_path: Path) -> None:
    # The hello-file task's cost limit is $0.10, so a $0.05 session budget refuses it before it starts.
    text, is_error = _call(
        _service(tmp_path, section={"max_total_cost_usd": 0.05}), {"agent": "writer", "task": HELLO}
    )
    assert is_error and "($0.10) is more than what is left of this session's budget ($0.05" in text
    assert not (tmp_path / "state" / "runs").exists()
    cheap = {**HELLO, "limits": {**HELLO["limits"], "max_cost_usd": 0.05}}
    text, is_error = _call(
        _service(tmp_path, section={"max_total_cost_usd": 0.05}), {"agent": "writer", "task": cheap}
    )
    assert not is_error and ": succeeded" in text


def test_the_session_run_limit_is_enforced(tmp_path: Path) -> None:
    service = _service(tmp_path, section={"max_runs": 1})
    assert not _call(service, {"agent": "writer", "task": HELLO})[1]
    text, is_error = _call(service, {"agent": "writer", "task": HELLO})
    assert is_error and "used its 1 runs" in text


def test_a_cancel_before_the_first_step_cancels_the_run_and_records_it(tmp_path: Path) -> None:
    cancelled = threading.Event()
    cancelled.set()
    text, _ = _call(_service(tmp_path), {"agent": "writer", "task": HELLO}, cancelled=cancelled)
    assert ": cancelled" in text
    types = [e.type for e in _events(tmp_path / "state", _run_id(text))]
    assert "run.cancelled" in types and "model.request" not in types


def test_a_cancel_that_comes_after_the_run_ended_is_still_recorded(tmp_path: Path) -> None:
    cancelled = threading.Event()

    def progress(message: str) -> None:
        if message.startswith("finished"):
            cancelled.set()  # the caller's timeout fires just as the run ends

    text, _ = _call(
        _service(tmp_path), {"agent": "writer", "task": HELLO}, cancelled=cancelled, progress=progress
    )
    events = _events(tmp_path / "state", _run_id(text))
    late = [e for e in events if e.type == "mcp.call_cancelled"]
    assert len(late) == 1 and "already ended 'succeeded'" in late[0].payload["reason"]
    assert events[-1].payload["cancelled"] is True


def test_deliverables_are_cut_to_the_operators_limit(tmp_path: Path) -> None:
    text, _ = _call(_service(tmp_path, section={"max_result_chars": 10}), {"agent": "writer", "task": HELLO})
    assert "--- fizzbuzz.txt (10 chars) ---" in text and "[cut: deliverables are limited to 10" in text
    returned = _events(tmp_path / "state", _run_id(text))[-1]
    assert returned.payload == {"files": {"fizzbuzz.txt": 10}, "cut": True, "cancelled": False}


def test_serve_refuses_to_start_without_an_mcp_server_section_or_with_a_bad_agent(tmp_path: Path) -> None:
    with pytest.raises(Exception, match="no mcp_server section"):
        load_serve_config(HarnessPolicy(), tmp_path, tmp_path / "state")
    bad = HarnessPolicy.model_validate({"mcp_server": {"agents": {"writer": "missing.yaml"}}})
    with pytest.raises(Exception, match="mcp_server agent 'writer'"):
        load_serve_config(bad, tmp_path, tmp_path / "state")


def test_agent_paths_are_relative_to_the_policy_file(tmp_path: Path) -> None:
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "w.yaml").write_text(AGENT.read_text(encoding="utf-8"), encoding="utf-8")
    policy = _write(
        tmp_path / "policy.yaml", {"orbis_policy": "1", "mcp_server": {"agents": {"w": "agents/w.yaml"}}}
    )
    config: ServeConfig = load_serve_config(load_policy(policy), tmp_path, tmp_path / "state")
    assert config.agents["w"].name == "file-writer"


# ------------------------------------------------------------------------- the real server process


def _policy_file(tmp_path: Path) -> Path:
    return _write(
        tmp_path / "policy.yaml", {"orbis_policy": "1", "mcp_server": {"agents": {"writer": str(AGENT)}}}
    )


@pytest.mark.parametrize("protocol", ["auto", "2025-11-25"])
def test_orbis_mcp_serve_works_with_orbis_own_client(tmp_path: Path, protocol: str) -> None:
    state = tmp_path / "state"
    command = ["{python}", "-m", "orbis", "--state-dir", str(state), "mcp", "serve"]
    command += ["--policy", str(_policy_file(tmp_path)), "--script", str(SCRIPT)]
    spec = McpServer.model_validate({"command": command, "protocol": protocol, "startup_timeout_seconds": 60})
    conn = McpConnection("orbis", spec)
    conn.start()
    try:
        assert conn.protocol == ("2026-07-28" if protocol == "auto" else "2025-11-25")
        assert conn.server_info["name"] == "orbis"
        tools = conn.list_tools(30)
        assert [t["name"] for t in tools] == ["run_task_contract"]
        result = conn.call_tool("run_task_contract", {"agent": "writer", "task": HELLO}, 120)
    finally:
        conn.close()
    text = result["content"][0]["text"]
    assert result["isError"] is False and ": succeeded" in text and VERIFIER_NOTE in text
    origin = _events(state, _run_id(text))[0].payload["origin"]
    assert origin["client"] == {"name": "orbis", "version": origin["client"]["version"], "verified": False}
    with Harness(state_dir=state) as harness:
        assert harness.store.verify_chain(harness.store.find_run(_run_id(text)).run_id).ok


def test_orbis_mcp_serve_without_a_usable_policy_exits_with_a_clear_message(tmp_path: Path) -> None:
    empty = _write(tmp_path / "policy.yaml", {"orbis_policy": "1"})
    for args in (["--policy", str(empty)], ["--policy", str(tmp_path / "missing.yaml")]):
        done = subprocess.run(
            [sys.executable, "-m", "orbis", "--state-dir", str(tmp_path / "s"), "mcp", "serve", *args],
            capture_output=True,
            text=True,
            input="",
            timeout=60,
            check=False,
        )
        assert done.returncode == 2 and done.stdout == ""
        assert "mcp_server" in done.stderr


def test_the_server_keeps_stdout_for_protocol_messages_only(tmp_path: Path) -> None:
    lines = '{"jsonrpc": "2.0", "id": 1, "method": "ping"}\n' + "x" * 10 + "\n"
    command = [sys.executable, "-m", "orbis", "--state-dir", str(tmp_path / "s"), "mcp", "serve"]
    done = subprocess.run(
        [*command, "--policy", str(_policy_file(tmp_path))],
        capture_output=True,
        text=True,
        input=lines,
        timeout=60,
        check=False,
    )
    out = [json.loads(line) for line in done.stdout.splitlines()]
    assert out[0] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert out[1]["error"]["code"] == -32700
    assert "orbis mcp serve" in done.stderr and "agents writer" in done.stderr
    assert done.returncode == 0


def test_the_shipped_example_serves_as_its_readme_says(tmp_path: Path) -> None:
    """examples/mcp-server/: its policy, the hello-file scripted model, the hello-file task."""
    policy = EXAMPLES / "mcp-server" / "policy.yaml"
    command = ["{python}", "-m", "orbis", "--state-dir", str(tmp_path / "state"), "mcp", "serve"]
    command += ["--policy", str(policy), "--script", str(SCRIPT)]
    spec = McpServer.model_validate({"command": command, "cwd": str(tmp_path), "startup_timeout_seconds": 60})
    conn = McpConnection("orbis", spec)
    conn.start()
    try:
        result = conn.call_tool("run_task_contract", {"agent": "writer", "task": HELLO}, 120)
    finally:
        conn.close()
    assert result["isError"] is False and ": succeeded" in result["content"][0]["text"]
    settings = load_policy(policy).mcp_server
    assert settings is not None and (settings.max_runs, settings.max_total_cost_usd) == (20, 1.0)
    assert settings.project_roots == []


def test_callers_get_no_memory_even_from_an_agent_the_policy_grants_memory(tmp_path: Path) -> None:
    folder = EXAMPLES / "memory"
    memory_policy = yaml.safe_load((folder / "policy.yaml").read_text(encoding="utf-8"))["memory"]
    data = {"mcp_server": {"agents": {"keeper": str(folder / "agent.yaml")}}, "memory": memory_policy}
    config = load_serve_config(
        HarnessPolicy.model_validate(data), tmp_path, tmp_path / "state", folder / "store" / "script.yaml"
    )
    assert config.policy.memory is not None and config.policy.memory.agents == {}
    task = yaml.safe_load((folder / "store" / "task.yaml").read_text(encoding="utf-8"))
    text, _ = _call(TaskService(config), {"agent": "keeper", "task": task})
    assert "rejected" in text and "no memory scope is" in text
    assert not (tmp_path / "state" / "memory.db").exists()
