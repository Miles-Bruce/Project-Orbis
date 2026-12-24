"""Governance (harness layer 7): decides what a run may do, in code.

Rules:
- Effective tools  = genome.tools ∩ task.allowed_tools ∩ policy.allowed_tools ∩ registered tools.
- Effective limits = the smallest value set by the task or genome, else the policy default.
- Any task or genome limit above the policy ceiling rejects the run (it is never silently clamped).
- A cost budget always applies; if the model's price is unknown the run is rejected (fail closed).
- Sensitive tools need a person to approve each call, so they are allowed only in supervised runs (where
  the harness asks; see approvals.py). A bounded run granted a sensitive tool is rejected.
- MCP tools exist only if the operator approved them in the policy, and are sensitive unless the operator
  marked them low risk. A server's own claims about its tools never lower the risk.
- Memory scopes = genome.memory_scope ∩ task.memory_scope (if set) ∩ policy.memory.agents[agent]. A run
  granted a memory tool with no scope to use it on (or memory_store with no writable scope) is rejected.
- Teams: helpers = policy.team.delegates[agent], without agents already above in the chain or reviewing the
  task. A run granted ``delegate`` with no helper, or asking for a review that can't happen, is rejected.
- Created agents (M8): only policy.genesis.planners may create them, from policy.genesis.template. They get
  low-risk tools only, and can't create or use agents themselves.
- Questions (M11): an agent of a created team may ask those whose work it builds on, if policy.genesis has
  max_questions. Nobody can grant ask_teammate in a file: the harness adds it.
- Programs (M9): run_python and the check program_output need policy.sandbox, and the box must be installed.
"""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import LIMIT_FIELDS, AgentGenome, HarnessPolicy, ResolvedLimits, TaskContract
from .errors import PolicyViolation
from .memory.agent_tools import MEMORY_TOOLS, MemoryAccess, memory_problems, resolve_access
from .pricing import lookup_price, price_key
from .programs import sandbox_problems
from .team import (
    ASK_TEAMMATE,
    CREATE_TEAM,
    AgentRegistry,
    GenesisAccess,
    Lineage,
    QuestionAccess,
    TeamAccess,
    resolve_genesis,
    resolve_team,
)
from .tools import ToolRegistry


@dataclass(frozen=True)
class RunPlan:
    tools: tuple[str, ...]
    limits: ResolvedLimits
    autonomy: str
    notes: tuple[str, ...] = ()
    memory: MemoryAccess | None = None  # the memory scopes the run may use (None: no memory)
    team: TeamAccess | None = None  # the helpers the run may use (None: it can't delegate)
    genesis: GenesisAccess | None = None  # what the run may create a team from (None: nothing)
    questions: QuestionAccess | None = None  # whom the run may ask (None: nobody)


def resolve_plan(
    task: TaskContract,
    genome: AgentGenome,
    policy: HarnessPolicy,
    registry: ToolRegistry,
    *,
    provider: str,
    model: str,
    agents: AgentRegistry | None = None,
    lineage: Lineage | None = None,
    teammates: tuple[str, ...] = (),
) -> RunPlan:
    errors: list[str] = []
    notes: list[str] = []

    if provider not in policy.allowed_providers:
        errors.append(f"model provider {provider!r} is not allowed by the harness policy")

    requested = set(task.allowed_tools) | set(genome.tools)
    unknown = sorted(t for t in requested if t not in registry)
    if unknown:
        errors.append(f"unknown tool(s) {unknown}; registered tools are {registry.names()}")
        if any(t.startswith("mcp__") for t in unknown):
            errors.append("MCP tools must be approved in the harness policy (mcp_servers.<server>.tools)")

    permitted = set(registry.names())
    if policy.allowed_tools is not None:
        permitted &= set(policy.allowed_tools)
    effective = sorted(set(genome.tools) & set(task.allowed_tools) & permitted)
    for name in sorted(set(task.allowed_tools) - set(effective)):
        if name in registry:
            notes.append(f"tool {name!r} allowed by the task but not granted (genome or policy)")
    autonomy = "supervised" if "supervised" in (task.autonomy, genome.autonomy) else "bounded"
    for name in effective:
        if registry.get(name).risk == "sensitive" and autonomy != "supervised":
            hint = (
                " (an operator can mark a read-only MCP tool 'risk: low' in the policy)"
                if name.startswith("mcp__")
                else " (or let teams start without asking: genesis.ask_first: false)"
                if name == CREATE_TEAM
                else ""
            )
            errors.append(
                f"tool {name!r} is sensitive: each call needs a person's approval, so it can only be used "
                f"in a supervised run, and this run is bounded{hint}"
            )

    values: dict[str, float | int] = {}
    for fname in LIMIT_FIELDS:
        ceiling = getattr(policy.ceilings, fname)
        candidates = []
        for source, source_limits in (("task", task.limits), ("genome", genome.limits)):
            value = getattr(source_limits, fname)
            if value is None:
                continue
            if value > ceiling:
                errors.append(f"{source} limits.{fname} = {value} exceeds the policy ceiling of {ceiling}")
            candidates.append(value)
        values[fname] = min(candidates) if candidates else getattr(policy.defaults, fname)
    limits = ResolvedLimits.model_validate(values)

    if len(task.verification) < genome.evaluation.min_verifiers:
        errors.append(
            f"agent requires at least {genome.evaluation.min_verifiers} verifier(s); "
            f"the task declares {len(task.verification)}"
        )

    if lookup_price(policy.price_table(), provider, model) is None:
        errors.append(
            f"no price is known for {price_key(provider, model)}, so the cost budget cannot be "
            "enforced; add a price to the harness policy"
        )

    memory, memory_notes = resolve_access(task, genome, policy)
    errors += memory_problems(effective, memory, policy)
    if not any(name in MEMORY_TOOLS for name in effective):
        memory = None  # scopes without a memory tool to use them grant nothing
    else:
        notes += memory_notes

    team, team_problems = resolve_team(task, genome, policy, agents, effective, lineage)
    errors += team_problems
    genesis, genesis_problems = resolve_genesis(task, genome, policy, agents, registry, effective, lineage)
    errors += genesis_problems

    errors += sandbox_problems(task, tuple(effective), policy)

    if ASK_TEAMMATE in requested:
        errors.append(f"{ASK_TEAMMATE} can't be granted in a file; see genesis.max_questions in the policy")
    questions = None
    if teammates and policy.genesis is not None and policy.genesis.max_questions:
        questions = QuestionAccess(teammates, policy.genesis.max_questions)
        effective = sorted([*effective, ASK_TEAMMATE])

    if errors:
        raise PolicyViolation("run rejected:\n  - " + "\n  - ".join(errors))

    return RunPlan(
        tools=tuple(effective),
        limits=limits,
        autonomy=autonomy,
        notes=tuple(notes),
        memory=memory,
        team=team,
        genesis=genesis,
        questions=questions,
    )


def authorize(name: str, plan: RunPlan) -> str | None:
    """Return None if the call is permitted, else the reason it is denied."""
    if name not in plan.tools:
        allowed = ", ".join(plan.tools) or "none"
        return f"tool {name!r} is not permitted for this task (permitted: {allowed})"
    return None
