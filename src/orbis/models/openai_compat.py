"""Adapter for servers that speak the OpenAI-compatible chat completions format.

Ollama, vLLM, LM Studio, llama.cpp's server and OpenAI itself all accept this request shape, so one
adapter covers them. It deliberately uses only the Python standard library (no vendor SDK): these servers
differ from OpenAI's own API in small ways, and the core of ORBIS should not depend on any one company.

Safety notes:
- The endpoint (URL and the *name* of the API key variable) comes only from the operator policy.
- Redirects are refused, so a server cannot bounce the request (and its key) somewhere else.
- Responses are size-capped. Malformed tool calls become arguments the harness will reject and report back
  to the model, never a crash.
- If a server reports no token usage, usage is estimated at one token per byte (an over-estimate).
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from ..contracts import Endpoint
from ..errors import ModelError
from ..pricing import ModelUsage
from ..redaction import show_hidden
from .base import (
    AssistantMessage,
    ModelAdapter,
    ModelRequest,
    ModelResponse,
    ModelTimeout,
    StopReason,
    ToolCall,
    ToolResultsMessage,
    UserMessage,
)

MAX_RESPONSE_BYTES = 8_000_000
LOOK_SECONDS = 3.0  # for a list of the installed models
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

_FINISH_REASONS: dict[str, StopReason] = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "max_tokens",
    "content_filter": "refusal",
}


@dataclass(frozen=True)
class Installed:
    """A model that a server lists. What the server doesn't say is taken as good: the run itself will tell."""

    name: str
    size: int = 0  # bytes on the disk, 0 if unknown
    chat: bool = True
    tools: bool = True
    works_at: str = ""  # another computer that does the work, for example Ollama's cloud


