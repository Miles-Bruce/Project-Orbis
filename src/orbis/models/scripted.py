"""A deterministic, offline "model" that replays pre-written turns.

Used by the test suite and for free demo runs. It is a full implementation of the adapter interface,
which keeps that interface honest: it cannot quietly grow provider-specific assumptions.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..errors import ContractError, ModelError
from ..pricing import ModelUsage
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

_TAKING = threading.Lock()  # agents that work at the same time share one list of turns (M11)


class ScriptToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    arguments: Any = Field(default_factory=dict)


class ScriptTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = ""
    tool_calls: list[ScriptToolCall] = Field(default_factory=list)
    stop_reason: Literal["end_turn", "tool_use", "max_tokens", "refusal", "other"] | None = None
    input_tokens: int | None = Field(None, ge=0)
    output_tokens: int | None = Field(None, ge=0)
    delay_seconds: float = Field(0.0, ge=0)
    refusal_category: str | None = None


class ScriptChild(BaseModel):
    """The turns of one child run (M4)."""

    model_config = ConfigDict(extra="forbid")
    agent: str
    piece: str | None = Field(
        None, description="For a created team (M8): the piece it works on. 'b?1' answers b's first question."
    )
    turns: list[ScriptTurn] = Field(min_length=1)


class Script(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orbis_script: Literal["1"]
    turns: list[ScriptTurn] = Field(min_length=1)
    children: list[ScriptChild] = Field(
        default_factory=list, description="Child runs of the whole team, in the order they start."
    )

    @field_validator("orbis_script", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> Any:
        return str(value) if isinstance(value, int) else value


def _estimate_tokens(chars: int) -> int:
    return max(1, chars // 4)


def _request_chars(request: ModelRequest) -> int:
    total = len(request.system) + sum(len(json.dumps(t.input_schema)) for t in request.tools)
    for msg in request.messages:
        if isinstance(msg, UserMessage):
            total += len(msg.text)
        elif isinstance(msg, AssistantMessage):
            total += len(msg.text) + sum(len(json.dumps(c.arguments)) for c in msg.tool_calls)
        elif isinstance(msg, ToolResultsMessage):
            total += sum(len(r.content) for r in msg.results) + len(msg.note)
    return total


class ScriptedAdapter(ModelAdapter):
    provider = "scripted"
    model = "scripted"

    def __init__(
        self,
        turns: list[ScriptTurn] | list[dict[str, Any]],
        *,
        on_request: Callable[[ModelRequest, int], None] | None = None,
        children: Sequence[ScriptChild | dict[str, Any]] = (),
    ) -> None:
        self.turns = [t if isinstance(t, ScriptTurn) else ScriptTurn.model_validate(t) for t in turns]
        self.on_request = on_request
        self.requests: list[ModelRequest] = []
        # Shared with the children's own adapters: one list, in starting order, for the whole team.
        self.children = [c if isinstance(c, ScriptChild) else ScriptChild.model_validate(c) for c in children]

    @classmethod
    def from_file(cls, path: str | Path) -> ScriptedAdapter:
        p = Path(path)
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
            script = Script.model_validate(data)
        except OSError as exc:
            raise ContractError(f"cannot read script {p}: {exc.strerror or exc}") from None
        except (
            yaml.YAMLError,
            ValueError,
            RecursionError,
        ) as exc:
            raise ContractError(f"invalid script {p}: {exc}") from None
        return cls(script.turns, children=script.children)

    def for_child(self, agent: str, piece: str | None = None) -> ScriptedAdapter:
        # A piece takes the first turns written for its id; any other child takes the next that name none.
        with _TAKING:
            n = next((i for i, c in enumerate(self.children) if c.piece == piece), None)
            if n is None:
                of = f"{agent!r}" + (f" for the piece {piece!r}" if piece else "")
                raise ModelError(f"the script has no turns for a child run of {of}")
            script = self.children.pop(n)
        if script.agent != agent:
            raise ModelError(f"the script's next child run is for {script.agent!r}, not {agent!r}")
        child = ScriptedAdapter(script.turns, on_request=self.on_request)
        child.children = self.children
        return child

    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        index = len(self.requests)
        self.requests.append(request)
        if self.on_request is not None:
            self.on_request(request, index)
        if index >= len(self.turns):
            raise ModelError(f"the script has no turn {index + 1} (it has {len(self.turns)})")
        turn = self.turns[index]
        if turn.delay_seconds:
            if turn.delay_seconds > timeout:
                time.sleep(max(timeout, 0))
                raise ModelTimeout(f"scripted turn took longer than the {timeout:.2f}s available")
            time.sleep(turn.delay_seconds)

        calls = tuple(
            ToolCall(id=f"call_{index + 1}_{i + 1}", name=c.name, arguments=c.arguments)
            for i, c in enumerate(turn.tool_calls)
        )
        stop = turn.stop_reason or ("tool_use" if calls else "end_turn")
        out_chars = len(turn.text) + sum(len(json.dumps(c.arguments)) for c in calls)
        output_tokens = turn.output_tokens if turn.output_tokens is not None else _estimate_tokens(out_chars)
        if output_tokens > request.max_output_tokens:
            # Like a real provider: the reply is cut off at the limit, and a cut-off tool call is lost.
            output_tokens, stop, calls = request.max_output_tokens, "max_tokens", ()
        usage = ModelUsage(
            model=self.model,
            input_tokens=(
                turn.input_tokens
                if turn.input_tokens is not None
                else _estimate_tokens(_request_chars(request))
            ),
            output_tokens=output_tokens,
        )
        return ModelResponse(
            text=turn.text,
            tool_calls=calls,
            stop_reason=stop,
            usage=(usage,),
            served_by=self.model,
            refusal_category=turn.refusal_category,
        )
