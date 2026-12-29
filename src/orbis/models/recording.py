"""Record a run's model traffic, and replay it later for free.

A recording is a JSON Lines file:

- line 1, a header: format version, ORBIS version, provider, model, the fallback models the live adapter
  declared, the original run ID, and (for information) the hashes of the documents the run used;
- one line per model call: the turn number, the SHA-256 of the *normalised request* (what the model was
  shown), the normalised request itself (so a divergence can be explained), and the response (or the
  error the call raised);
- for runs that use MCP tools: one ``mcp_server`` line per server (the tool definitions the run used) and one
  ``mcp_call`` line per tool call (arguments, and the result or error), so replay never starts a server;
- for runs with sensitive tools: one ``approval`` line per human decision, so replay never asks anyone;
- for teams (M4): one ``child_run`` line per child run, holding that child's whole recording (and so on for
  its own children), so one file replays the whole team.

Replay serves the recorded responses in order. Before answering each turn it checks that the harness is
asking exactly what it asked when the recording was made. In strict mode (the default) any difference stops
the run with "replay diverged at turn N" and names the first difference. In lenient mode the difference is
reported in the trace and the recorded response is served anyway, which keeps old recordings useful after
an intentional prompt change.

Opaque provider data (for example Claude's thinking blocks) is not recorded: replay never sends anything to
a provider, so it is not needed. Recordings contain prompts and file contents: the recording file stays on
your computer unless you share it, but those prompts were sent to the model provider when the run was
recorded. Values of configured secret environment variables are redacted before writing.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Literal

from ..errors import ContractError, ModelError, ReplayDiverged
from ..pricing import ModelUsage
from ..redaction import Redactor
from .base import (
    AssistantMessage,
    ModelAdapter,
    ModelRequest,
    ModelResponse,
    ModelTimeout,
    ToolCall,
    ToolResultsMessage,
    UserMessage,
)

FORMAT = "1"
MAX_RECORDING_BYTES = 50_000_000
EXTRA_KINDS = ("mcp_server", "mcp_call", "memory_call", "approval", "child_run", "sandbox_run")


# --------------------------------------------------------------------------------- serialisation


def _call(c: ToolCall) -> dict[str, Any]:
    return {"id": c.id, "name": c.name, "arguments": c.arguments}


def _usage(u: ModelUsage) -> dict[str, Any]:
    return {"model": u.model, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens}


def normalize_request(request: ModelRequest) -> dict[str, Any]:
    """Everything the model is shown, in a stable, provider-neutral, JSON-ready form."""
    messages: list[dict[str, Any]] = []
    for m in request.messages:
        if isinstance(m, UserMessage):
            messages.append({"role": "user", "text": m.text})
        elif isinstance(m, AssistantMessage):
            messages.append(
                {
                    "role": "assistant",
                    "text": m.text,
                    "tool_calls": [_call(c) for c in m.tool_calls],
                }
            )
        elif isinstance(m, ToolResultsMessage):
            messages.append(
                {
                    "role": "tool_results",
                    "results": [
                        {"call_id": r.call_id, "content": r.content, "is_error": r.is_error}
                        for r in m.results
                    ],
                    **({"note": m.note} if m.note else {}),
                }
            )
    return {
        "system": request.system,
        "messages": messages,
        "tools": [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in request.tools
        ],
        "max_output_tokens": request.max_output_tokens,
    }


def request_hash(normalized: dict[str, Any]) -> str:
    canonical = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def response_to_dict(r: ModelResponse) -> dict[str, Any]:
    return {
        "text": r.text,
        "tool_calls": [_call(c) for c in r.tool_calls],
        "stop_reason": r.stop_reason,
        "usage": [_usage(u) for u in r.usage],
        "served_by": r.served_by,
        "refusal_category": r.refusal_category,
        "request_id": r.request_id,
        "extra": json.loads(json.dumps(r.extra, default=str)),
    }


def response_from_dict(d: dict[str, Any]) -> ModelResponse:
    return ModelResponse(
        text=str(d.get("text", "")),
        tool_calls=tuple(
            ToolCall(id=str(c["id"]), name=str(c["name"]), arguments=c.get("arguments"))
            for c in d["tool_calls"]
        ),
        stop_reason=d["stop_reason"],
        usage=tuple(
            ModelUsage(
                model=str(u["model"]),
                input_tokens=int(u["input_tokens"]),
                output_tokens=int(u["output_tokens"]),
            )
            for u in d["usage"]
        ),
        served_by=str(d["served_by"]),
        refusal_category=d.get("refusal_category"),
        request_id=d.get("request_id"),
        extra=dict(d.get("extra") or {}),
    )


def first_difference(recorded: Any, now: Any, path: str = "request") -> str | None:
    """A short, human-readable description of the first place two JSON values differ, or None."""
    if isinstance(recorded, dict) and isinstance(now, dict):
        for key in sorted(set(recorded) | set(now)):
            if key not in now:
                return f"{path}.{key} is missing now"
            if key not in recorded:
                return f"{path}.{key} is new"
            found = first_difference(recorded[key], now[key], f"{path}.{key}")
            if found:
                return found
        return None
    if isinstance(recorded, list) and isinstance(now, list):
        for i, (a, b) in enumerate(zip(recorded, now, strict=False)):
            found = first_difference(a, b, f"{path}[{i}]")
            if found:
                return found
        if len(recorded) != len(now):
            return f"{path} had {len(recorded)} item(s) when recorded, {len(now)} now"
        return None
    if recorded != now:
        return f"{path} differs: recorded {_short(recorded)}, now {_short(now)}"
    return None


def _short(value: Any, limit: int = 120) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


# ------------------------------------------------------------------------------------- recording


class RecordingAdapter(ModelAdapter):
    """Wraps a real adapter and writes every call to a recording file as it happens (so a crash keeps
    everything up to that point)."""

    def __init__(
        self,
        inner: ModelAdapter,
        path: Path,
        *,
        run_id: str,
        document_hashes: dict[str, str] | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        self.inner = inner
        self.provider = inner.provider
        self.model = inner.model
        self.path = path
        self.redactor = redactor or Redactor()
        self.turn = 0
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        from .. import __version__

        self._write(
            {
                "orbis_recording": FORMAT,
                "orbis_version": __version__,
                "provider": inner.provider,
                "model": inner.model,
                "fallback_models": list(inner.fallback_models()),
                "run_id": run_id,
                "document_hashes": document_hashes or {},
                "tells_limits": True,  # the agent hears when few of its turns are left (since 0.7.0)
                "checks_at_limits": True,  # a limit ends the run with a check of the work (since 0.9.0)
                "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
            mode="w",
        )

    def fallback_models(self) -> tuple[str, ...]:
        return self.inner.fallback_models()

    def for_child(self, agent: str, piece: str | None = None) -> ModelAdapter | None:
        return (
            self.inner.for_child(agent, piece) if piece else self.inner.for_child(agent)
        )  # the harness records the child, then embeds that recording

    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        self.turn += 1
        normalized = normalize_request(request)
        entry: dict[str, Any] = {
            "turn": self.turn,
            "request_hash": request_hash(normalized),
            "request": normalized,
        }
        try:
            response = self.inner.complete(request, timeout=timeout)
        except ModelTimeout as exc:
            self._write({**entry, "error": {"kind": "timeout", "message": str(exc)}})
            raise
        except ModelError as exc:
            self._write({**entry, "error": {"kind": "error", "message": str(exc)}})
            raise
        self._write({**entry, "response": response_to_dict(response)})
        return response

    def record_extra(self, kind: str, body: dict[str, Any]) -> None:
        """Save something other than a model call that replay needs (see EXTRA_KINDS)."""
        assert kind in EXTRA_KINDS
        self._write({kind: body})

    def _write(self, obj: dict[str, Any], mode: str = "a") -> None:
        line = json.dumps(self.redactor.value(obj), ensure_ascii=False, default=str)
        with self._lock, self.path.open(mode, encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")


# ---------------------------------------------------------------------------------------- replay


class ReplayAdapter(ModelAdapter):
    """Serves a recording's responses in order. Never contacts a provider and costs nothing."""

    def __init__(
        self,
        header: dict[str, Any],
        turns: list[dict[str, Any]],
        *,
        mode: Literal["strict", "lenient"] = "strict",
        source: str = "recording",
        extras: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.header = header
        self.turns = turns
        self.extras = {kind: list((extras or {}).get(kind, [])) for kind in EXTRA_KINDS}
        self.mode = mode
        self.source = source
        self.provider = str(header["provider"])
        self.model = str(header["model"])
        self.tells_limits = header.get("tells_limits") is True
        self.checks_at_limits = header.get("checks_at_limits") is True
        self.served = 0
        self.children_left = list(self.extras["child_run"])
        self.children_served = 0
        self.divergences: list[str] = []

    @classmethod
    def from_file(cls, path: str | Path, *, mode: Literal["strict", "lenient"] = "strict") -> ReplayAdapter:
        p = Path(path)
        try:
            if p.stat().st_size > MAX_RECORDING_BYTES:
                raise ContractError(f"recording {p} is larger than {MAX_RECORDING_BYTES} bytes")
            lines = [ln for ln in p.read_text(encoding="utf-8").split("\n") if ln.strip()]
        except OSError as exc:
            raise ContractError(f"cannot read recording {p}: {exc.strerror or exc}") from None
        except UnicodeDecodeError as exc:
            raise ContractError(f"recording {p} is not UTF-8 text: {exc}") from None
        try:
            records = [json.loads(ln) for ln in lines]
        except (ValueError, RecursionError) as exc:
            raise ContractError(f"recording {p} is not valid JSON Lines: {exc}") from None
        return cls.from_records(records, mode=mode, source=str(p))

    @classmethod
    def from_records(
        cls, records: list[Any], *, mode: Literal["strict", "lenient"] = "strict", source: str = "recording"
    ) -> ReplayAdapter:
        p = source
        if not records or not isinstance(records[0], dict) or records[0].get("orbis_recording") != FORMAT:
            raise ContractError(f"{p} is not an ORBIS recording (format {FORMAT})")
        header, turns = records[0], []
        if "provider" not in header or "model" not in header:
            raise ContractError(f"recording {p} is damaged: the first line has no provider or model")
        if not isinstance(header.get("fallback_models") or [], list):
            raise ContractError(f"recording {p} is damaged: fallback_models is not a list")
        extras: dict[str, list[dict[str, Any]]] = {kind: [] for kind in EXTRA_KINDS}
        for line_no, rec in enumerate(records[1:], start=2):
            kind = next(iter(rec)) if isinstance(rec, dict) and len(rec) == 1 else None
            if kind in EXTRA_KINDS and isinstance(rec[kind], dict):
                extras[kind].append(rec[kind])
            elif isinstance(rec, dict) and "turn" in rec:
                turns.append(rec)
            else:
                raise ContractError(f"recording {p} is damaged at line {line_no}")
        for i, t in enumerate(turns, start=1):
            if not isinstance(t, dict) or t.get("turn") != i or "request_hash" not in t:
                raise ContractError(f"recording {p} is damaged at turn {i}")
            if "error" in t and not isinstance(t["error"], dict):
                raise ContractError(f"recording {p} is damaged at turn {i}: the error is not an object")
            if ("response" in t) == ("error" in t):
                raise ContractError(f"recording {p} turn {i} must have exactly one of response or error")
        return cls(header, turns, mode=mode, source=p, extras=extras)

    def fallback_models(self) -> tuple[str, ...]:
        return tuple(self.header.get("fallback_models") or ())

    def for_child(self, agent: str, piece: str | None = None) -> ReplayAdapter:
        n = self.children_served
        self.children_served += 1
        recorded = next((c for c in self.children_left if c.get("piece") == piece), None)
        if recorded is None or recorded.get("agent") != agent:
            had = f"{recorded.get('agent')!r}" if recorded is not None else "none"
            of = f" for the piece {piece!r}" if piece else ""
            raise ReplayDiverged(f"replay diverged at child run {n + 1}{of}: recorded {had}, now {agent!r}")
        self.children_left.remove(recorded)
        records = recorded.get("records")
        if not isinstance(records, list):
            raise ReplayDiverged(f"recording child run {n + 1} has no valid recording")
        return ReplayAdapter.from_records(records, mode=self.mode, source=f"{self.source} (child {n + 1})")

    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        index = self.served
        self.served += 1
        if index >= len(self.turns):
            raise ModelError(
                f"replay diverged at turn {index + 1}: the recording has only {len(self.turns)} turn(s)"
            )
        turn = self.turns[index]
        normalized = normalize_request(request)
        if request_hash(normalized) != turn["request_hash"]:
            where = first_difference(turn.get("request"), normalized) or "the request differs"
            message = f"replay diverged at turn {index + 1}: {where}"
            if self.mode == "strict":
                raise ModelError(message)
            self.divergences.append(message)
        if "error" in turn:
            err = turn["error"]
            text = f"(replayed) {err.get('message', '')}"
            raise ModelTimeout(text) if err.get("kind") == "timeout" else ModelError(text)
        try:
            return response_from_dict(turn["response"])
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ModelError(f"recording turn {index + 1} has an invalid response: {exc}") from None
