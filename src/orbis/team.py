"""Agent teams (M4): the registry, who may use whom, and the rules a delegation must pass.

A team is one root task and the runs it causes. The rules (docs/milestone-4.md), all enforced in code:

- **Nothing by default.** The operator's policy lists the agents that can be used (``team.agents``) and who
  may hand work to whom (``team.delegates``).
- **Tools only shrink.** A child's tools must be allowed by its caller's task; memory can't be delegated.
- **One budget.** A child gets a slice of what its caller has left, and what it uses is charged to the caller,
  so every limit of the root task holds for the whole tree.
- **No loops.** No agent below itself in a chain, no identical delegation twice, a cap on depth and on runs.
- **A reviewer is independent.** It can't be an agent that works on the task, and the harness starts it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .contracts import AgentGenome, AgentReview, HarnessPolicy, TaskContract, load_genome
from .errors import ContractError
from .memory.agent_tools import MEMORY_TOOLS
from .pricing import lookup_price, price_key
from .tools import ToolRegistry

DELEGATE = "delegate"
CREATE_TEAM = "create_team"  # M8, see orbis.genesis
ASK_TEAMMATE = "ask_teammate"  # M11, see orbis.questions
PLANNER = "planner"  # whom agents name to ask the one who made the team; then no piece may be called this
REVIEW_TOOLS = ("read_file", "write_file")  # all a reviewer gets


class AgentRegistry:
    """The operator's named agents, loaded and checked before any run starts."""

    def __init__(self, agents: Mapping[str, AgentGenome] | None = None) -> None:
        self._agents = dict(agents or {})
        for name, genome in self._agents.items():
            if genome.name != name:
                raise ContractError(
                    f"team agent {name!r} is a file for an agent called {genome.name!r}; use the agent's own "
                    "name, because permissions are given by name"
                )

    @classmethod
    def load(cls, policy: HarnessPolicy, folder: Path) -> AgentRegistry:
        """Load every file in ``team.agents``; relative paths are relative to ``folder`` (the policy's)."""
        agents: dict[str, AgentGenome] = {}
        for name, path in (policy.team.agents if policy.team is not None else {}).items():
            file = Path(path).expanduser()
            try:
                agents[name] = load_genome(file if file.is_absolute() else folder / file)
            except ContractError as exc:
                raise ContractError(f"team agent {name!r}: {exc}") from None
        return cls(agents)

    def get(self, name: str) -> AgentGenome | None:
        return self._agents.get(name)

    def names(self) -> list[str]:
        return sorted(self._agents)


@dataclass(frozen=True)
class Lineage:
    """Where a child run comes from. ``None`` on a run means it is a root run, started by a person."""

    run_id: str  # the caller's run
    root_run_id: str
    depth: int  # 1 for a child of the root
    agents: tuple[str, ...]  # every agent above, root first
    kind: str  # "delegate", "review", or "piece" of a created team
    reason: str


@dataclass(frozen=True)
class TeamAccess:
    """The helpers a run may use: (name, purpose) pairs."""

    helpers: tuple[tuple[str, str], ...]

    def names(self) -> list[str]:
        return [name for name, _ in self.helpers]


def _permits(policy: HarnessPolicy, tool: str) -> bool:
    return policy.allowed_tools is None or tool in policy.allowed_tools


