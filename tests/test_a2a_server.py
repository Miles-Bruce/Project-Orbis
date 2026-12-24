"""ORBIS as an A2A agent (M6): who gets in, what they can reach, and that the answers follow A2A 1.0.
Everything runs on 127.0.0.1 with scripted models."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from orbis import local_http
from orbis.a2a_server import A2AService, build_server
from orbis.contracts import HarnessPolicy
from orbis.errors import ContractError
from orbis.local_http import LocalServer, Tokens
from orbis.serve import TaskService
from orbis.store import Store
from orbis.trace import render

from .conftest import EXAMPLES

AGENT = str(EXAMPLES / "hello-file" / "agent.yaml")
SCRIPT = EXAMPLES / "hello-file" / "script.yaml"
HELLO = yaml.safe_load((EXAMPLES / "hello-file" / "task.yaml").read_text(encoding="utf-8"))
CARD = "/.well-known/agent-card.json"
A, B = secrets.token_urlsafe(32), secrets.token_urlsafe(32)


def _policy(**first: Any) -> HarnessPolicy:
    callers = {
        "ann": {"token_env": "T_ANN", "agents": {"writer": AGENT}, **first},
        "bob": {"token_env": "T_BOB", "agents": {"scribe": AGENT}},
    }
    return HarnessPolicy.model_validate({"orbis_policy": "1", "a2a_server": {"callers": callers}})


class Server:
    def __init__(self, http_server: LocalServer, service: A2AService, state: Path) -> None:
        self.http, self.service, self.state = http_server, service, state

    def request(
        self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None
    ) -> tuple[int, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", self.http.port, timeout=30)
        try:
            conn.request(method, path, body, headers or {})
            answer = conn.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            conn.close()

    def rpc(self, method: str, params: Any, token: str = A, **headers: str) -> dict[str, Any]:
        body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": method, "params": params}).encode()
        sent = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "A2A-Version": "1.0"}
        status, answer = self.request("POST", "/a2a", body, {**sent, **headers})
        assert (status, answer["id"]) == (200, 7), answer
        return answer

    def raw(self, data: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.http.port), timeout=30) as s:
            s.sendall(data)
            got = b""
            with contextlib.suppress(ConnectionError):
                while chunk := s.recv(65536):
                    got += chunk
            return got


Start = Callable[..., Server]


@pytest.fixture
def start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Start]:
    monkeypatch.setenv("T_ANN", A)
    monkeypatch.setenv("T_BOB", B)
    servers: list[Server] = []

    def go(policy: HarnessPolicy | None = None) -> Server:
        state = tmp_path / "state"
        server, service = build_server(policy or _policy(), tmp_path, state, SCRIPT, port=0)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        servers.append(Server(server, service, state))
        return servers[-1]

    yield go
    for s in servers:
        s.http.shutdown()
        s.http.server_close()
        s.service.close()


def _message(agent: str = "writer", task: Any = None, message_id: str = "m1", **more: Any) -> dict[str, Any]:
    data = {"agent": agent, "task": HELLO if task is None else task}
    return {"message": {"messageId": message_id, "role": "ROLE_USER", "parts": [{"data": data}], **more}}


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Runs wait for this before they start."""
    go, real = threading.Event(), TaskService.execute

    def wait(self: TaskService, *args: Any) -> Any:
        assert go.wait(20)
        return real(self, *args)

    monkeypatch.setattr(TaskService, "execute", wait)
    return go


# ------------------------------------------------------------------------------------ the whole way


