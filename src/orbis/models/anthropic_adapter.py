"""Claude models through Anthropic's official Python SDK (decision D-005).

This is the only module in ORBIS that imports the ``anthropic`` package.

Behaviour:
- Credentials are resolved by the SDK: ``ANTHROPIC_API_KEY``, ``ANTHROPIC_AUTH_TOKEN``, or a profile
  created with ``ant auth login``. ORBIS never reads or stores the key itself.
- Server-side refusal fallback is on by default (decision D-008): if a model declines for safety
  reasons, the API may re-run the request on a recommended fallback model. Cost is computed from the
  API's per-attempt usage, at each attempt's own model price.
- The assistant's full content (including thinking blocks) is passed back unchanged on later turns.
"""

from __future__ import annotations

from typing import Any

from ..errors import ModelError
from ..pricing import ModelUsage
from .base import (
    AssistantMessage,
    Message,
    ModelAdapter,
    ModelRequest,
    ModelResponse,
    ModelTimeout,
    StopReason,
    ToolCall,
    ToolResultsMessage,
    UserMessage,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "refusal": "refusal",
}


# Documented server-side fallback targets per requested model (checked 2026-12-24). Anthropic says the
# list may grow; a model not listed here is budgeted at the highest known Anthropic price, and any
# model that actually answers is costed from the API's per-attempt usage either way.
FALLBACK_TARGETS: dict[str, tuple[str, ...]] = {
    "claude-opus-5-6": ("claude-opus-5-5", "claude-opus-5", "claude-opus-4-8"),
    "claude-opus-5-5": ("claude-opus-5", "claude-opus-4-8"),
    "claude-fable-5-2": ("claude-fable-5-1", "claude-opus-5", "claude-opus-4-8"),
    "claude-fable-5-1": ("claude-opus-5", "claude-opus-4-8"),
    "claude-opus-5": ("claude-opus-4-8",),
    "claude-sonnet-5-6": ("claude-sonnet-5-5", "claude-sonnet-5"),
    "claude-sonnet-5-5": ("claude-sonnet-5",),
    "claude-haiku-5-5": (),  # no server-side fallback for this model
}
UNLISTED_FALLBACK = "(unlisted fallback model)"


NO_CREDENTIALS = (
    "no Anthropic credentials found: set ANTHROPIC_API_KEY or run `ant auth login`. "
    "Without a key, try `orbis demo`, a --script, or a free local model"
)


def _has_credentials(client: Any) -> bool:
    """Newer versions of the SDK notice a missing key only at the first request, as a ``TypeError``."""
    names = {name.lower() for name in client.default_headers}
    return bool(
        {"x-api-key", "authorization"} & names
        or client.api_key
        or client.auth_token
        or getattr(client, "credentials", None)
    )


