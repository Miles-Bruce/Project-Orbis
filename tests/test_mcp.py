"""MCP client (M2 step 3a): read-only MCP tools under ORBIS's rules, tested against a tiny fake server.

Covers: both protocol versions, approval by name and pin, refusal of changed tools, operator-set risk (the
server's own claims are ignored), untrusted output handling, failures, the minimal environment, and that
servers are stopped when a run ends.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

import pytest

import orbis
from orbis import Harness, HarnessPolicy, ScriptedAdapter
from orbis.cli import main
from orbis.contracts import parse_document
from orbis.errors import McpError
from orbis.mcp import McpConnection, check_arguments, compile_schema, render_result, tool_pin
from orbis.procs import pid_alive

from . import fake_mcp_server
from .conftest import EXAMPLES, REPO_ROOT, SchemaServer, make_genome, make_task

FAKE = Path(fake_mcp_server.__file__)
DEFS = fake_mcp_server.tool_definitions()


def _server(*flags: str, tools: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    if tools is None:
        tools = {name: {"pin": tool_pin(DEFS[name]), "risk": "low"} for name in DEFS}
    return {"command": ["{python}", str(FAKE), *flags], "tools": tools, **extra}


def _policy(*flags: str, **kw: Any) -> HarnessPolicy:
    return HarnessPolicy.model_validate({"mcp_servers": {"fake": _server(*flags, **kw)}})


def _run(
    tmp_path: Path,
    policy: HarnessPolicy,
    calls: list[tuple[str, dict[str, Any]]],
    tools: tuple[str, ...] = ("mcp__fake__echo",),
) -> tuple[Any, ScriptedAdapter]:
    """A scripted agent makes the given tool calls (one per turn), then writes out.txt and finishes."""
    turns: list[dict[str, Any]] = [{"tool_calls": [{"name": n, "arguments": a}]} for n, a in calls]
    turns += [
        {"tool_calls": [{"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}]},
        {"text": "done"},
    ]
    adapter = ScriptedAdapter(turns)
    task = make_task(allowed_tools=["write_file", *tools], limits={"max_steps": 10, "max_tool_calls": 10})
    genome = make_genome(tools=["write_file", *tools])
    h = Harness(state_dir=tmp_path / "state", policy=policy)  # left open so tests can read the events
    return h.run(task, genome, adapter=adapter), adapter


def _tool_results(adapter: ScriptedAdapter) -> list[Any]:
    """Every tool result the model was shown, in order."""
    out = []
    for request in adapter.requests:
        last = request.messages[-1]
        out += list(getattr(last, "results", ()))
    return out


# ------------------------------------------------------------------------------------------ policy


def test_mcp_tool_names_and_approvals_are_validated() -> None:
    genome = make_genome(tools=["mcp__git__git_log", "write_file"])
    assert "mcp__git__git_log" in genome.tools
    for bad in ("mcp.git.git_log", "mcp__Git__x", "mcp__git__", "mcp__git__has.dot"):
        with pytest.raises(Exception, match="tools"):
            make_genome(tools=[bad])
    with pytest.raises(Exception, match="pin"):
        HarnessPolicy.model_validate({"mcp_servers": {"s": _server(tools={"echo": {"pin": "abc"}})}})
    with pytest.raises(Exception, match="longer than 64 characters"):
        HarnessPolicy.model_validate(
            {"mcp_servers": {"a" * 40: _server(tools={"t" * 30: {"pin": tool_pin(DEFS["echo"])}})}}
        )
    with pytest.raises(Exception, match="Extra inputs"):  # a typo can never silently disable a setting
        HarnessPolicy.model_validate({"mcp_servers": {"s": _server(comand=["x"])}})


def test_risk_defaults_to_sensitive_and_passed_variables_are_secret() -> None:
    policy = HarnessPolicy.model_validate(
        {
            "mcp_servers": {
                "s": _server(tools={"echo": {"pin": tool_pin(DEFS["echo"])}}, pass_env=["GH_TOKEN"])
            }
        }
    )
    assert policy.mcp_servers["s"].tools["echo"].risk == "sensitive"
    assert "GH_TOKEN" in policy.secret_names()


def test_pin_covers_name_description_and_schema() -> None:
    echo = DEFS["echo"]
    assert tool_pin(echo) == tool_pin(json.loads(json.dumps(echo)))
    assert tool_pin(echo) != tool_pin(fake_mcp_server.tool_definitions(changed=True)["echo"])
    assert tool_pin(echo) != tool_pin({**echo, "inputSchema": {"type": "object"}})
    assert tool_pin(echo) == tool_pin({**echo, "annotations": {"readOnlyHint": False}})  # not trusted anyway


# -------------------------------------------------------------------------------------- connection


@pytest.mark.parametrize(
    ("flags", "version"),
    [
        ((), "2026-07-28"),
        (("--legacy",), "2025-11-25"),
        (("--legacy", "--exit-on-probe"), "2025-11-25"),
        (("--page-size", "3"), "2026-07-28"),
    ],
)
def test_connects_to_new_and_older_servers(flags: tuple[str, ...], version: str) -> None:
    conn = McpConnection("fake", _policy(*flags).mcp_servers["fake"])
    try:
        conn.start()
        assert conn.protocol == version
        assert sorted(t["name"] for t in conn.list_tools(5)) == sorted(DEFS)
        assert render_result(conn.call_tool("echo", {"text": "hi"}, 5)) == ("echo: hi", False)
    finally:
        conn.close()


def test_older_server_that_ignores_the_probe_is_reached_after_a_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("orbis.mcp.PROBE_TIMEOUT_SECONDS", 0.5)
    conn = McpConnection("fake", _policy("--legacy", "--silent-probe").mcp_servers["fake"])
    try:
        conn.start()
        assert conn.protocol == "2025-11-25"
    finally:
        conn.close()


def test_a_server_that_prints_junk_on_stdout_is_refused() -> None:
    conn = McpConnection("fake", _policy("--noisy").mcp_servers["fake"])
    with pytest.raises(McpError, match="not an MCP message"):
        conn.start()
    conn.close()


def test_a_missing_program_is_a_clear_error() -> None:
    spec = HarnessPolicy.model_validate(
        {"mcp_servers": {"s": {"command": ["no-such-program-orbis-test"]}}}
    ).mcp_servers["s"]
    with pytest.raises(McpError, match="cannot find the program"):
        McpConnection("s", spec).start()


def test_results_are_rendered_as_text() -> None:
    assert render_result({"content": [], "structuredContent": {"sum": 5}}) == ('{"sum": 5}', False)
    text, is_error = render_result(
        {"content": [{"type": "image", "mimeType": "image/png", "data": "AAAA"}], "isError": True}
    )
    assert text == "[image omitted (image/png)]" and is_error


def test_arguments_get_full_json_schema_checks() -> None:
    echo = compile_schema(DEFS["echo"]["inputSchema"])
    assert check_arguments(echo, {"text": "ok"}) == []
    problems = check_arguments(echo, {"text": 3, "x": 1})
    assert "text: 3 is not of type 'string'" in problems
    assert any("'x' was unexpected" in p for p in problems)
    add = compile_schema(DEFS["add"]["inputSchema"])
    assert check_arguments(add, {"a": True, "b": 1}) == ["a: True is not of type 'integer'"]
    # Beyond the top level: nested objects, enums, patterns and lengths are all checked.
    nested = compile_schema(
        {
            "type": "object",
            "properties": {
                "item": {
                    "type": "object",
                    "properties": {
                        "kind": {"enum": ["a", "b"]},
                        "code": {"type": "string", "pattern": "^[0-9]+$"},
                    },
                    "required": ["kind"],
                },
                "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
            },
        }
    )
    problems = check_arguments(nested, {"item": {"kind": "c", "code": "x1"}, "tags": ["a", 1, "c"]})
    assert "item.kind: 'c' is not one of ['a', 'b']" in problems
    assert "item.code: 'x1' does not match '^[0-9]+$'" in problems
    assert "tags.1: 1 is not of type 'string'" in problems
    assert any(p.startswith("tags: ") and "too long" in p for p in problems)


def test_invalid_or_remote_schemas_are_handled_without_network(schema_server: SchemaServer) -> None:
    with pytest.raises(ValueError, match="schema is invalid"):
        compile_schema({"type": "object", "properties": {"a": {"type": "no-such-type"}}})
    # The reference points at a real server that would answer. Left to its defaults, jsonschema would
    # download it; ORBIS must not, so the server must see no request at all.
    remote = compile_schema({"type": "object", "properties": {"a": {"$ref": schema_server.url}}})
    assert check_arguments(remote, {"a": 1})[0].startswith("the tool's schema could not be applied")
    assert schema_server.hits == []
    # References inside the schema itself still work.
    local = compile_schema(
        {"$defs": {"n": {"type": "integer"}}, "type": "object", "properties": {"a": {"$ref": "#/$defs/n"}}}
    )
    assert check_arguments(local, {"a": 1}) == []
    assert check_arguments(local, {"a": "x"}) != []


# ----------------------------------------------------------------------------------------- harness


def test_agent_uses_an_approved_read_only_tool(tmp_path: Path) -> None:
    result, adapter = _run(tmp_path, _policy(), [("mcp__fake__echo", {"text": "hello"})])
    assert result.status == "succeeded"
    types = [e.type for e in result.events()]
    assert types[:3] == ["run.created", "mcp.connected", "run.started"]
    connected = result.events()[1].payload
    assert connected["protocol"] == "2026-07-28" and connected["tools"] == ["mcp__fake__echo"]
    first = adapter.requests[0]
    spec = next(t for t in first.tools if t.name == "mcp__fake__echo")
    assert spec.description.startswith("[External tool from MCP server 'fake'")
    assert spec.input_schema == DEFS["echo"]["inputSchema"]
    assert "mcp__ are external programs" in first.system
    output = _tool_results(adapter)[0]
    assert not output.is_error
    assert output.content.startswith('<tool_output tool="mcp__fake__echo" trust="untrusted">')
    assert "echo: hello" in output.content


def test_unapproved_tool_is_unknown_and_no_server_starts(tmp_path: Path) -> None:
    # The command does not exist: if ORBIS tried to start the server, the error would say so.
    policy = HarnessPolicy.model_validate({"mcp_servers": {"fake": {"command": ["no-such-program-orbis"]}}})
    result, adapter = _run(tmp_path, policy, [])
    assert result.status == "rejected"
    assert "unknown tool(s) ['mcp__fake__echo']" in result.reason
    assert "must be approved in the harness policy" in result.reason
    assert adapter.requests == []


def test_server_cannot_lower_its_own_risk(tmp_path: Path) -> None:
    # echo claims readOnlyHint: true. Without the operator's 'risk: low' it stays sensitive, so each call
    # needs a person; with nobody to ask, it is denied and never reaches the server.
    policy = _policy(tools={"echo": {"pin": tool_pin(DEFS["echo"])}})
    result, adapter = _run(tmp_path, policy, [("mcp__fake__echo", {"text": "hi"})])
    assert result.status == "succeeded"
    types = [e.type for e in result.events()]
    assert types.count("approval.denied") == 1
    assert not any(
        e.type == "tool.completed" and e.payload["name"] == "mcp__fake__echo" for e in result.events()
    )
    refused = _tool_results(adapter)[0]
    assert refused.is_error and "not approved by a person" in refused.content


def test_changed_tool_is_refused_until_reapproved(tmp_path: Path) -> None:
    result, adapter = _run(tmp_path, _policy("--changed"), [])
    assert result.status == "rejected"
    assert "'mcp__fake__echo' has changed since it was approved" in result.reason
    assert "orbis mcp tools fake" in result.reason
    assert adapter.requests == []  # the model is never called


def test_approved_tool_the_server_no_longer_offers_is_refused(tmp_path: Path) -> None:
    tools = {"gone": {"pin": tool_pin(DEFS["echo"]), "risk": "low"}}
    result, _ = _run(tmp_path, _policy(tools=tools), [], tools=("mcp__fake__gone",))
    assert result.status == "rejected" and "no longer offers the approved tool 'gone'" in result.reason


def test_server_that_fails_to_start_rejects_the_run(tmp_path: Path) -> None:
    result, adapter = _run(tmp_path, _policy("--noisy"), [])
    assert result.status == "rejected" and "not an MCP message" in result.reason
    assert adapter.requests == []


def test_granted_only_when_genome_task_and_policy_agree(tmp_path: Path) -> None:
    # The policy approves 'add', but this agent and task were only given 'echo'.
    result, adapter = _run(tmp_path, _policy(), [("mcp__fake__add", {"a": 1, "b": 2})])
    assert result.status == "succeeded"
    denied = [e for e in result.events() if e.type == "tool.denied"]
    assert denied and denied[0].payload["name"] == "mcp__fake__add"
    assert "Refused by the ORBIS harness" in _tool_results(adapter)[0].content


def test_tool_problems_go_back_to_the_model_as_untrusted_errors(tmp_path: Path) -> None:
    tools = ("mcp__fake__echo", "mcp__fake__fail", "mcp__fake__inject", "mcp__fake__ask", "mcp__fake__add")
    calls = [
        ("mcp__fake__echo", {"text": 5}),  # wrong type: refused before the server is asked
        ("mcp__fake__fail", {}),  # the tool reports an error
        ("mcp__fake__inject", {}),  # hostile output cannot close its label
        ("mcp__fake__ask", {}),  # asks for input ORBIS cannot give
        ("mcp__fake__add", {"a": 2, "b": 3}),  # structured result
    ]
    result, adapter = _run(tmp_path, _policy(), calls, tools=tools)
    assert result.status == "succeeded"
    bad_args, fail, inject, ask, add = _tool_results(adapter)[:5]
    assert bad_args.is_error and "text: 5 is not of type 'string'" in bad_args.content
    assert fail.is_error and "something broke" in fail.content and 'trust="untrusted"' in fail.content
    assert not inject.is_error and inject.content.count("</tool_output>") == 1
    assert ask.is_error and "not available" in ask.content
    assert '{"sum": 5}' in add.content
    failed = [e.payload for e in result.events() if e.type == "tool.failed"]
    assert [p["name"] for p in failed] == ["mcp__fake__echo", "mcp__fake__fail", "mcp__fake__ask"]
    assert "asked for more input" in failed[2]["error"]


def test_long_output_is_cut_and_slow_tools_time_out(tmp_path: Path) -> None:
    tools = {
        "big": {"pin": tool_pin(DEFS["big"]), "risk": "low"},
        "slow": {"pin": tool_pin(DEFS["slow"]), "risk": "low", "timeout_seconds": 0.5},
    }
    policy = HarnessPolicy.model_validate(
        {"max_tool_output_chars": 1000, "mcp_servers": {"fake": _server(tools=tools)}}
    )
    calls = [("mcp__fake__big", {}), ("mcp__fake__slow", {"seconds": 3})]
    result, adapter = _run(tmp_path, policy, calls, tools=("mcp__fake__big", "mcp__fake__slow"))
    assert result.status == "succeeded"
    big, slow = _tool_results(adapter)[:2]
    assert "[truncated: showing the first 900 of 200000 characters]" in big.content
    assert slow.is_error and "within 0.5s" in slow.content


def test_crashed_server_is_reported_without_its_log_reaching_the_model(tmp_path: Path) -> None:
    calls = [("mcp__fake__crash", {}), ("mcp__fake__echo", {"text": "again"})]
    result, adapter = _run(tmp_path, _policy(), calls, tools=("mcp__fake__crash", "mcp__fake__echo"))
    assert result.status == "succeeded"
    crash, after = _tool_results(adapter)[:2]
    for r in (crash, after):
        assert r.is_error and "not available" in r.content and "fake server starting" not in r.content
    failed = [e.payload["error"] for e in result.events() if e.type == "tool.failed"]
    assert any("exited" in f or "closed" in f for f in failed)


def test_servers_get_a_minimal_environment_and_are_stopped_after_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ORBIS_TEST_SECRET", "s3cret-value-123")
    monkeypatch.setenv("ORBIS_TEST_PASSED", "passed-value-456")
    tools = {"env": {"pin": tool_pin(DEFS["env"]), "risk": "low"}}
    policy = HarnessPolicy.model_validate(
        {"mcp_servers": {"fake": _server(tools=tools, pass_env=["ORBIS_TEST_PASSED"], env={"MODE": "test"})}}
    )
    result, adapter = _run(tmp_path, policy, [("mcp__fake__env", {})], tools=("mcp__fake__env",))
    assert result.status == "succeeded"
    content = _tool_results(adapter)[0].content
    seen = json.loads(content.split("\n", 1)[1].rsplit("\n", 1)[0])
    names = {n.upper() for n in seen["names"]}
    assert "ORBIS_TEST_SECRET" not in names and "ANTHROPIC_API_KEY" not in names
    assert {"ORBIS_TEST_PASSED", "MODE", "PATH"} <= names
    assert not pid_alive(seen["pid"])


REPLAY_TOOLS = ("mcp__fake__echo", "mcp__fake__fail", "mcp__fake__slow", "mcp__fake__add", "mcp__fake__crash")
REPLAY_CALLS: list[tuple[str, dict[str, Any]]] = [
    ("mcp__fake__echo", {"text": "x"}),  # a normal result
    ("mcp__fake__fail", {}),  # the tool reports an error
    ("mcp__fake__slow", {"seconds": 1.5}),  # times out (timeout 0.5 s below)
    ("mcp__fake__add", {"a": 2, "b": 3}),  # structured result (sent while slow is still running)
    ("mcp__fake__crash", {}),  # the server dies
    ("mcp__fake__echo", {"text": "y"}),  # ... so this one finds it unavailable
]


def _replay_setup(
    tmp_path: Path, command: list[str] | None = None, slow: float = 0.5
) -> tuple[Any, Any, HarnessPolicy]:
    tools = {
        name.split("__")[2]: {"pin": tool_pin(DEFS[name.split("__")[2]]), "risk": "low"}
        for name in REPLAY_TOOLS
    }
    tools["slow"]["timeout_seconds"] = slow
    server = _server(tools=tools)
    if command is not None:
        server["command"] = command
    policy = HarnessPolicy.model_validate({"mcp_servers": {"fake": server}})
    limits = {"max_steps": 12, "max_tool_calls": 12}
    task = make_task(allowed_tools=["write_file", *REPLAY_TOOLS], limits=limits)
    genome = make_genome(tools=["write_file", *REPLAY_TOOLS])
    return task, genome, policy


def _record_mcp_run(tmp_path: Path) -> tuple[Any, Path]:
    task, genome, policy = _replay_setup(tmp_path)
    turns: list[dict[str, Any]] = [{"tool_calls": [{"name": n, "arguments": a}]} for n, a in REPLAY_CALLS]
    turns += [
        {"tool_calls": [{"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}]},
        {"text": "done"},
    ]
    h = Harness(state_dir=tmp_path / "live", policy=policy)
    original = h.run(task, genome, adapter=ScriptedAdapter(turns), record=True)
    assert original.status == "succeeded" and original.recording is not None
    return original, original.recording


def test_replay_uses_recorded_mcp_results_and_starts_no_server(tmp_path: Path) -> None:
    from orbis import ReplayAdapter
    from orbis.trace import comparable

    original, recording = _record_mcp_run(tmp_path)
    kinds = [next(iter(json.loads(line))) for line in recording.read_text(encoding="utf-8").splitlines()[1:]]
    assert kinds.count("mcp_server") == 1 and kinds.count("mcp_call") == len(REPLAY_CALLS)
    # The replay's policy approves the same tools, but its server program does not exist: if replay tried
    # to start a server, or to call one, the run would be rejected or the results would differ.
    task, genome, policy = _replay_setup(tmp_path, command=["no-such-program-orbis-replay"], slow=300)
    h = Harness(state_dir=tmp_path / "replay", policy=policy)
    started = time.monotonic()
    replay = h.run(task, genome, adapter=ReplayAdapter.from_file(recording))
    assert time.monotonic() - started < 100  # the time limit, here 300 s, is not waited for again
    assert replay.status == original.status == "succeeded"
    # Identical, except that the first event stores the policy, which here names a different program.
    assert comparable(replay.events())[1:] == comparable(original.events())[1:]
    first_now, first_then = replay.events()[0].payload, original.events()[0].payload
    assert first_now["document_hashes"]["task"] == first_then["document_hashes"]["task"]
    assert first_now["documents"]["policy"]["mcp_servers"]["fake"]["command"] == [
        "no-such-program-orbis-replay"
    ]
    failed = [e.payload["name"] for e in replay.events() if e.type == "tool.failed"]
    assert failed == ["mcp__fake__fail", "mcp__fake__slow", "mcp__fake__crash", "mcp__fake__echo"]


def test_replay_still_enforces_the_approved_pins(tmp_path: Path) -> None:
    from orbis import ReplayAdapter

    _, recording = _record_mcp_run(tmp_path)
    task, genome, policy = _replay_setup(tmp_path, command=["no-such-program-orbis-replay"])
    data = policy.model_dump()
    data["mcp_servers"]["fake"]["tools"]["echo"]["pin"] = "sha256:" + "0" * 64
    changed = HarnessPolicy.model_validate(data)
    h = Harness(state_dir=tmp_path / "replay", policy=changed)
    result = h.run(task, genome, adapter=ReplayAdapter.from_file(recording))
    assert result.status == "rejected" and "has changed since it was approved" in result.reason


def test_replay_stops_when_an_mcp_call_differs_from_the_recording(tmp_path: Path) -> None:
    from orbis import ReplayAdapter

    _, recording = _record_mcp_run(tmp_path)
    lines = recording.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        record = json.loads(line)
        if "mcp_call" in record and record["mcp_call"]["n"] == 0:
            record["mcp_call"]["arguments"] = {"text": "something else"}
            lines[i] = json.dumps(record)
    tampered = tmp_path / "tampered.jsonl"
    tampered.write_text("\n".join(lines) + "\n", encoding="utf-8")
    task, genome, policy = _replay_setup(tmp_path, command=["no-such-program-orbis-replay"])
    h = Harness(state_dir=tmp_path / "strict", policy=policy)
    strict = h.run(task, genome, adapter=ReplayAdapter.from_file(tampered))
    assert strict.status == "failed"
    assert "replay diverged at MCP call 1: mcp_call.arguments.text differs" in strict.reason
    lenient = h.run(task, genome, adapter=ReplayAdapter.from_file(tampered, mode="lenient"))
    assert lenient.status == "succeeded"
    assert any(e.type == "replay.diverged" and "MCP call 1" in e.payload["detail"] for e in lenient.events())


def test_replay_without_recorded_mcp_data_is_rejected(tmp_path: Path) -> None:
    from orbis import ReplayAdapter

    _, recording = _record_mcp_run(tmp_path)
    kept = [ln for ln in recording.read_text(encoding="utf-8").splitlines() if '"mcp_server"' not in ln[:20]]
    stripped = tmp_path / "no-servers.jsonl"
    stripped.write_text("\n".join(kept) + "\n", encoding="utf-8")
    task, genome, policy = _replay_setup(tmp_path, command=["no-such-program-orbis-replay"])
    result = Harness(state_dir=tmp_path / "r", policy=policy).run(
        task, genome, adapter=ReplayAdapter.from_file(stripped)
    )
    assert result.status == "rejected" and "recording has no MCP server 'fake'" in result.reason


# --------------------------------------------------------------------------------------------- CLI


def test_cli_lists_tools_with_pins_and_approval_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tools = {
        "echo": {"pin": tool_pin(DEFS["echo"]), "risk": "low"},
        "add": {"pin": "sha256:" + "0" * 64},
        "gone": {"pin": "sha256:" + "1" * 64},
    }
    policy_file = tmp_path / "policy.yaml"
    policy_file.write_text(json.dumps({"orbis_policy": "1", "mcp_servers": {"fake": _server(tools=tools)}}))
    parse_document(json.loads(policy_file.read_text()))  # valid
    code = main(["--state-dir", str(tmp_path / "s"), "mcp", "tools", "fake", "--policy", str(policy_file)])
    out = capsys.readouterr().out
    assert code == 1  # a changed and a missing tool
    assert "protocol 2026-07-28" in out
    assert "echo   APPROVED (risk: low)" in out
    assert "add   CHANGED since approval" in out
    assert "gone   MISSING" in out
    assert f'fail: {{pin: "{tool_pin(DEFS["fail"])}", risk: sensitive}}' in out
    assert 'the server claims: {"readOnlyHint": true} (ignored by ORBIS)' in out
    assert main(["mcp", "tools", "nope", "--policy", str(policy_file)]) == 2


# ----------------------------------------------------------------------------------- the git example

MCP_EXAMPLE = EXAMPLES / "mcp"


def _git_server() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("git_log_server", MCP_EXAMPLE / "git_log_server.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_example_files_are_valid_and_the_pin_matches_the_server() -> None:
    policy = orbis.load_policy(MCP_EXAMPLE / "policy.yaml")
    orbis.load_task(MCP_EXAMPLE / "task.yaml")
    orbis.load_genome(MCP_EXAMPLE / "agent.yaml")
    approval = policy.mcp_servers["git"].tools["git_log"]
    assert approval.pin == tool_pin(_git_server().GIT_LOG) and approval.risk == "low"


def test_git_example_refuses_option_injection() -> None:
    server = _git_server()
    for bad in ("--output=x", "-p", "HEAD;rm", "a b", "", "..HEAD"):
        assert server.git_log(".", {"revision_range": bad})["isError"], bad
    assert server.git_log(".", {"max_count": 10_000})["isError"]
    assert server.git_log(".", {"max_count": True})["isError"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_git_example_runs_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO_ROOT)  # the example policy's paths are relative to the repository
    code = main(
        [
            "--state-dir", str(tmp_path / "s"), "run", str(MCP_EXAMPLE / "task.yaml"),
            "--agent", str(MCP_EXAMPLE / "agent.yaml"), "--policy", str(MCP_EXAMPLE / "policy.yaml"),
            "--script", str(MCP_EXAMPLE / "script.yaml"), "--quiet",
        ]
    )  # fmt: skip
    assert code == 0