def test_a_separate_program_finds_the_agent_and_gets_a_checked_result(tmp_path: Path) -> None:
    folder = EXAMPLES / "a2a-server"
    env = {**os.environ, "ORBIS_A2A_EXAMPLE_TOKEN": A, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    command = [sys.executable, "-m", "orbis", "--state-dir", str(tmp_path / "state"), "a2a", "serve"]
    command += ["--policy", str(folder / "policy.yaml"), "--script", str(SCRIPT), "--port", "0"]
    server = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        assert server.stdout is not None
        first = server.stdout.readline()
        found = re.search(r"127\.0\.0\.1:\d+", first)
        assert found, first + server.stdout.read()
        client = [sys.executable, "-I", str(folder / "client.py"), found[0], str(folder / "task.json")]
        done = subprocess.run(client, capture_output=True, text=True, env=env, timeout=60, encoding="utf-8")
    finally:
        server.kill()
        server.communicate()
    assert done.returncode == 0, done.stderr
    assert "found ORBIS, which offers: writer" in done.stdout
    assert "TASK_STATE_COMPLETED" in done.stdout
    assert f"--- {HELLO['deliverables'][0]}" in done.stdout
    with Store(tmp_path / "state") as store:
        run = store.list_runs()[0]
        text = render(run, store.events(run.run_id))
    assert "via a2a_server from example-client; verifiers written by the caller" in text
    assert A not in (tmp_path / "state" / "orbis.db").read_bytes().decode("latin-1")


def test_the_card_has_what_a2a_requires_and_only_the_callers_agents(start: Start) -> None:
    server = start()
    status, card = server.request("GET", CARD, headers={"Authorization": f"Bearer {A}"})
    assert status == 200
    required = (
        "name description supportedInterfaces version capabilities defaultInputModes defaultOutputModes"
    )
    assert set(required.split()) <= set(card)
    interface = card["supportedInterfaces"][0]
    assert interface == {
        "url": f"http://127.0.0.1:{server.http.port}/a2a",
        "protocolBinding": "JSONRPC",
        "protocolVersion": "1.0",
    }
    assert [s["id"] for s in card["skills"]] == ["writer"]  # not bob's "scribe"
    assert all({"id", "name", "description", "tags"} <= set(s) for s in card["skills"])


def test_a_task_comes_back_with_state_report_and_files(start: Start) -> None:
    server = start()
    task = server.rpc("SendMessage", _message(contextId="c1"))["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert task["contextId"] == "c1"
    assert "the caller's own checks passed" in task["status"]["message"]["parts"][0]["text"]
    assert task["artifacts"][0]["name"] == HELLO["deliverables"][0]
    assert task["artifacts"][0]["parts"][0]["text"]
    assert server.rpc("GetTask", {"id": task["id"]})["result"] == task
    listed = server.rpc("ListTasks", {})["result"]
    assert (listed["totalSize"], listed["nextPageToken"], listed["pageSize"]) == (1, "", 50)
    assert "artifacts" not in listed["tasks"][0]
    assert server.rpc("ListTasks", {"contextId": "other"})["result"]["tasks"] == []


# ----------------------------------------------------------------------------------- who gets in


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 401),
        ({"Authorization": "Bearer "}, 401),
        ({"Authorization": f"Bearer {A[:-1]}"}, 401),
        ({"Authorization": f"Bearer {A}x"}, 401),
        ({"Authorization": f"Basic {A}"}, 401),
        ({"Authorization": A}, 401),
        ({"Authorization": "Bearer \xe9\xff"}, 401),
        ({"Authorization": f"Bearer {A}", "Origin": "http://evil.example"}, 403),
        ({"Authorization": f"Bearer {A}", "Origin": "null"}, 403),
        ({"Authorization": f"Bearer {A}", "Origin": ""}, 403),
        ({"Authorization": f"Bearer {A}", "Host": "evil.example"}, 403),
        ({"Authorization": f"Bearer {A}", "Host": "127.0.0.1"}, 403),
        ({"Authorization": f"Bearer {A}", "Host": ""}, 403),
    ],
)
@pytest.mark.parametrize("path", [CARD, "/a2a", "/nothing-here"])
def test_nobody_gets_in_without_a_token_or_from_a_web_page(
    start: Start, headers: dict[str, str], status: int, path: str
) -> None:
    server = start()
    method, body = ("POST", b"{}") if path == "/a2a" else ("GET", None)
    got, answer = server.request(method, path, body, headers)
    assert got == status
    assert set(answer) == {"error"}
    assert A not in json.dumps(answer)
    assert not server.service.callers["ann"].tasks


