"""Model price table and cost estimation.

Prices are list prices in US dollars per million tokens. They go out of date: every run records the
prices it used, and operators can override or extend the table in their harness policy.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

PRICES_AS_OF = "2026-12-24"

# key: "provider/model" -> (input $/MTok, output $/MTok)
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "anthropic/claude-fable-5-2": (8.00, 40.00),
    "anthropic/claude-fable-5-1": (10.00, 50.00),
    "anthropic/claude-opus-5-6": (4.00, 20.00),
    "anthropic/claude-opus-5-5": (4.00, 20.00),
    "anthropic/claude-opus-5": (5.00, 25.00),
    "anthropic/claude-opus-4-8": (5.00, 25.00),
    "anthropic/claude-sonnet-5-6": (2.00, 10.00),
    "anthropic/claude-sonnet-5-5": (2.00, 10.00),
    "anthropic/claude-sonnet-5": (2.00, 10.00),
    "anthropic/claude-haiku-5-5": (0.10, 0.50),
    # The scripted adapter is offline and free.
    "scripted/scripted": (0.0, 0.0),
}

# key: "provider/model" -> (tokens, factor): a request that reads more tokens than this costs factor times as
# much, all of it. A price that the operator set is multiplied too.
LONG_PROMPTS: dict[str, tuple[int, float]] = {
    "anthropic/claude-haiku-5-5": (100_000, 5.0),
}


@dataclass(frozen=True)
class ModelUsage:
    """Token usage attributed to one model (one response can involve several, e.g. a fallback)."""

    model: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class CostEstimate:
    usd: float
    conservative: bool  # True if an unknown model was priced at the provider's highest known rate


def price_key(provider: str, model: str) -> str:
    return f"{provider}/{model}"


def lookup_price(
    prices: Mapping[str, tuple[float, float]], provider: str, model: str
) -> tuple[float, float] | None:
    """The exact 'provider/model' price, else the operator's 'provider/*' price, else None."""
    exact = prices.get(price_key(provider, model))
    return exact if exact is not None else prices.get(f"{provider}/*")


def rate_for(rate: tuple[float, float], provider: str, model: str, input_tokens: int) -> tuple[float, float]:
    """The rate one request really pays: a few models cost more once the prompt is long."""
    most, factor = LONG_PROMPTS.get(price_key(provider, model), (input_tokens, 1.0))
    return (rate[0] * factor, rate[1] * factor) if input_tokens > most else rate


def estimate_cost(
    prices: Mapping[str, tuple[float, float]],
    provider: str,
    usage: Iterable[ModelUsage],
) -> CostEstimate:
    """Estimate cost in USD. Never under-estimates silently: unknown models get the highest known rate
    for the same provider and the estimate is flagged as conservative. If the provider has no known
    prices at all, raises KeyError (the caller decides how to fail closed)."""
    total = 0.0
    conservative = False
    for item in usage:
        known = lookup_price(prices, provider, item.model)
        if known is not None:
            rate_in, rate_out = rate_for(known, provider, item.model, item.input_tokens)
        else:
            same_provider = [v for k, v in prices.items() if k.startswith(provider + "/")]
            if not same_provider:
                raise KeyError(price_key(provider, item.model))
            rate_in = max(v[0] for v in same_provider)
            rate_out = max(v[1] for v in same_provider)
            conservative = True
        total += item.input_tokens * rate_in / 1_000_000 + item.output_tokens * rate_out / 1_000_000
    return CostEstimate(usd=total, conservative=conservative)