def _from_ollama(model: dict[str, Any]) -> Installed:
    size, can = model.get("size"), model.get("capabilities") or []
    known = isinstance(can, list) and bool(can)  # older versions of Ollama don't say
    return Installed(
        model["name"],
        size=size if isinstance(size, int) else 0,
        chat=not known or "completion" in can,
        tools=not known or "tools" in can,
        works_at=str(model.get("remote_host") or ""),
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise ModelError(f"the model server tried to redirect the request to {newurl!r}; refused")


def _utf8(text: str) -> int:
    return len(text.encode("utf-8"))


class OpenAICompatAdapter(ModelAdapter):
    def __init__(self, provider: str, model: str, endpoint: Endpoint) -> None:
        self.provider = provider
        self.model = model
        self.endpoint = endpoint
        self.url = endpoint.base_url.rstrip("/") + "/chat/completions"
        self._key: str | None = None
        if endpoint.api_key_env:
            self._key = os.environ.get(endpoint.api_key_env) or None
            if self._key is None:
                raise ModelError(
                    f"endpoint {provider!r} needs an API key in the environment variable "
                    f"{endpoint.api_key_env}, which is not set"
                )
        self._opener = urllib.request.build_opener(_NoRedirect())
        self._ollama = ":11434" in endpoint.base_url  # Ollama's default port: used only for hints

    # ------------------------------------------------------------------------------ request

    def build_body(self, request: ModelRequest) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": request.system}]
        for msg in request.messages:
            if isinstance(msg, UserMessage):
                messages.append({"role": "user", "content": msg.text})
            elif isinstance(msg, AssistantMessage):
                entry: dict[str, Any] = {"role": "assistant", "content": msg.text}
                if msg.tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {
                                "name": c.name,
                                "arguments": c.arguments
                                if isinstance(c.arguments, str)
                                else json.dumps(c.arguments, ensure_ascii=False),
                            },
                        }
                        for c in msg.tool_calls
                    ]
                messages.append(entry)
            elif isinstance(msg, ToolResultsMessage):
                for r in msg.results:
                    content = f"ERROR: {r.content}" if r.is_error else r.content
                    messages.append({"role": "tool", "tool_call_id": r.call_id, "content": content})
                if msg.note:
                    messages.append({"role": "user", "content": msg.note})
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            self.endpoint.max_tokens_field: request.max_output_tokens,
        }
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.input_schema},
                }
                for t in request.tools
            ]
        return body

    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        body = self.build_body(request)
        data = self._post(json.dumps(body, ensure_ascii=False).encode("utf-8"), timeout)
        return self._parse(data, body)

    def _post(self, payload: bytes, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        attempt = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ModelTimeout(f"no answer from {self.url} in time")
            # The URL scheme is limited to http/https by the policy schema (Endpoint.base_url).
            req = urllib.request.Request(self.url, data=payload, headers=headers, method="POST")  # noqa: S310
            try:
                with self._opener.open(req, timeout=remaining) as resp:
                    raw = resp.read(MAX_RESPONSE_BYTES + 1)
            except urllib.error.HTTPError as exc:
                detail = exc.read(2000).decode("utf-8", "replace") if exc.fp else ""
                if exc.code in RETRY_STATUSES and attempt < self.endpoint.max_retries:
                    attempt += 1
                    time.sleep(min(0.5 * 2 ** (attempt - 1), max(deadline - time.monotonic(), 0)))
                    continue
                raise self._http_error(exc.code, detail) from None
            except TimeoutError:
                raise ModelTimeout(f"no answer from {self.url} in time") from None
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, TimeoutError | socket.timeout):
                    raise ModelTimeout(f"no answer from {self.url} in time") from None
                hint = " For Ollama, start the Ollama app or run `ollama serve`." if self._ollama else ""
                raise ModelError(
                    f"could not reach the model server at {self.url} ({exc.reason}); is it running?{hint}"
                ) from None
            except ConnectionError as exc:
                raise ModelError(f"connection to {self.url} failed ({exc})") from None
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ModelError(f"the model server's reply is larger than {MAX_RESPONSE_BYTES} bytes")
            try:
                data = json.loads(raw)
            except ValueError:
                raise ModelError("the model server did not return JSON") from None
            if not isinstance(data, dict):
                raise ModelError("the model server returned an unexpected JSON shape")
            return data

    def _http_error(self, status: int, detail: str) -> ModelError:
        snippet = " ".join(detail.split())[:300]
        if status in (401, 403):
            return ModelError(f"the model server rejected the credentials (HTTP {status})")
        if status == 404:
            if self._ollama and "not found" in snippet:
                return ModelError(
                    f"the model {self.model!r} is not installed in Ollama (HTTP 404). "
                    f"Run `ollama pull {self.model}` first"
                )
            hint = f" For Ollama, run `ollama pull {self.model}` first." if self._ollama else ""
            message = f"model {self.model!r} or the endpoint was not found (HTTP 404).{hint} {snippet}"
            return ModelError(message.strip())
        return ModelError(f"the model server returned HTTP {status}: {snippet}")

    def installed(self) -> list[Installed] | None:
        """The models of a server on this computer, in its own order. None if nobody can tell: another
        computer's server is never asked, and not every server lists its models. ModelError if the server
        isn't running."""
        base = self.endpoint.base_url.rstrip("/")
        if urllib.parse.urlsplit(base).hostname not in ("localhost", "127.0.0.1", "::1"):
            return None
        if self._ollama and base.endswith("/v1"):  # Ollama's own list says more
            listed = self._list(base.removesuffix("/v1") + "/api/tags", "models", "name")
            if listed is not None:
                return [_from_ollama(m) for m in listed]
        listed = self._list(base + "/models", "data", "id")
        return None if listed is None else [Installed(m["id"]) for m in listed]

    def _list(self, url: str, key: str, name: str) -> list[dict[str, Any]] | None:
        request = urllib.request.Request(  # noqa: S310 (http or https only, by the policy's schema)
            url, headers={"Authorization": f"Bearer {self._key}"} if self._key else {}
        )
        try:
            with self._opener.open(request, timeout=LOOK_SECONDS) as resp:
                listed = json.loads(resp.read(MAX_RESPONSE_BYTES))[key]
            models = [m for m in listed if isinstance(m, dict) and isinstance(m.get(name), str)]
            return models if models or not listed else None  # an answer in another form says nothing
        except urllib.error.HTTPError:
            return None
        except OSError as exc:
            if not isinstance(getattr(exc, "reason", exc), ConnectionRefusedError):
                return None
            what = "Ollama" if self._ollama else f"The program for the AI models of {self.provider}"
            raise ModelError(f"{what} isn't running on this computer. Start it, then try again.") from None
        except (ModelError, ValueError, KeyError, TypeError):
            return None

    def trouble(self, *, tools: bool = False) -> str:
        """Why a model on this computer can't do the work, asked before a task starts. "" if it can, and
        also if nobody can tell. ``tools`` says that the agent needs them."""
        try:
            there = self.installed()
        except ModelError as exc:
            return str(exc)
        if there is None:
            return ""
        mine = next((m for m in there if m.name in (self.model, f"{self.model}:latest")), None)
        if mine is None:
            why = f"The AI model {self.model} isn't installed on this computer."
            if self._ollama:
                why += f" To install it, run: ollama pull {self.model}"
            names = sorted(show_hidden(m.name)[:60] for m in there if m.chat)
            return f"{why}\nInstalled here: {', '.join(names[:5])}." if names else why
        if not mine.chat:
            return f"The AI model {self.model} can't hold a conversation, so no agent can use it."
        if tools and not mine.tools:
            return (
                f"The AI model {self.model} can't use tools, and this agent needs them. Choose another one."
            )
        return ""

    # ------------------------------------------------------------------------------ response

    def _parse(self, data: dict[str, Any], body: dict[str, Any]) -> ModelResponse:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ModelError("the model server's reply has no choices")
        choice = choices[0]
        message = choice.get("message") or {}
        if not isinstance(message, dict):
            raise ModelError("the model server's reply has no message")

        content = message.get("content")
        if isinstance(content, list):  # some servers return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        text = content if isinstance(content, str) else ""

        calls: list[ToolCall] = []
        for i, raw_call in enumerate(message.get("tool_calls") or []):
            if not isinstance(raw_call, dict):
                continue
            fn = raw_call.get("function") or {}
            name = fn.get("name") if isinstance(fn, dict) else None
            args: Any = fn.get("arguments") if isinstance(fn, dict) else None
            if isinstance(args, str):
                # If it isn't valid JSON it stays as text: the harness rejects it and tells the model.
                with contextlib.suppress(ValueError):
                    args = json.loads(args) if args.strip() else {}
            call_id = raw_call.get("id") or f"call_{i + 1}"
            calls.append(ToolCall(id=str(call_id), name=str(name or ""), arguments=args))

        finish = str(choice.get("finish_reason") or "")
        stop: StopReason = _FINISH_REASONS.get(finish, "other")
        refusal = message.get("refusal")
        category: str | None = None
        if isinstance(refusal, str) and refusal:
            stop, category = "refusal", "model_refusal"
            text = text or refusal
        elif stop == "refusal":
            category = "content_filter"
        elif calls and stop != "max_tokens":
            stop = "tool_use"  # some servers report "stop" even when the reply is a tool call

        served_by = str(data.get("model") or self.model)
        raw_usage = data.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        estimated = not usage or usage.get("prompt_tokens") is None or usage.get("completion_tokens") is None
        if estimated:
            input_tokens = _utf8(json.dumps(body, ensure_ascii=False))
            output_tokens = _utf8(text) + sum(
                _utf8(json.dumps(c.arguments, ensure_ascii=False)) for c in calls
            )
        else:
            input_tokens = int(usage["prompt_tokens"])
            output_tokens = int(usage["completion_tokens"])
        return ModelResponse(
            text=text,
            tool_calls=tuple(calls),
            stop_reason=stop,
            usage=(ModelUsage(model=served_by, input_tokens=input_tokens, output_tokens=output_tokens),),
            served_by=served_by,
            refusal_category=category,
            request_id=str(data["id"]) if data.get("id") else None,
            extra={"raw_finish_reason": finish, "usage_estimated": estimated},
        )
