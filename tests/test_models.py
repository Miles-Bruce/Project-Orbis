"""Model adapter tests. No test here contacts a real provider or spends money: the Anthropic adapter
talks to a local stub HTTP server that imitates the Messages API."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import ModelSpec
from orbis.errors import ContractError, ModelError
from orbis.models import (
    AssistantMessage,
    ModelRequest,
    ModelTimeout,
    ScriptedAdapter,
    ToolResult,
    ToolResultsMessage,
    ToolSpec,
    UserMessage,
    create_adapter,
)

from .conftest import EXAMPLES, REPO_ROOT

anthropic = pytest.importorskip("anthropic")
from orbis.models.anthropic_adapter import FALLBACK_BETA, AnthropicAdapter  # noqa: E402

TOOLS = (ToolSpec("write_file", "Write a file.", {"type": "object", "properties": {}}),)


def _request(*messages: Any) -> ModelRequest:
    return ModelRequest(
        system="You are a test agent.",
        messages=messages or (UserMessage("Do the task."),),
        tools=TOOLS,
        max_output_tokens=1000,
    )


# --------------------------------------------------------------------------------- scripted


def test_scripted_example_scripts_load() -> None:
    for folder in ("hello-file", "injection-guard"):
        adapter = ScriptedAdapter.from_file(EXAMPLES / folder / "script.yaml")
        assert adapter.turns


def test_scripted_turns_and_usage() -> None:
    adapter = ScriptedAdapter(
        [
            {"text": "a", "tool_calls": [{"name": "write_file", "arguments": {"path": "x"}}]},
            {"text": "done", "input_tokens": 7, "output_tokens": 3},
        ]
    )
    first = adapter.complete(_request(), timeout=5)
    assert first.stop_reason == "tool_use"
    assert first.tool_calls[0].id == "call_1_1" and first.tool_calls[0].arguments == {"path": "x"}
    assert first.input_tokens > 0
    second = adapter.complete(_request(), timeout=5)
    assert second.stop_reason == "end_turn"
    assert (second.input_tokens, second.output_tokens) == (7, 3)
    assert len(adapter.requests) == 2
    with pytest.raises(ModelError, match="no turn 3"):
        adapter.complete(_request(), timeout=5)


def test_scripted_timeout() -> None:
    adapter = ScriptedAdapter([{"text": "slow", "delay_seconds": 5}])
    with pytest.raises(ModelTimeout):
        adapter.complete(_request(), timeout=0.05)


def test_scripted_bad_file(tmp_path: Path) -> None:
    bad = tmp_path / "s.yaml"
    bad.write_text("orbis_script: '1'\nturns: []\n", encoding="utf-8")
    with pytest.raises(ContractError, match="invalid script"):
        ScriptedAdapter.from_file(bad)
    with pytest.raises(ContractError, match="cannot read"):
        ScriptedAdapter.from_file(tmp_path / "missing.yaml")


def test_create_adapter_errors() -> None:
    with pytest.raises(ContractError, match="--script"):
        create_adapter(ModelSpec(provider="scripted", model="scripted"))
    with pytest.raises(ContractError, match="unknown model provider"):
        create_adapter(ModelSpec(provider="nobody", model="m"))
    with pytest.raises(ContractError, match="unknown anthropic model options"):
        create_adapter(ModelSpec(provider="anthropic", model="claude-opus-5-5", options={"temp": 1}))
    with pytest.raises(ContractError, match="fallbacks"):
        create_adapter(
            ModelSpec(provider="anthropic", model="claude-opus-5-5", options={"fallbacks": "maybe"})
        )


# ----------------------------------------------------------------------- anthropic (stubbed)


class _Stub:
    def __init__(self) -> None:
        self.responses: list[tuple[int, dict[str, Any]]] = []
        self.requests: list[dict[str, Any]] = []


@pytest.fixture
def stub() -> Iterator[tuple[_Stub, str]]:
    state = _Stub()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            state.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
            status, payload = state.responses.pop(0)
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("request-id", "req_test_123")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _adapter(url: str, **kw: Any) -> AnthropicAdapter:
    client = anthropic.Anthropic(api_key="test-key-not-real", base_url=url, max_retries=0)
    return AnthropicAdapter("claude-opus-5-5", client=client, **kw)


def _message(content: list[dict[str, Any]], stop: str, usage: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": extra.pop("model", "claude-opus-5-5"),
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": usage,
        **extra,
    }


def test_anthropic_tool_call_round_trip(stub: tuple[_Stub, str]) -> None:
    state, url = stub
    state.responses.append(
        (
            200,
            _message(
                [
                    {"type": "text", "text": "Writing the file."},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "write_file",
                        "input": {"path": "a.txt", "content": "hi"},
                    },
                ],
                "tool_use",
                {"input_tokens": 120, "output_tokens": 30},
            ),
        )
    )
    state.responses.append(
        (
            200,
            _message(
                [{"type": "text", "text": "Done."}], "end_turn", {"input_tokens": 200, "output_tokens": 5}
            ),
        )
    )
    adapter = _adapter(url)
    first = adapter.complete(_request(), timeout=30)
    assert first.text == "Writing the file."
    assert first.stop_reason == "tool_use"
    assert first.tool_calls[0].name == "write_file"
    assert first.tool_calls[0].arguments == {"path": "a.txt", "content": "hi"}
    assert (first.input_tokens, first.output_tokens) == (120, 30)
    assert first.served_by == "claude-opus-5-5"
    assert first.request_id == "req_test_123"

    req = state.requests[0]
    assert "/v1/messages" in req["path"]
    assert FALLBACK_BETA in req["headers"].get("anthropic-beta", "")
    body = req["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["fallbacks"] == "default"
    assert body["system"] == "You are a test agent."
    assert body["output_config"] == {"effort": "medium"}
    assert [t["name"] for t in body["tools"]] == ["write_file"]
    assert "thinking" not in body  # Opus 5.5 always thinks; the parameter is omitted

    second = adapter.complete(
        _request(
            UserMessage("Do the task."),
            first.as_message(),
            ToolResultsMessage((ToolResult("toolu_1", "Wrote 2 bytes."),)),
        ),
        timeout=30,
    )
    assert second.stop_reason == "end_turn"
    replay = state.requests[1]["body"]["messages"]
    assert replay[1]["role"] == "assistant"
    assert replay[1]["content"][1]["type"] == "tool_use"  # provider content replayed unchanged
    assert replay[2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "toolu_1",
        "content": "Wrote 2 bytes.",
        "is_error": False,
    }


def test_anthropic_fallback_usage_is_attributed_per_model(stub: tuple[_Stub, str]) -> None:
    state, url = stub
    state.responses.append(
        (
            200,
            _message(
                [{"type": "text", "text": "ok"}],
                "end_turn",
                {
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "iterations": [
                        {
                            "type": "message",
                            "model": "claude-opus-5-5",
                            "input_tokens": 100,
                            "output_tokens": 0,
                        },
                        {
                            "type": "fallback_message",
                            "model": "claude-opus-4-8",
                            "input_tokens": 100,
                            "output_tokens": 50,
                        },
                    ],
                },
                model="claude-opus-4-8",
            ),
        )
    )
    resp = _adapter(url).complete(_request(), timeout=30)
    assert [u.model for u in resp.usage] == ["claude-opus-5-5", "claude-opus-4-8"]
    assert resp.served_by == "claude-opus-4-8"
    assert resp.extra["fallback_ran"] is True


def test_anthropic_refusal(stub: tuple[_Stub, str]) -> None:
    state, url = stub
    state.responses.append(
        (
            200,
            _message(
                [],
                "refusal",
                {"input_tokens": 10, "output_tokens": 0},
                stop_details={"type": "refusal", "category": "cyber", "explanation": "declined"},
            ),
        )
    )
    resp = _adapter(url).complete(_request(), timeout=30)
    assert resp.stop_reason == "refusal"
    assert resp.refusal_category == "cyber"


def test_anthropic_without_fallbacks_uses_standard_endpoint(stub: tuple[_Stub, str]) -> None:
    state, url = stub
    state.responses.append(
        (200, _message([{"type": "text", "text": "hi"}], "end_turn", {"input_tokens": 1, "output_tokens": 1}))
    )
    _adapter(url, fallbacks=False, effort=None).complete(_request(), timeout=30)
    req = state.requests[0]
    assert "fallbacks" not in req["body"]
    assert "output_config" not in req["body"]
    assert FALLBACK_BETA not in req["headers"].get("anthropic-beta", "")


@pytest.mark.parametrize(
    ("status", "error_type", "match"),
    [
        (401, "authentication_error", "authentication failed"),
        (429, "rate_limit_error", "rate limit"),
        (400, "invalid_request_error", "rejected the request"),
        (500, "api_error", "API error 500"),
    ],
)
def test_anthropic_errors_become_model_errors(
    stub: tuple[_Stub, str], status: int, error_type: str, match: str
) -> None:
    state, url = stub
    state.responses.append((status, {"type": "error", "error": {"type": error_type, "message": "boom"}}))
    with pytest.raises(ModelError, match=match):
        _adapter(url).complete(_request(), timeout=30)


def test_anthropic_connection_error() -> None:
    adapter = _adapter("http://127.0.0.1:9")  # nothing listens on the discard port
    with pytest.raises(ModelError, match=r"could not reach|did not answer"):
        adapter.complete(_request(), timeout=2)


def test_assistant_message_without_provider_content_is_rebuilt() -> None:
    wire = AnthropicAdapter._message(AssistantMessage("hi", ()))
    assert wire == {"role": "assistant", "content": [{"type": "text", "text": "hi"}]}


def test_provider_sdks_are_imported_only_inside_their_adapter() -> None:
    pattern = re.compile(r"^\s*(import|from)\s+anthropic\b", re.MULTILINE)
    offenders = [
        str(p.relative_to(REPO_ROOT))
        for p in (REPO_ROOT / "src" / "orbis").rglob("*.py")
        if p.name != "anthropic_adapter.py" and pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_scripted_reply_is_cut_off_at_the_requested_limit() -> None:
    adapter = ScriptedAdapter(
        [{"tool_calls": [{"name": "read_file", "arguments": {"path": "a"}}], "output_tokens": 50_000}]
    )
    request = ModelRequest("system", (UserMessage("go"),), (), 2_000)
    response = adapter.complete(request, timeout=5)
    assert response.output_tokens == 2_000
    assert response.stop_reason == "max_tokens" and response.tool_calls == ()


def test_anthropic_declares_its_possible_fallback_models() -> None:
    from orbis.models.anthropic_adapter import UNLISTED_FALLBACK

    client = object()
    assert AnthropicAdapter("claude-opus-5-5", client=client).fallback_models() == (
        "claude-opus-5",
        "claude-opus-4-8",
    )
    assert AnthropicAdapter("claude-opus-5-6", client=client).fallback_models() == (
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-opus-4-8",
    )
    assert AnthropicAdapter("claude-haiku-5-5", client=client).fallback_models() == ()
    assert AnthropicAdapter("claude-opus-5-5", client=client, fallbacks=False).fallback_models() == ()
    assert AnthropicAdapter("claude-new-model", client=client).fallback_models() == (UNLISTED_FALLBACK,)


def test_a_missing_key_is_noticed_before_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "none"))
    with pytest.raises(ModelError, match=r"no Anthropic credentials found.*orbis demo"):
        AnthropicAdapter("claude-opus-5-5")
