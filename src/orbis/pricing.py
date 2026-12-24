"""Model price table and cost estimation.

Prices are list prices in US dollars per million tokens. They go out of date: every run records the
prices it used, and operators can override or extend the table in their harness policy.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

PRICES_AS_OF = "2026-11-03"

# key: "provider/model" -> (input $/MTok, output $/MTok)
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "anthropic/claude-fable-5-2": (8.00, 40.00),
    "anthropic/claude-opus-5-5": (4.00, 20.00),
    "anthropic/claude-opus-5": (5.00, 25.00),
    "anthropic/claude-opus-4-8": (5.00, 25.00),
    "anthropic/claude-sonnet-5-5": (2.00, 10.00),
    "anthropic/claude-sonnet-5": (2.00, 10.00),
    "anthropic/claude-haiku-5-5": (0.10, 0.50),
    # The scripted adapter is offline and free.
    "scripted/scripted": (0.0, 0.0),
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
            rate_in, rate_out = known
        else:
            same_provider = [v for k, v in prices.items() if k.startswith(provider + "/")]
            if not same_provider:
                raise KeyError(price_key(provider, item.model))
            rate_in = max(v[0] for v in same_provider)
            rate_out = max(v[1] for v in same_provider)
            conservative = True
        total += item.input_tokens * rate_in / 1_000_000 + item.output_tokens * rate_out / 1_000_000
    return CostEstimate(usd=total, conservative=conservative)


def attempt_rates(
    prices: Mapping[str, tuple[float, float]], provider: str, model: str, fallbacks: Sequence[str] = ()
) -> list[tuple[float, float]]:
    """Per-million-token (input, output) rates for every attempt one call could bill: the model itself, plus
    the most expensive possible fallback if the adapter declares any."""
    primary = lookup_price(prices, provider, model)
    if primary is None:
        raise KeyError(price_key(provider, model))  # governance rejects runs whose model has no price
    rates = [primary]
    if fallbacks:
        own = [v for k, v in prices.items() if k.startswith(provider + "/")]
        top = (max(v[0] for v in own), max(v[1] for v in own))
        candidates = [lookup_price(prices, provider, m) or top for m in fallbacks]
        rates.append((max(r[0] for r in candidates), max(r[1] for r in candidates)))
    return rates


def reply_caps(
    rates: Sequence[tuple[float, float]], context: int, tokens_left: int, cost_left: float
) -> tuple[float, float]:
    """The longest replies that ``tokens_left`` and ``cost_left`` allow, if every attempt reads ``context``
    tokens and writes a full-length reply. Negative: not even the request fits. A free model has no cap by
    cost."""
    n = len(rates)
    token_cap = (tokens_left - n * context) // n
    input_cost = context * sum(r[0] for r in rates) / 1_000_000
    output_rate = sum(r[1] for r in rates) / 1_000_000
    if output_rate > 0:
        return token_cap, int((cost_left - input_cost) / output_rate)
    return token_cap, float("inf") if input_cost <= cost_left else -1
