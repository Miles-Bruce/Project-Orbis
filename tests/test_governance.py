from __future__ import annotations

from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from orbis.contracts import HarnessPolicy
from orbis.errors import PolicyViolation
from orbis.governance import authorize, resolve_plan
from orbis.tools import Tool, ToolContext, ToolOutcome, ToolRegistry, default_registry

from .conftest import make_genome, make_task


def _plan(task: Any = None, genome: Any = None, policy: Any = None, registry: Any = None, **kw: Any):  # type: ignore[no-untyped-def]
    return resolve_plan(
        task or make_task(),
        genome or make_genome(),
        policy or HarnessPolicy(),
        registry or default_registry(),
        provider=kw.get("provider", "scripted"),
        model=kw.get("model", "scripted"),
    )


def test_effective_tools_are_the_intersection() -> None:
    plan = _plan(task=make_task(allowed_tools=["write_file"]))
    assert plan.tools == ("write_file",)
    plan = _plan(genome=make_genome(tools=["read_file"]), task=make_task(allowed_tools=["write_file"]))
    assert plan.tools == ()
    assert any("write_file" in n for n in plan.notes)
    plan = _plan(policy=HarnessPolicy(allowed_tools=["read_file"]))
    assert plan.tools == ("read_file",)


def test_unknown_tool_rejects_the_run() -> None:
    with pytest.raises(PolicyViolation, match="unknown tool"):
        _plan(task=make_task(allowed_tools=["run_shell"]))


def test_limits_take_the_minimum_then_defaults() -> None:
    plan = _plan(
        task=make_task(limits={"max_steps": 7, "max_cost_usd": 0.2}),
        genome=make_genome(limits={"max_steps": 4}),
    )
    assert plan.limits.max_steps == 4
    assert plan.limits.max_cost_usd == 0.2
    assert plan.limits.max_tool_calls == HarnessPolicy().defaults.max_tool_calls


def test_limits_above_ceiling_are_rejected_not_clamped() -> None:
    with pytest.raises(PolicyViolation, match=r"task limits\.max_steps = 1000 exceeds"):
        _plan(task=make_task(limits={"max_steps": 1000}))
    with pytest.raises(PolicyViolation, match=r"genome limits\.max_cost_usd"):
        _plan(genome=make_genome(limits={"max_cost_usd": 999}))


def test_unknown_price_fails_closed() -> None:
    with pytest.raises(PolicyViolation, match="no price is known"):
        _plan(provider="anthropic", model="claude-unknown-model")


def test_disallowed_provider_rejected() -> None:
    with pytest.raises(PolicyViolation, match="provider"):
        _plan(
            policy=HarnessPolicy(allowed_providers=["scripted"]),
            provider="anthropic",
            model="claude-opus-5-5",
        )


def test_min_verifiers_enforced() -> None:
    with pytest.raises(PolicyViolation, match="at least 2 verifier"):
        _plan(genome=make_genome(evaluation={"min_verifiers": 2}))


class _Empty(BaseModel):
    pass


class _Sensitive(Tool):
    name: ClassVar[str] = "send_email"
    description: ClassVar[str] = "Sends email."
    Input: ClassVar[type[BaseModel]] = _Empty
    risk = "sensitive"

    def run(self, args: Any, ctx: ToolContext) -> ToolOutcome:
        raise AssertionError("must never run")


def test_sensitive_tools_only_in_supervised_runs() -> None:
    registry = default_registry()
    registry.register(_Sensitive())
    task = make_task(allowed_tools=["send_email"], autonomy="supervised")
    plan = _plan(task=task, genome=make_genome(tools=["send_email"]), registry=registry)
    assert plan.tools == ("send_email",) and plan.autonomy == "supervised"
    with pytest.raises(PolicyViolation, match="only be used in a supervised run"):
        _plan(
            task=make_task(allowed_tools=["send_email"], autonomy="bounded"),
            genome=make_genome(tools=["send_email"], autonomy="bounded"),
            registry=registry,
        )


def test_supervised_wins_when_modes_differ() -> None:
    plan = _plan(task=make_task(autonomy="bounded"), genome=make_genome(autonomy="supervised"))
    assert plan.autonomy == "supervised"


def test_authorize() -> None:
    plan = _plan(task=make_task(allowed_tools=["write_file"]))
    assert authorize("write_file", plan) is None
    reason = authorize("read_file", plan)
    assert reason is not None and "not permitted" in reason


def test_registry_rejects_duplicates() -> None:
    registry = ToolRegistry()
    registry.register(_Sensitive())
    with pytest.raises(ValueError):
        registry.register(_Sensitive())