def test_a_refused_caller_always_learns_why(start: Start) -> None:
    """Even when it sent a large body that was never read (Windows used to reset the connection)."""
    server = start()
    for _ in range(20):
        assert server.request("POST", "/a2a", b"x" * 300_000, {"Origin": "http://evil.example"})[0] == 403


def test_a_header_sent_twice_is_refused(start: Start) -> None:
    server = start()
    host = f"Host: 127.0.0.1:{server.http.port}\r\n"
    line = f"Authorization: Bearer {A}\r\n"
    for lines in (host + host + line, host + line + line, host + line + "Content-Length: 1\r\n" * 2):
        assert b" 400 " in server.raw(f"GET {CARD} HTTP/1.1\r\n{lines}\r\n".encode()).split(b"\r\n")[0]


def test_the_server_listens_on_this_computer_only(start: Start) -> None:
    server = start()
    assert server.http.socket.getsockname()[0] == "127.0.0.1"
    for field in ("host", "address", "bind"):
        data = {"callers": {"a": {"token_env": "T", "agents": {"w": AGENT}}}, field: "0.0.0.0"}
        with pytest.raises(ValueError, match=field):
            HarnessPolicy.model_validate({"orbis_policy": "1", "a2a_server": data})


def test_a_second_server_cannot_take_the_same_port(start: Start, tmp_path: Path) -> None:
    server = start()
    with pytest.raises(ContractError, match="cannot listen"):
        LocalServer(server.http.port, Tokens({"x": A}), server.service)


def test_it_does_not_start_without_settings_or_good_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def build(policy: HarnessPolicy) -> None:
        build_server(policy, tmp_path, tmp_path / "state", SCRIPT, port=0)

    with pytest.raises(ContractError, match="no a2a_server section"):
        build(HarnessPolicy())
    monkeypatch.setenv("T_ANN", A)
    monkeypatch.delenv("T_BOB", raising=False)
    with pytest.raises(ContractError, match=r"T_BOB \(for bob\)"):
        build(_policy())
    for bad, why in (("short", "at least 32"), (A[:20] + " " + A[20:], "without spaces"), (A, "same token")):
        monkeypatch.setenv("T_BOB", bad)
        with pytest.raises(ContractError, match=why) as failed:
            build(_policy())
        assert bad not in str(failed.value).replace("shorter", "")
    with pytest.raises(ValueError, match="its own token_env"):
        _policy(token_env="T_BOB")


def test_tokens_are_redacted_like_other_secrets() -> None:
    assert {"T_ANN", "T_BOB"} <= set(_policy().secret_names())


# -------------------------------------------------------------------------- broken and huge requests


def test_size_and_framing_limits(start: Start) -> None:
    server = start()
    head = f"POST /a2a HTTP/1.1\r\nHost: localhost:{server.http.port}\r\nAuthorization: Bearer {A}\r\n"
    for line, status in (
        (f"Content-Length: {local_http.MAX_BODY_BYTES + 1}", 413),
        ("Content-Length: " + "9" * 5000, 413),
        ("Content-Length: -1", 400),
        ("Content-Length: 1_0", 400),
        ("Transfer-Encoding: chunked", 411),
    ):
        first = server.raw(f"{head}{line}\r\n\r\n".encode()).split(b"\r\n")[0]
        assert f" {status} ".encode() in first, (line[:40], first)
    answer = server.raw(b"<script>nonsense\r\n\r\n")
    assert b"script" not in answer  # what was sent is not repeated


