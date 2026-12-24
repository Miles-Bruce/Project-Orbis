"""ORBIS as an MCP server, the protocol side (M2.5 step 1): driven in-process through pipes, with a stand-in
for the tool. The real tool, run_task_contract, is tested in test_serve.py."""

from __future__ import annotations

import json
import os
import queue
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from orbis.mcp import MAX_MESSAGE_BYTES, MODERN_VERSION
from orbis.mcp_server import (
    CLIENT_INFO_KEY,
    SUPPORTED_VERSIONS,
    VERSION_KEY,
    McpServerSession,
    client_label,
    tool_result,
)

TOOL = {"name": "run_task_contract", "description": "stand-in", "inputSchema": {"type": "object"}}


class FakeService:
    def __init__(self) -> None:
        self.gate = threading.Event()
        self.gate.set()
        self.calls: list[dict[str, Any]] = []
        self.saw_cancel = threading.Event()

    def definition(self) -> dict[str, Any]:
        return TOOL

    def call(
        self, arguments: Any, *, client: Any, progress: Any, cancelled: threading.Event
    ) -> dict[str, Any]:
        self.calls.append({"arguments": arguments, "client": client, "progress": progress is not None})
        if progress is not None:
            progress("step 1: asking the model")
            progress("finished: succeeded")
        while not self.gate.wait(0.01):
            if cancelled.is_set():
                self.saw_cancel.set()
                return tool_result("cancelled", is_error=True)
        return tool_result(f"ran with {arguments}", is_error=False)


class Peer:
    """A caller connected to an in-process session through two pipes."""

    def __init__(self, service: FakeService) -> None:
        in_r, self._in_w = os.pipe()
        out_r, out_w = os.pipe()
        self.writer = os.fdopen(self._in_w, "wb")
        self.session = McpServerSession(service, os.fdopen(out_w, "wb"))
        self.lines: queue.Queue[bytes] = queue.Queue()
        self._out = os.fdopen(out_r, "rb")
        self.server = threading.Thread(target=self.session.serve, args=(os.fdopen(in_r, "rb"),), daemon=True)
        self.server.start()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for line in self._out:
            self.lines.put(line)

    def send_raw(self, data: bytes) -> None:
        self.writer.write(data)
        self.writer.flush()

    def send(self, message: dict[str, Any]) -> None:
        self.send_raw(json.dumps(message).encode() + b"\n")

    def recv(self, timeout: float = 10.0) -> dict[str, Any]:
        message = json.loads(self.lines.get(timeout=timeout))
        assert message["jsonrpc"] == "2.0"  # only protocol messages ever come out
        return message

    def request(self, rid: Any, method: str, params: dict[str, Any] | None = None, **kw: Any) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}, **kw})

    def close(self) -> None:
        self.writer.close()
        self.server.join(10)


def _modern(**extra: Any) -> dict[str, Any]:
    return {
        "_meta": {VERSION_KEY: MODERN_VERSION, CLIENT_INFO_KEY: {"name": "tester", "version": "1"}, **extra}
    }


@pytest.fixture
def service() -> FakeService:
    return FakeService()


@pytest.fixture
def peer(service: FakeService) -> Iterator[Peer]:
    p = Peer(service)
    yield p
    service.gate.set()
    if not p.writer.closed:
        p.close()


def test_modern_discovery_and_tool_list(peer: Peer) -> None:
    peer.request(1, "server/discover", _modern())
    found = peer.recv()["result"]
    assert MODERN_VERSION in found["supportedVersions"]
    assert found["serverInfo"]["name"] == "orbis"
    assert "tools" in found["capabilities"]
    peer.request(2, "tools/list", _modern())
    listed = peer.recv()
    assert listed["id"] == 2
    assert listed["result"] == {"tools": [TOOL], "resultType": "complete"}


@pytest.mark.parametrize(("asked", "answered"), [("2025-11-25", "2025-11-25"), ("2025-06-18", "2025-06-18"),
                                                  ("1999-01-01", "2025-11-25")])  # fmt: skip
def test_older_clients_use_the_initialize_handshake(peer: Peer, asked: str, answered: str) -> None:
    peer.request(
        1, "initialize", {"protocolVersion": asked, "capabilities": {}, "clientInfo": {"name": "old"}}
    )
    result = peer.recv()["result"]
    assert result["protocolVersion"] == answered
    assert result["serverInfo"]["name"] == "orbis"
    peer.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    peer.request(2, "tools/list")
    assert peer.recv()["result"] == {"tools": [TOOL]}  # no 2026 fields for an older client
    assert peer.session.client == {"name": "old", "verified": False}