def resolve_team(
    task: TaskContract,
    genome: AgentGenome,
    policy: HarnessPolicy,
    registry: AgentRegistry | None,
    tools: Iterable[str],
    lineage: Lineage | None = None,
) -> tuple[TeamAccess | None, list[str]]:
    """The helpers this run may use, and why it can't start (empty if it can). Checked before the run starts,
    so nobody pays for work whose review or delegation could never happen."""
    problems: list[str] = []
    team = policy.team
    reviews = [v for v in task.verification if isinstance(v, AgentReview)]
    if reviews and lineage is not None:
        problems.append("a child task can't ask for an agent_review; only the root task can")
    for review in reviews:
        if team is None or review.agent not in team.agents:
            problems.append(
                f"agent_review asks for {review.agent!r}, which is not in the policy's team.agents"
            )
        elif (reviewer := registry.get(review.agent) if registry is not None else None) is None:
            problems.append(f"the agent file of reviewer {review.agent!r} is not loaded")
        elif missing := [t for t in REVIEW_TOOLS if t not in reviewer.tools or not _permits(policy, t)]:
            problems.append(
                f"reviewer {review.agent!r} needs {list(REVIEW_TOOLS)}; its agent file or the policy lacks "
                f"{missing}"
            )
        if review.agent == genome.name:
            problems.append(f"{review.agent!r} can't review its own work; name another agent")
    if DELEGATE not in tools:
        return None, problems
    if team is None:
        return None, [*problems, "the delegate tool needs the policy's team section"]
    depth = lineage.depth if lineage is not None else 0
    if depth >= team.max_depth:
        return None, [
            *problems,
            f"this run is at depth {depth}; the policy's team.max_depth is {team.max_depth}",
        ]
    above = {*(lineage.agents if lineage is not None else ()), genome.name}
    reviewers = {r.agent for r in reviews}
    helpers = []
    for name in team.delegates.get(genome.name, []):
        helper = registry.get(name) if registry is not None else None
        if helper is None:
            problems.append(f"the agent file of helper {name!r} is not loaded")
        elif name not in above and name not in reviewers:
            helpers.append((name, helper.purpose.strip()))
    if not helpers and not problems:
        problems.append(
            f"the delegate tool is granted, but {genome.name!r} has no helper it may use here "
            "(team.delegates in the policy, without agents already working above it or reviewing the task)"
        )
    return TeamAccess(tuple(helpers)), problems


@dataclass(frozen=True)
class QuestionAccess:
    """Whom an agent of a created team may ask (M11)."""

    pieces: tuple[str, ...]
    most: int


@dataclass(frozen=True)
class GenesisAccess:
    """What a planner may make a team from (M8)."""

    helpers: tuple[tuple[str, str], ...]  # existing agents it may use: (name, purpose)
    tools: tuple[str, ...]  # the most a created agent can have in this task
    max_agents: int


def resolve_genesis(
    task: TaskContract,
    genome: AgentGenome,
    policy: HarnessPolicy,
    registry: AgentRegistry | None,
    known: ToolRegistry,
    tools: Iterable[str],
    lineage: Lineage | None = None,
) -> tuple[GenesisAccess | None, list[str]]:
    """What a run granted ``create_team`` may create, and why it can't start (empty if it can)."""
    tools = list(tools)
    if CREATE_TEAM not in tools:
        return None, []
    genesis = policy.genesis
    if genesis is None:
        return None, ["the create_team tool needs the policy's genesis section"]
    problems: list[str] = []
    if lineage is not None:
        problems.append("only the first agent of a task can create a team")
    if genome.name not in genesis.planners:
        problems.append(f"{genome.name!r} is not one of the policy's genesis.planners")
    if DELEGATE in tools:
        problems.append("an agent can have the delegate tool or create_team, not both")
    template = genesis.template
    for name in template.tools:
        if name not in known:
            problems.append(f"genesis.template asks for the unknown tool {name!r}")
        elif name in (DELEGATE, CREATE_TEAM, ASK_TEAMMATE, *MEMORY_TOOLS) or known.get(name).risk != "low":
            problems.append(f"genesis.template can't have {name!r}: created agents get low-risk tools only")
    usable = tuple(t for t in template.tools if t in task.allowed_tools and _permits(policy, t))
    if not usable:
        problems.append("the task and the policy allow none of the tools in genesis.template")
    if genesis.max_questions and not _permits(policy, ASK_TEAMMATE):
        problems.append(f"genesis.max_questions needs {ASK_TEAMMATE!r} in the policy's allowed_tools")
    provider, model = template.model.provider, template.model.model
    if provider not in policy.allowed_providers:
        problems.append(f"genesis.template uses the model provider {provider!r}, which the policy forbids")
    if lookup_price(policy.price_table(), provider, model) is None:
        problems.append(f"no price is known for genesis.template's model {price_key(provider, model)}")
    reviewers = {v.agent for v in task.verification if isinstance(v, AgentReview)}
    helpers = []
    for name in policy.team.delegates.get(genome.name, []) if policy.team is not None else []:
        helper = registry.get(name) if registry is not None else None
        if helper is None:
            problems.append(f"the agent file of helper {name!r} is not loaded")
        elif name not in reviewers:
            helpers.append((name, helper.purpose.strip()))
    return GenesisAccess(tuple(helpers), usable, genesis.max_agents), problems