def test_a_slow_caller_is_cut_off(start: Start, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_http, "REQUEST_SECONDS", 0.4)
    server = start()
    begun = time.monotonic()
    with socket.create_connection(("127.0.0.1", server.http.port), timeout=10) as s:
        with contextlib.suppress(OSError):
            while time.monotonic() - begun < 60:  # one byte now and then, for ever
                s.sendall(b"G")
                time.sleep(0.05)
        assert time.monotonic() - begun < 60


def test_too_many_connections_are_dropped_and_the_server_recovers(
    start: Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = start()
    address = ("127.0.0.1", server.http.port)
    idle = [socket.create_connection(address, timeout=10) for _ in range(local_http.MAX_CONNECTIONS)]
    try:
        time.sleep(0.3)
        assert server.raw(b"GET / HTTP/1.1\r\n\r\n") == b""
    finally:
        for s in idle:
            s.close()
    for _ in range(100):
        with contextlib.suppress(OSError, http.client.HTTPException):
            if server.request("GET", CARD, headers={"Authorization": f"Bearer {A}"})[0] == 200:
                return
        time.sleep(0.05)
    raise AssertionError("the server did not recover")


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"", -32700),
        (b"\xff\xfe", -32700),
        (b"[" * 100_000, -32700),
        (b'{"jsonrpc":"2.0","id":7,"id":8,"method":"GetTask"}', -32700),
        (b'{"jsonrpc":"2.0","id":7,"method":"GetTask","params":{"x":NaN}}', -32700),
        (b"[]", -32600),
        (b'{"id":7,"method":"GetTask"}', -32600),
        (b'{"jsonrpc":"2.0","method":"GetTask"}', -32600),
        (b'{"jsonrpc":"2.0","id":7,"method":"GetTask","params":[]}', -32602),
        (b'{"jsonrpc":"2.0","id":7,"method":"\\ud800"}', -32601),
    ],
)
def test_broken_messages_get_standard_errors(start: Start, body: bytes, code: int) -> None:
    headers = {"Authorization": f"Bearer {A}", "Content-Type": "application/json", "A2A-Version": "1.0"}
    status, answer = start().request("POST", "/a2a", body, headers)
    assert (status, answer["error"]["code"]) == (200, code)


@pytest.mark.parametrize("version", ["", "0.3", "2.0", "1.0.1"])
def test_other_protocol_versions_are_refused(start: Start, version: str) -> None:
    error = start().rpc("ListTasks", {}, **{"A2A-Version": version})["error"]
    assert error["code"] == -32009
    assert error["data"][0]["reason"] == "VERSION_NOT_SUPPORTED"


# ----------------------------------------------------------------------------------- what they reach


def test_a_caller_cannot_see_or_cancel_anothers_task(start: Start) -> None:
    server = start()
    task = server.rpc("SendMessage", _message())["result"]["task"]
    for method in ("GetTask", "CancelTask"):
        theirs = server.rpc(method, {"id": task["id"]}, B)["error"]
        nothing = server.rpc(method, {"id": "0" * 32}, B)["error"]
        assert theirs == nothing
        assert theirs["code"] == -32001
    message = _message("scribe", taskId=task["id"])
    assert server.rpc("SendMessage", message, B)["error"]["code"] == -32001
    assert server.rpc("ListTasks", {}, B)["result"]["totalSize"] == 0


def test_a_caller_cannot_use_anothers_agent_or_more_than_the_policy_gives(start: Start) -> None:
    server = start(_policy(max_total_cost_usd=0.01))
    for agent, task, why in (
        ("scribe", None, "agent must be one of"),
        (
            "writer",
            {**HELLO, "project": {"root": "anything"}, "write_paths": ["src/"]},
            "not available to callers",
        ),
        ("writer", {**HELLO, "surprise": 1}, "surprise"),
        ("writer", "please write a file", "must be an ORBIS Task Contract"),
    ):
        error = server.rpc("SendMessage", _message(agent, task))["error"]
        assert error["code"] == -32602
        assert why in error["message"]
    greedy = {**HELLO, "limits": {"max_cost_usd": 0.02}}
    assert "is more than what is left" in server.rpc("SendMessage", _message(task=greedy))["error"]["message"]
    wants_memory = {
        **HELLO,
        "limits": {"max_cost_usd": 0.01},
        "tools": [*HELLO.get("tools", []), "memory_read"],
    }
    answer = server.rpc("SendMessage", _message(task=wants_memory))
    assert "error" in answer or answer["result"]["task"]["status"]["state"] == "TASK_STATE_REJECTED"


