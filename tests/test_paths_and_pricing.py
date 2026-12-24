from __future__ import annotations

import pytest

from orbis.paths import normalize_relative_path
from orbis.pricing import DEFAULT_PRICES, ModelUsage, estimate_cost


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("a.txt", "a.txt"), ("./a.txt", "a.txt"), ("dir/sub/file.md", "dir/sub/file.md")],
)
def test_good_paths(raw: str, expected: str) -> None:
    assert normalize_relative_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "/abs",
        "../up",
        "a/../../b",
        "a/..",
        "C:/windows",
        "c:file",
        "file.txt:stream",
        "a\\b",
        "dir/",
        "a//b",
        ".",
        "NUL",
        "con.txt",
        "dir/COM1.log",
        "LPT9",
        "trailing.",
        "trailing ",
        "bad?.txt",
        "line\nbreak",
        "x" * 300,
        "/".join(["d"] * 20),
    ],
)
def test_bad_paths(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_relative_path(raw)


def test_cost_known_model() -> None:
    est = estimate_cost(
        DEFAULT_PRICES,
        "anthropic",
        [ModelUsage("claude-opus-5-5", input_tokens=1_000_000, output_tokens=100_000)],
    )
    assert est.usd == pytest.approx(4.0 + 2.0)
    assert not est.conservative


def test_a_long_prompt_costs_more_on_some_models() -> None:
    def usd(model: str, tokens: int) -> float:
        return estimate_cost(DEFAULT_PRICES, "anthropic", [ModelUsage(model, tokens, 1_000)]).usd

    assert usd("claude-haiku-5-5", 100_000) == pytest.approx(0.01 + 0.0005)
    assert usd("claude-haiku-5-5", 100_001) == pytest.approx(0.0500005 + 0.0025)
    assert usd("claude-opus-5-6", 900_000) == pytest.approx(3.6 + 0.02)


def test_every_claude_model_that_can_step_in_has_a_price() -> None:
    from orbis.models.anthropic_adapter import FALLBACK_TARGETS

    named = set(FALLBACK_TARGETS) | {m for targets in FALLBACK_TARGETS.values() for m in targets}
    assert {f"anthropic/{m}" for m in named} <= set(DEFAULT_PRICES)


def test_cost_unknown_model_priced_conservatively() -> None:
    est = estimate_cost(DEFAULT_PRICES, "anthropic", [ModelUsage("claude-future", 1_000_000, 0)])
    highest_input = max(v[0] for k, v in DEFAULT_PRICES.items() if k.startswith("anthropic/"))
    assert est.usd == pytest.approx(highest_input)
    assert est.conservative


def test_cost_unknown_provider_raises() -> None:
    with pytest.raises(KeyError):
        estimate_cost(DEFAULT_PRICES, "nobody", [ModelUsage("m", 1, 1)])