class AnthropicAdapter(ModelAdapter):
    provider = "anthropic"

    def __init__(
        self,
        model: str,
        *,
        effort: str | None = "medium",
        fallbacks: bool = True,
        max_retries: int = 2,
        client: Any = None,
    ) -> None:
        try:
            import anthropic
        except ImportError:
            raise ModelError(
                "the Anthropic adapter needs the 'anthropic' package: pip install 'project-orbis[anthropic]'"
            ) from None
        if effort is not None and effort not in EFFORT_LEVELS:
            raise ModelError(f"unknown effort {effort!r}; use one of {', '.join(EFFORT_LEVELS)}")
        self._sdk = anthropic
        self.model = model
        self.effort = effort
        self.fallbacks = fallbacks
        if client is None:
            try:
                client = anthropic.Anthropic(max_retries=max_retries)
            except anthropic.AnthropicError as exc:
                raise ModelError(f"{NO_CREDENTIALS} ({exc})") from None
            if not _has_credentials(client):
                raise ModelError(NO_CREDENTIALS)
        self.client = client

    def fallback_models(self) -> tuple[str, ...]:
        if not self.fallbacks:
            return ()
        return FALLBACK_TARGETS.get(self.model, (UNLISTED_FALLBACK,))

    # ------------------------------------------------------------------------------- wire format

    @staticmethod
    def _message(msg: Message) -> dict[str, Any]:
        if isinstance(msg, UserMessage):
            return {"role": "user", "content": [{"type": "text", "text": msg.text}]}
        if isinstance(msg, AssistantMessage):
            if msg.provider_content is not None:
                return {"role": "assistant", "content": msg.provider_content}
            blocks: list[dict[str, Any]] = []
            if msg.text:
                blocks.append({"type": "text", "text": msg.text})
            blocks += [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments} for c in msg.tool_calls
            ]
            return {"role": "assistant", "content": blocks}
        if isinstance(msg, ToolResultsMessage):
            return {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": r.call_id,
                        "content": r.content,
                        "is_error": r.is_error,
                    }
                    for r in msg.results
                ]
                + ([{"type": "text", "text": msg.note}] if msg.note else []),
            }
        raise TypeError(f"unsupported message type {type(msg).__name__}")

    def build_params(self, request: ModelRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": request.max_output_tokens,
            "system": request.system,
            "messages": [self._message(m) for m in request.messages],
        }
        if request.tools:
            params["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in request.tools
            ]
        if self.effort is not None:
            params["output_config"] = {"effort": self.effort}
        return params

    # ------------------------------------------------------------------------------------- call

    def complete(self, request: ModelRequest, *, timeout: float) -> ModelResponse:
        sdk = self._sdk
        params = self.build_params(request)
        client = self.client.with_options(timeout=max(timeout, 1.0))
        try:
            if self.fallbacks:
                response = client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **params)
            else:
                response = client.messages.create(**params)
        except sdk.APITimeoutError:
            raise ModelTimeout("the Anthropic API did not answer in time") from None
        except sdk.AuthenticationError:
            raise ModelError(
                "Anthropic authentication failed: run `ant auth login` or check ANTHROPIC_API_KEY"
            ) from None
        except sdk.PermissionDeniedError as exc:
            raise ModelError(f"Anthropic permission denied: {exc.message}") from None
        except sdk.NotFoundError as exc:
            raise ModelError(f"model or endpoint not found ({self.model}): {exc.message}") from None
        except sdk.RateLimitError:
            raise ModelError("Anthropic rate limit reached (after retries); try again later") from None
        except sdk.BadRequestError as exc:
            raise ModelError(f"Anthropic rejected the request: {exc.message}") from None
        except sdk.APIStatusError as exc:
            raise ModelError(f"Anthropic API error {exc.status_code}: {exc.message}") from None
        except sdk.APIConnectionError:
            raise ModelError("could not reach the Anthropic API (network error)") from None
        return self._parse(response)

    def _parse(self, response: Any) -> ModelResponse:
        content = list(response.content)
        text = "".join(b.text for b in content if getattr(b, "type", None) == "text")
        calls = tuple(
            ToolCall(id=b.id, name=b.name, arguments=b.input)
            for b in content
            if getattr(b, "type", None) == "tool_use"
        )
        served_by = getattr(response, "model", None) or self.model
        stop = _STOP_REASONS.get(response.stop_reason or "", "other")

        usage: list[ModelUsage] = []
        iterations = getattr(response.usage, "iterations", None) or []
        sources = iterations if iterations else [response.usage]
        for item in sources:
            # Cache tokens are counted at the full input price: a deliberate over-estimate.
            input_tokens = (
                (item.input_tokens or 0)
                + (getattr(item, "cache_creation_input_tokens", None) or 0)
                + (getattr(item, "cache_read_input_tokens", None) or 0)
            )
            usage.append(
                ModelUsage(
                    model=getattr(item, "model", None) or served_by,
                    input_tokens=input_tokens,
                    output_tokens=item.output_tokens or 0,
                )
            )

        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None) if stop == "refusal" else None
        fallback_ran = any(getattr(i, "type", None) == "fallback_message" for i in iterations)
        return ModelResponse(
            text=text,
            tool_calls=calls,
            stop_reason=stop,
            usage=tuple(usage),
            served_by=served_by,
            provider_content=content,
            refusal_category=category,
            request_id=getattr(response, "_request_id", None),
            extra={"fallback_ran": fallback_ran, "raw_stop_reason": response.stop_reason},
        )