def test_an_unsupported_modern_version_gets_a_clear_error(peer: Peer) -> None:
    peer.request(1, "tools/list", {"_meta": {VERSION_KEY: "2099-01-01"}})
    error = peer.recv()["error"]
    assert error["code"] == -32022
    assert error["data"]["supported"] == list(SUPPORTED_VERSIONS)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"this is not json\n", -32700),
        (b"\xff\xfe\n", -32700),
        (b"[1, 2]\n", -32600),
        (b'{"id": 1, "method": "ping"}\n', -32600),
        (b'{"jsonrpc": "2.0", "id": true, "method": "ping"}\n', -32600),
        (b'{"jsonrpc": "2.0", "id": 1, "method": "resources/list"}\n', -32601),
        (b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]}\n', -32602),
        (b'{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "rm_rf"}}\n', -32602),
    ],
)
def test_bad_messages_get_standard_errors_and_the_session_carries_on(
    peer: Peer, raw: bytes, code: int
) -> None:
    peer.send_raw(raw)
    assert peer.recv()["error"]["code"] == code
    peer.request(9, "ping")
    assert peer.recv() == {"jsonrpc": "2.0", "id": 9, "result": {}}


def test_half_a_character_in_an_id_does_not_end_the_session(peer: Peer) -> None:
    peer.send_raw(b'{"jsonrpc": "2.0", "id": "\\ud800", "method": "ping"}\n')
    assert peer.recv() == {"jsonrpc": "2.0", "id": "\ud800", "result": {}}
    peer.request(9, "ping")
    assert peer.recv()["id"] == 9


def test_an_over_long_message_is_refused_and_skipped(peer: Peer) -> None:
    peer.send_raw(
        b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "pad": "' + b"x" * MAX_MESSAGE_BYTES + b'"}\n'
    )
    error = peer.recv(30)["error"]
    assert error["code"] == -32600 and "larger than" in error["message"]
    peer.request(2, "ping")
    assert peer.recv()["id"] == 2


def test_a_tool_call_returns_the_service_result_with_the_callers_unverified_name(
    peer: Peer, service: FakeService
) -> None:
    peer.request(1, "tools/call", {"name": "run_task_contract", "arguments": {"a": 1}, **_modern()})
    reply = peer.recv()
    assert reply["id"] == 1
    assert reply["result"]["isError"] is False and reply["result"]["resultType"] == "complete"
    assert service.calls[0]["client"] == {"name": "tester", "version": "1", "verified": False}
    assert service.calls[0]["progress"] is False  # no token, no progress updates


def test_progress_updates_are_sent_when_asked_for(peer: Peer) -> None:
    peer.request(
        1, "tools/call", {"name": "run_task_contract", "arguments": {}, **_modern(progressToken="p1")}
    )
    first, second, reply = peer.recv(), peer.recv(), peer.recv()
    assert first["method"] == "notifications/progress"
    assert first["params"] == {"progressToken": "p1", "progress": 1, "message": "step 1: asking the model"}
    assert second["params"]["progress"] == 2
    assert reply["id"] == 1


def test_a_second_call_while_one_runs_is_refused_not_queued(peer: Peer, service: FakeService) -> None:
    service.gate.clear()
    peer.request(1, "tools/call", {"name": "run_task_contract", "arguments": {}})
    peer.request(2, "tools/call", {"name": "run_task_contract", "arguments": {}})
    busy = peer.recv()
    assert busy["id"] == 2 and busy["result"]["isError"] is True and "already running" in str(busy)
    service.gate.set()
    assert peer.recv()["id"] == 1
    assert len(service.calls) == 1


def test_cancelling_the_call_cancels_it_and_sends_no_answer(peer: Peer, service: FakeService) -> None:
    service.gate.clear()
    peer.request(7, "tools/call", {"name": "run_task_contract", "arguments": {}})
    peer.send(
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}}
    )  # not ours
    peer.request(8, "ping")
    assert peer.recv()["id"] == 8
    assert not service.saw_cancel.is_set()
    peer.send(
        {
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {"requestId": 7, "reason": "timeout"},
        }
    )
    assert service.saw_cancel.wait(10)
    peer.request(9, "ping")
    assert peer.recv()["id"] == 9  # nothing for request 7 came first
    assert peer.lines.empty()


def test_a_caller_hanging_up_cancels_the_running_call(peer: Peer, service: FakeService) -> None:
    service.gate.clear()
    peer.request(1, "tools/call", {"name": "run_task_contract", "arguments": {}})
    for _ in range(200):
        if service.calls:
            break
        threading.Event().wait(0.01)
    peer.close()
    assert service.saw_cancel.is_set()
    assert not peer.server.is_alive()


def test_client_labels_are_cleaned_and_never_marked_verified() -> None:
    assert client_label({"name": "evil\x1b[2Jname", "version": 3, "extra": "x"}) == {
        "name": "evil?[2Jname",
        "version": "3",
        "verified": False,
    }
    assert client_label({"name": "x" * 500})["name"] == "x" * 100  # type: ignore[index]
    assert client_label("not a dict") is None
    assert client_label({"name": ["list"]}) is None
