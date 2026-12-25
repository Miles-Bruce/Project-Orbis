"""Provider-neutral model interface.

The harness only ever sees these types. Everything specific to one provider (SDKs, wire formats,
quirks) lives in that provider's adapter module, so swapping providers never touches the harness.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

from ..errors import ModelError
from ..pricing import ModelUsage

StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "other"]


class ModelTimeout(ModelError):
    """The model did not answer within the time available."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: Any  # normally a dict; validated by the harness, never trusted


@dataclass(frozen=True)
class UserMessage:
    text: str


@dataclass(frozen=True)
class AssistantMessage:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    # Opaque provider data needed to replay this turn faithfully (e.g. thinking blocks). Only the
    # adapter that produced it may interpret it.
    provider_content: Any = None


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class ToolResultsMessage:
    results: tuple[ToolResult, ...]
    note: str = ""  # from ORBIS itself, so it is kept apart from the results, which are untrusted data


Message = UserMessage | AssistantMessage | ToolResultsMessage


@dataclass(frozen=True)
class ModelRequest:
    system: str
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...]
    max_output_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    text: str
    tool_calls: tuple[ToolCall, ...]
    stop_reason: StopReason
    usage: tuple[ModelUsage, ...]  # one entry per model that did work (fallbacks add entries)
    served_by: str  # the model that produced the returned message
    provider_content: Any = None
    refusal_category: str | None = None
    request_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def input_tokens(self) -> int:
        return sum(u.input_tokens for u in self.usage)

    @property
    def output_tokens(self) -> int:
        return sum(u.output_tokens for u in self.usage)

    def as_message(self) -> AssistantMessage:
        return AssistantMessage(self.text, self.tool_calls, self.provider_content)


class ModelAdapter(ABC):
    """One model from one provider. Implementations must be safe to call repeatedly."""

    provider: str
    model: str

    @abstractmethod
    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        """Return the model's next turn, or raise ModelError / ModelTimeout."""

    def fallback_models(self) -> tuple[str, ...]:
        """Models that may make one extra, separately billed attempt within a single call (for example a
        provider-side refusal fallback). The harness budgets for the most expensive of them before each
        call. A name missing from the price table is budgeted at the provider's highest known rate."""
        return ()

    def for_child(self, agent: str, piece: str | None = None) -> ModelAdapter | None:
        """The adapter for a child run of ``agent`` started by this adapter's run (M4). None: the child uses
        the model its own agent file names. Scripts and recordings answer from their own content.
        ``piece`` names the piece of a created team (M8), whose agents start in no fixed order."""
        return None
