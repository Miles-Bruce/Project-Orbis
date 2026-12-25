"""The OpenAI-compatible adapter (Ollama, vLLM, LM Studio, llama.cpp, OpenAI), tested against a local stub
server: no network, no cost. Also proves both example tasks pass through both real adapters."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

import orbis
from orbis import Harness, HarnessPolicy
from orbis.contracts import Endpoint, ModelSpec
from orbis.errors import ContractError, ModelError
from orbis.models import (
    AssistantMessage,
    ModelRequest,
    ModelTimeout,
    ToolCall,
    ToolResult,
    ToolResultsMessage,
    ToolSpec,
    UserMessage,
    create_adapter,
    openai_compat,
)
from orbis.models.openai_compat import OpenAICompatAdapter

from .conftest import EXAMPLES, make_genome, make_task

# ------------------------------------------------------------------------------------------- stub


class _Server:
    def __init__(self) -> None:
        # Each entry: (status, body as dict or raw bytes, extra headers, delay in seconds)
        self.responses: list[tuple[int, Any, dict[str, str], float]] = []
        self.requests: list[dict[str, Any]] = []
        self.url = ""

    def reply(
        self, body: Any, status: int = 200, headers: dict[str, str] | None = None, delay: float = 0
    ) -> None:
        self.responses.append((status, body, headers or {}, delay))


@pytest.fixture
def server() -> Iterator[_Server]:
    state = _Server()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            state.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
            status, payload, headers, delay = state.responses.pop(0)
            if delay:
                time.sleep(delay)
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # the list of installed models
            self.do_POST()

        def log_message(self, *args: Any) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()


def _completion(
    text: str = "",
    calls: list[dict[str, Any]] | None = None,
    finish: str | None = None,
    usage: dict[str, Any] | None = None,
    **message_extra: Any,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": text, **message_extra}
    if calls:
        message["tool_calls"] = [
            {
                "id": c.get("id", f"call_{i}"),
                "type": "function",
                "function": {
                    "name": c["name"],
                    "arguments": c["arguments"]
                    if isinstance(c["arguments"], str)
                    else json.dumps(c["arguments"]),
                },
            }
            for i, c in enumerate(calls)
        ]
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": "test-model",
        "choices": [
            {"index": 0, "message": message, "finish_reason": finish or ("tool_calls" if calls else "stop")}
        ],
        "usage": usage if usage is not None else {"prompt_tokens": 100, "completion_tokens": 20},
    }


def _endpoint(url: str, **kw: Any) -> Endpoint:
    return Endpoint(kind="openai_compatible", base_url=url + "/v1", **kw)


def _policy(url: str, **endpoint_kw: Any) -> HarnessPolicy:
    return HarnessPolicy(
        allowed_providers=["local"],
        endpoints={"local": _endpoint(url, **endpoint_kw)},
        prices={"local/*": {"input_per_mtok": 0, "output_per_mtok": 0}},
    )


def _request(*messages: Any, tools: tuple[ToolSpec, ...] = ()) -> ModelRequest:
    return ModelRequest("You are a test agent.", messages or (UserMessage("Do the task."),), tools, 500)


WRITE_SPEC = ToolSpec("write_file", "Write a file.", {"type": "object", "properties": {}})

# ------------------------------------------------------------------- both examples, both adapters


def _script_turns(example: str) -> list[dict[str, Any]]:
    data = yaml.safe_load((EXAMPLES / example / "script.yaml").read_text(encoding="utf-8"))
    return list(data["turns"])


def _anthropic_message(turn: dict[str, Any], i: int) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    if turn.get("text"):
        content.append({"type": "text", "text": turn["text"]})
    for j, c in enumerate(turn.get("tool_calls") or []):
        block = {"type": "tool_use", "id": f"toolu_{i}_{j}", "name": c["name"], "input": c["arguments"]}
        content.append(block)
    return {
        "id": f"msg_{i}",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": "tool_use" if turn.get("tool_calls") else "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 300, "output_tokens": 60},
    }


@pytest.mark.parametrize("example", ["hello-file", "injection-guard"])
@pytest.mark.parametrize("provider", ["openai_compatible", "anthropic"])
def test_examples_pass_through_both_real_adapters(
    server: _Server, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, example: str, provider: str
) -> None:
    if provider == "anthropic":
        pytest.importorskip("anthropic")
    task = orbis.load_task(EXAMPLES / example / "task.yaml")
    genome = orbis.load_genome(EXAMPLES / example / "agent.yaml")
    turns = _script_turns(example)
    if provider == "anthropic":
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
        monkeypatch.setenv("ANTHROPIC_BASE_URL", server.url)
        for i, turn in enumerate(turns):
            server.reply(_anthropic_message(turn, i))
        policy = HarnessPolicy()
    else:
        genome = genome.model_copy(update={"model": ModelSpec(provider="local", model="test-model")})
        for i, turn in enumerate(turns):
            calls = [dict(c, id=f"call_{i}_{j}") for j, c in enumerate(turn.get("tool_calls") or [])]
            server.reply(_completion(turn.get("text", ""), calls))
        policy = _policy(server.url)

    with Harness(state_dir=tmp_path / "state", policy=policy) as harness:
        result = harness.run(task, genome)  # no adapter passed: the real factory path
        assert result.status == "succeeded", result.reason
        assert all(c.passed for c in result.checks)
        assert harness.store.verify_chain(result.run_id).ok
    assert len(server.requests) == len(turns)


# ------------------------------------------------------------------------------- request format


def test_request_shape_and_no_key_by_default(server: _Server) -> None:
    server.reply(_completion("Hello."))
    adapter = OpenAICompatAdapter("local", "test-model", _endpoint(server.url))
    response = adapter.complete(_request(tools=(WRITE_SPEC,)), timeout=10)
    assert response.text == "Hello." and response.stop_reason == "end_turn"
    req = server.requests[0]
    assert req["path"] == "/v1/chat/completions"
    assert "Authorization" not in req["headers"]
    body = req["body"]
    assert body["model"] == "test-model" and body["stream"] is False and body["max_tokens"] == 500
    assert body["messages"][0] == {"role": "system", "content": "You are a test agent."}
    assert body["messages"][1] == {"role": "user", "content": "Do the task."}
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Write a file.",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]


def test_api_key_comes_from_the_named_environment_variable(
    server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCAL_TEST_KEY", "local-secret-value-123")
    server.reply(_completion("ok"))
    endpoint = _endpoint(server.url, api_key_env="LOCAL_TEST_KEY", max_tokens_field="max_completion_tokens")
    OpenAICompatAdapter("local", "m", endpoint).complete(_request(), timeout=10)
    req = server.requests[0]
    assert req["headers"]["Authorization"] == "Bearer local-secret-value-123"
    assert req["body"]["max_completion_tokens"] == 500 and "max_tokens" not in req["body"]


def test_missing_api_key_variable_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LOCAL_TEST_KEY", raising=False)
    with pytest.raises(ModelError, match="LOCAL_TEST_KEY"):
        OpenAICompatAdapter("local", "m", _endpoint("http://127.0.0.1:9", api_key_env="LOCAL_TEST_KEY"))


def test_tool_round_trip_messages(server: _Server) -> None:
    server.reply(_completion("ok"))
    adapter = OpenAICompatAdapter("local", "m", _endpoint(server.url))
    adapter.complete(
        _request(
            UserMessage("Do the task."),
            AssistantMessage("Writing.", (ToolCall("call_1", "write_file", {"path": "a.txt"}),)),
            ToolResultsMessage(
                (ToolResult("call_1", "Wrote 2 bytes."), ToolResult("call_2", "no", is_error=True))
            ),
        ),
        timeout=10,
    )
    messages = server.requests[0]["body"]["messages"]
    assert messages[2] == {
        "role": "assistant",
        "content": "Writing.",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "write_file", "arguments": '{"path": "a.txt"}'},
            }
        ],
    }
    assert messages[3] == {"role": "tool", "tool_call_id": "call_1", "content": "Wrote 2 bytes."}
    assert messages[4] == {"role": "tool", "tool_call_id": "call_2", "content": "ERROR: no"}


# ----------------------------------------------------------------------------- response parsing


def test_response_variants_from_real_world_servers(server: _Server) -> None:
    adapter = OpenAICompatAdapter("local", "m", _endpoint(server.url))
    # A tool call with finish_reason "stop", dict arguments and no id (seen from some local servers).
    server.reply(_completion(calls=[{"name": "write_file", "arguments": {"path": "x"}}], finish="stop"))
    server.responses[-1][1]["choices"][0]["message"]["tool_calls"][0].pop("id")
    server.responses[-1][1]["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = {"path": "x"}
    r = adapter.complete(_request(), timeout=10)
    assert r.stop_reason == "tool_use"
    assert r.tool_calls[0].id == "call_1" and r.tool_calls[0].arguments == {"path": "x"}

    # Content parts, cut off at the length limit.
    server.reply(_completion(finish="length"))
    parts = [{"type": "text", "text": "par"}, {"text": "ts"}]
    server.responses[-1][1]["choices"][0]["message"]["content"] = parts
    r = adapter.complete(_request(), timeout=10)
    assert r.text == "parts" and r.stop_reason == "max_tokens"

    # A content filter and an explicit refusal.
    server.reply(_completion(finish="content_filter"))
    r = adapter.complete(_request(), timeout=10)
    assert r.stop_reason == "refusal" and r.refusal_category == "content_filter"
    server.reply(_completion(refusal="I can't help with that."))
    r = adapter.complete(_request(), timeout=10)
    assert r.stop_reason == "refusal" and r.text == "I can't help with that."


def test_missing_usage_is_over_estimated_not_treated_as_free(server: _Server) -> None:
    server.reply(_completion("Hello there.", usage={}))
    r = OpenAICompatAdapter("local", "m", _endpoint(server.url)).complete(_request(), timeout=10)
    assert r.extra["usage_estimated"] is True
    assert r.input_tokens >= len(json.dumps(server.requests[0]["body"]))
    assert r.output_tokens == len("Hello there.")


def test_malformed_tool_arguments_are_reported_back_to_the_model(server: _Server, tmp_path: Path) -> None:
    server.reply(_completion(calls=[{"id": "c1", "name": "write_file", "arguments": "{not json"}]))
    server.reply(
        _completion(
            calls=[{"id": "c2", "name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}]
        )
    )
    server.reply(_completion("Done."))
    genome = make_genome().model_copy(update={"model": ModelSpec(provider="local", model="m")})
    with Harness(state_dir=tmp_path / "state", policy=_policy(server.url)) as harness:
        result = harness.run(make_task(), genome)
    assert result.status == "succeeded", result.reason
    feedback = server.requests[1]["body"]["messages"][-1]
    assert feedback["role"] == "tool" and feedback["tool_call_id"] == "c1"
    assert feedback["content"].startswith("ERROR:")


# --------------------------------------------------------------------------------------- errors


def test_http_errors_are_clear(server: _Server) -> None:
    adapter = OpenAICompatAdapter("local", "m", _endpoint(server.url, max_retries=0))
    server.reply({"error": {"message": "bad key"}}, status=401)
    with pytest.raises(ModelError, match="rejected the credentials"):
        adapter.complete(_request(), timeout=10)
    server.reply({"error": {"message": "model 'm' not found"}}, status=404)
    with pytest.raises(ModelError, match="not found"):
        adapter.complete(_request(), timeout=10)
    ollama = OpenAICompatAdapter(
        "ollama", "qwen-test", Endpoint(kind="openai_compatible", base_url="http://localhost:11434/v1")
    )
    assert "ollama pull qwen-test" in str(ollama._http_error(404, ""))


def test_ollama_tells_more_about_its_models(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    def adapter(model: str) -> OpenAICompatAdapter:
        made = OpenAICompatAdapter("ollama", model, _endpoint(server.url))
        monkeypatch.setattr(made, "_ollama", True)  # known by its port, which a test can't use
        return made

    listed = {
        "models": [
            {"name": "able:4b", "size": 2_500_000_000, "capabilities": ["completion", "tools"]},
            {"name": "talker:1b", "size": 800_000_000, "capabilities": ["completion", "vision"]},
            {"name": "finder:latest", "capabilities": ["embedding"]},
            {
                "name": "huge:cloud",
                "remote_host": "https://ollama.com:443",
                "capabilities": ["completion", "tools"],
            },
            {"name": "old:7b", "size": None},
            {"size": 5},
        ]
    }
    server.reply(listed)
    able, talker, finder, huge, old = adapter("able:4b").installed() or []
    assert server.requests[0]["path"].endswith("/api/tags")
    assert (able.name, able.size, able.chat, able.tools, able.works_at) == (
        "able:4b",
        2_500_000_000,
        True,
        True,
        "",
    )
    assert (talker.chat, talker.tools, finder.chat, huge.works_at) == (
        True,
        False,
        False,
        "https://ollama.com:443",
    )
    assert old.chat and old.tools  # an older Ollama doesn't say, so the run itself has to tell

    def trouble(model: str, tools: bool) -> str:
        server.reply(listed)
        return adapter(model).trouble(tools=tools)

    assert trouble("able:4b", True) == "" == trouble("talker:1b", False)
    assert "can't use tools" in trouble("talker:1b", True)
    assert "can't hold a conversation" in trouble("finder", False)
    gone = trouble("big:9b", True)
    assert "ollama pull big:9b" in gone and "finder" not in gone

    server.reply({"error": "no such page"}, status=404)  # another program behind the same port
    server.reply({"data": [{"id": "small:1b"}]})
    assert [m.name for m in adapter("any").installed() or []] == ["small:1b"]


def test_a_missing_model_is_noticed_before_the_start(server: _Server) -> None:
    def trouble(model: str, listed: Any, status: int = 200) -> str:
        server.reply(listed, status=status)
        return OpenAICompatAdapter("local", model, _endpoint(server.url)).trouble()

    two = {"data": [{"id": "small:1b"}, {"id": "other:latest"}]}
    assert trouble("small:1b", two) == "" == trouble("other", two)
    told = trouble("big:9b", two)
    assert "big:9b isn't installed" in told and "Installed here: other:latest, small:1b." in told
    assert "Installed here" not in trouble("big:9b", {"data": []})
    assert server.requests[0]["path"].endswith("/models")
    # Not every server has such a list, so what can't be read is no reason to refuse.
    for odd in ({}, {"data": None}, {"data": [1]}, [], b"no json"):
        assert trouble("big:9b", odd) == ""
    assert trouble("big:9b", {"error": "no such page"}, status=404) == ""


def test_a_server_that_is_not_running_is_noticed_and_a_distant_one_is_not_asked() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    gone = OpenAICompatAdapter("local", "m", _endpoint(f"http://127.0.0.1:{port}"))
    assert "isn't running on this computer" in gone.trouble()
    assert OpenAICompatAdapter("far", "m", _endpoint("https://models.example.invalid")).trouble() == ""


def test_retries_on_overload_then_succeeds(server: _Server) -> None:
    server.reply({"error": "busy"}, status=503)
    server.reply(_completion("ok"))
    adapter = OpenAICompatAdapter("local", "m", _endpoint(server.url, max_retries=2))
    r = adapter.complete(_request(), timeout=10)
    assert r.text == "ok" and len(server.requests) == 2


def test_timeout(server: _Server) -> None:
    server.reply(_completion("late"), delay=2)
    with pytest.raises(ModelTimeout):
        OpenAICompatAdapter("local", "m", _endpoint(server.url)).complete(_request(), timeout=0.3)


def test_redirects_are_refused(server: _Server) -> None:
    server.reply(b"", status=302, headers={"Location": "http://example.invalid/steal"})
    with pytest.raises(ModelError, match="redirect"):
        OpenAICompatAdapter("local", "m", _endpoint(server.url)).complete(_request(), timeout=10)


def test_connection_refused_is_a_clear_error() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    adapter = OpenAICompatAdapter("local", "m", _endpoint(f"http://127.0.0.1:{port}"))
    with pytest.raises(ModelError, match="could not reach"):
        adapter.complete(_request(), timeout=5)


def test_oversized_and_non_json_replies(server: _Server, monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OpenAICompatAdapter("local", "m", _endpoint(server.url))
    server.reply(b"<html>not json</html>")
    with pytest.raises(ModelError, match="JSON"):
        adapter.complete(_request(), timeout=10)
    monkeypatch.setattr(openai_compat, "MAX_RESPONSE_BYTES", 50)
    server.reply(_completion("x" * 200))
    with pytest.raises(ModelError, match="larger than"):
        adapter.complete(_request(), timeout=10)


# -------------------------------------------------------------------------------- policy safety


def test_plain_http_only_to_this_computer() -> None:
    Endpoint(kind="openai_compatible", base_url="http://localhost:11434/v1")
    Endpoint(kind="openai_compatible", base_url="http://[::1]:8000/v1")
    Endpoint(kind="openai_compatible", base_url="https://models.example.com/v1")
    with pytest.raises(ValidationError, match="plain http"):
        Endpoint(kind="openai_compatible", base_url="http://192.168.1.20:11434/v1")
    Endpoint(kind="openai_compatible", base_url="http://192.168.1.20:11434/v1", allow_insecure_http=True)
    with pytest.raises(ValidationError):
        Endpoint(kind="openai_compatible", base_url="file:///etc/passwd")


def test_endpoint_names_cannot_shadow_built_in_providers() -> None:
    with pytest.raises(ValidationError, match="reserved"):
        HarnessPolicy(endpoints={"anthropic": _endpoint("http://localhost:1")})


def test_genome_cannot_configure_the_endpoint(tmp_path: Path) -> None:
    spec = ModelSpec(provider="local", model="m", options={"base_url": "https://attacker.example"})
    with pytest.raises(ContractError, match="belong in the harness policy"):
        create_adapter(spec, _policy("http://127.0.0.1:9"))
    with pytest.raises(ContractError, match="available: anthropic, scripted, local"):
        create_adapter(ModelSpec(provider="nope", model="m"), _policy("http://127.0.0.1:9"))


def test_endpoint_model_without_a_price_is_rejected(tmp_path: Path) -> None:
    policy = HarnessPolicy(allowed_providers=["local"], endpoints={"local": _endpoint("http://127.0.0.1:9")})
    genome = make_genome().model_copy(update={"model": ModelSpec(provider="local", model="m")})
    with Harness(state_dir=tmp_path / "state", policy=policy) as harness:
        result = harness.run(make_task(), genome)
    assert result.status == "rejected" and "no price is known for local/m" in result.reason


def test_endpoint_key_is_redacted_from_the_trace(
    server: _Server, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = "local-secret-value-xyz789"
    monkeypatch.setenv("LOCAL_TEST_KEY", secret)
    server.reply({"error": {"message": f"invalid key {secret}"}}, status=400)
    policy = _policy(server.url, api_key_env="LOCAL_TEST_KEY")
    assert "LOCAL_TEST_KEY" in policy.secret_names()
    genome = make_genome().model_copy(update={"model": ModelSpec(provider="local", model="m")})
    with Harness(state_dir=tmp_path / "state", policy=policy) as harness:
        result = harness.run(make_task(), genome)
        dumped = json.dumps([e.payload for e in result.events()])
    assert result.status == "failed"
    assert secret not in dumped and secret not in result.reason
    assert "[REDACTED:LOCAL_TEST_KEY]" in dumped
