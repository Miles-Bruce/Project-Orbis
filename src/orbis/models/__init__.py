"""Model adapters. Provider-specific code lives only in this package."""

from __future__ import annotations

from ..contracts import ModelSpec
from ..errors import ContractError
from .base import (
    AssistantMessage,
    Message,
    ModelAdapter,
    ModelRequest,
    ModelResponse,
    ModelTimeout,
    ToolCall,
    ToolResult,
    ToolResultsMessage,
    ToolSpec,
    UserMessage,
)
from .scripted import ScriptedAdapter

PROVIDERS = ("anthropic", "scripted")

__all__ = [
    "PROVIDERS",
    "AssistantMessage",
    "Message",
    "ModelAdapter",
    "ModelRequest",
    "ModelResponse",
    "ModelTimeout",
    "ScriptedAdapter",
    "ToolCall",
    "ToolResult",
    "ToolResultsMessage",
    "ToolSpec",
    "UserMessage",
    "create_adapter",
]


def create_adapter(spec: ModelSpec) -> ModelAdapter:
    """Build the adapter an agent genome asks for."""
    if spec.provider == "anthropic":
        from .anthropic_adapter import AnthropicAdapter

        known = {"effort", "fallbacks"}
        unknown = sorted(set(spec.options) - known)
        if unknown:
            raise ContractError(f"unknown anthropic model options {unknown}; known: {sorted(known)}")
        effort = spec.options.get("effort", "medium")
        fallbacks = spec.options.get("fallbacks", "default")
        if fallbacks not in ("default", "off"):
            raise ContractError("model.options.fallbacks must be 'default' or 'off'")
        return AnthropicAdapter(
            spec.model,
            effort=None if effort in ("", "none") else str(effort),
            fallbacks=fallbacks == "default",
        )
    if spec.provider == "scripted":
        raise ContractError(
            "provider 'scripted' replays a script file: pass --script PATH (CLI) or a ScriptedAdapter"
        )
    raise ContractError(f"unknown model provider {spec.provider!r}; available: {', '.join(PROVIDERS)}")