def test_runs_are_limited_for_each_caller(start: Start) -> None:
    server = start(_policy(max_runs=1))
    assert "result" in server.rpc("SendMessage", _message())
    assert "used its 1 runs" in server.rpc("SendMessage", _message(message_id="m2"))["error"]["message"]
    assert "result" in server.rpc("SendMessage", _message("scribe"), B)


def test_the_same_message_twice_runs_once(start: Start) -> None:
    server = start()
    first = server.rpc("SendMessage", _message())["result"]
    assert server.rpc("SendMessage", _message())["result"] == first
    other = server.rpc("SendMessage", _message(contextId="changed"))["error"]
    assert "already used" in other["message"]
    with Store(server.state) as store:
        assert len(store.list_runs()) == 1


def test_free_text_links_and_push_are_refused(start: Start) -> None:
    server = start()
    for part in ({"text": "write a file"}, {"url": "http://169.254.169.254/"}, {"raw": "aGk="}):
        params = {"message": {"messageId": "m", "role": "ROLE_USER", "parts": [part]}}
        assert server.rpc("SendMessage", params)["error"]["code"] == -32005
    push = {**_message(), "configuration": {"taskPushNotificationConfig": {"url": "http://127.0.0.1/"}}}
    assert server.rpc("SendMessage", push)["error"]["code"] == -32003
    assert server.rpc("CreateTaskPushNotificationConfig", {})["error"]["code"] == -32003
    for method in ("SendStreamingMessage", "SubscribeToTask", "GetExtendedAgentCard"):
        assert server.rpc(method, {})["error"]["code"] == -32004


# ---------------------------------------------------------------------------- one at a time, cancel


def test_one_task_at_a_time_and_cancel(start: Start, held: threading.Event) -> None:
    server = start()
    at_once = {**_message(), "configuration": {"returnImmediately": True}}
    task = server.rpc("SendMessage", at_once)["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_WORKING"
    busy = server.rpc("SendMessage", _message("scribe"), B)["error"]
    assert busy["code"] == -32000
    assert "ann" not in json.dumps(busy)
    threading.Timer(0.2, held.set).start()
    assert server.rpc("CancelTask", {"id": task["id"]})["result"]["status"]["state"] in (
        "TASK_STATE_CANCELED",
        "TASK_STATE_WORKING",  # still on its way to the next step
    )
    server.service.callers["ann"].tasks[task["id"]].done.wait(20)
    ended = server.rpc("GetTask", {"id": task["id"]})["result"]
    assert ended["status"]["state"] == "TASK_STATE_CANCELED"
    assert server.rpc("CancelTask", {"id": task["id"]})["result"] == ended  # again: no harm
    assert "result" in server.rpc("SendMessage", _message("scribe"), B)


def test_a_finished_task_cannot_be_cancelled(start: Start) -> None:
    server = start()
    task = server.rpc("SendMessage", _message())["result"]["task"]
    assert server.rpc("CancelTask", {"id": task["id"]})["error"]["code"] == -32002


def test_an_error_inside_says_nothing_about_the_inside(start: Start, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any) -> Any:
        raise RuntimeError("C:/Users/someone/private")

    monkeypatch.setattr(TaskService, "execute", broken)
    server = start()
    task = server.rpc("SendMessage", _message())["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert "private" not in json.dumps(task)
    assert server.service._running is None
