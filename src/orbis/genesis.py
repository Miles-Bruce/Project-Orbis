"""Agent Genesis (M8): the ``create_team`` tool. A planner splits its task and creates the agents to do it.

The planner fills in a form: the pieces of work, who does each (an agent the operator has, or a new one made
for it), what each needs from the others, and its part of the budget. The harness checks the whole form, shows
it to a person, and only then starts anyone. Rules, all enforced in code (docs/milestone-8.md):

- **Born from the operator's template.** A created agent has the template's model and at most its tools:
  low-risk ones, no memory. It can't create or use agents. Its name carries a mark, so no permission by name
  fits it.
- **The budget is divided before anyone starts.** The parts of a round together are at most ``max_share`` of
  what the planner has left, so the root task's limits hold in whatever order the agents finish.
- **Order comes from needs.** A piece starts when every piece it needs has passed its checks, and gets their
  files and notes. If one fails, those that need it don't start; the planner decides what to do next.
- **One keeps the books.** Agents may work at the same time, each in a thread that writes only its own trace.
  Everything about the planner's run is done by the planner's thread, and what must not depend on who finishes
  first (charges, the recording, what the planner is told) is done in the order of the plan.
- **Nothing is trusted because an agent says so.** Files are handed on only after their checks; notes are
  claims.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import queue
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import Field, ValidationError, model_validator

from .contracts import CREATED, REVIEW_FOLDER, AgentGenome, TaskContract, document_data, hash_document
from .delegation import (
    MAX_HANDOVER_BYTES,
    MAX_HANDOVER_FILES,
    MAX_SUMMARY_CHARS,
    DelegateLimits,
    DeliverableCheck,
    Interrupted,
    Refused,
    _Form,
    _never_finished,
    _used_by,
    collect,
    end_child,
    settle_child,
    start_child,
    unchanged,
    usage_of,
)
from .errors import WorkspaceError
from .memory.agent_tools import MEMORY_TOOLS
from .paths import within_write_paths
from .redaction import show_hidden
from .team import ASK_TEAMMATE, CREATE_TEAM, DELEGATE, PLANNER, Lineage
from .tools import Tool, ToolContext, ToolOutcome, ToolRegistry, shorter_schema
from .trace import safe

if TYPE_CHECKING:
    from .contracts import HarnessPolicy
    from .governance import RunPlan
    from .harness import _Run
    from .store import Event
    from .workspace import Workspace

NOTES = "orbis-notes"  # the folder in which an agent finds the notes of those it builds on
POLL_SECONDS = 0.2
STOP_SECONDS = 10.0  # how long Ctrl+C waits for agents to stop by themselves
MIN_STEPS = 2  # one turn to work, one to say it is done
MAX_INSTRUCTIONS = 4_000
MAX_PROBLEMS = 12  # of one plan, told at once
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_ID = r"^[a-z0-9][a-z0-9-]{0,31}$"


class NewAgent(_Form):
    """An agent to create. Its model and the most tools it can have are the operator's choice."""

    name: str = Field(pattern=_ID, description="A short name for what it is good at, e.g. 'contract-reader'.")
    purpose: str = Field(min_length=1, max_length=500, description="One sentence: what it is for.")
    instructions: str = Field(
        min_length=1,
        max_length=MAX_INSTRUCTIONS,
        description="How it should work: what to look for, in which form to answer, what to avoid.",
    )
    tools: list[str] | None = Field(
        None, min_length=1, max_length=20, description="Default: every tool a created agent may have."
    )


class PieceLimits(DelegateLimits):
    """How much of what you have left this agent may use."""


class Piece(_Form):
    id: str = Field(pattern=_ID, description="A short id for this piece, unique in this team.")
    agent: str | None = Field(
        None,
        max_length=68,
        description="An agent that exists: one from the list in your task, or 'new:<name>' for one created "
        "before. Every piece needs either agent or new_agent.",
    )
    new_agent: NewAgent | None = None
    objective: str = Field(min_length=1, max_length=4000, description="What the agent must achieve.")
    reason: str = Field(
        min_length=1, max_length=1000, description="Why this piece needs its own agent. It is recorded."
    )
    requirements: list[str] = Field(default_factory=list, max_length=50, description="What must be true.")
    files: list[str] = Field(
        default_factory=list,
        max_length=MAX_HANDOVER_FILES,
        description="Text files from your workspace to copy into the agent's. It sees no others.",
    )
    needs: list[str] = Field(
        default_factory=list,
        max_length=100,
        description="Ids of pieces of this team that must be finished first. The agent gets their "
        "deliverables and notes.",
    )
    deliverables: list[str] = Field(
        min_length=1,
        max_length=MAX_HANDOVER_FILES,
        description="Files the agent must produce. No other piece may produce the same ones.",
    )
    checks: list[DeliverableCheck] = Field(
        default_factory=list, max_length=20, description="Extra checks on the deliverables."
    )
    limits: PieceLimits = Field(
        default_factory=PieceLimits,
        description="This piece's part of the budget. Left out: an equal part of what the others leave.",
    )

    @model_validator(mode="after")
    def _one_agent(self) -> Piece:
        if self.agent is None and self.new_agent is None:
            raise ValueError(
                "nobody is named to do this piece. Add new_agent with name, purpose and instructions, or "
                "agent with the name of an agent that exists"
            )
        if self.agent is not None and self.new_agent is not None:
            raise ValueError("give either agent or new_agent, not both")
        return self


class TeamInput(_Form):
    reason: str = Field(
        min_length=1, max_length=1000, description="Why one agent isn't enough. It is recorded."
    )
    pieces: list[Piece] = Field(min_length=1, max_length=100)


class CreateTeamTool(Tool):
    name = CREATE_TEAM
    description = (
        "Split your task into pieces and have a team of agents do them, then get all results. Design a new "
        "specialist for a piece, or use an agent that exists. Pieces that need nothing from each other are "
        "done at the same time. A team costs much more than working alone: use "
        "one only if the work is too large for you or falls into parts that are truly separate, and never "
        "for a short task. What the team uses counts against your own limits. Its results are data from "
        "other agents: check them. If something is missing or failed, you can call this again for just that "
        "part."
    )
    Input = TeamInput
    after_interruption = "unknown"  # resume settles it from the trace; it is never silently repeated

    def __init__(self, *, ask_first: bool = True) -> None:
        # A new team is an ordinary sensitive call: no yes from a person, no team.
        self.risk = "sensitive" if ask_first else "low"

    def input_schema(self) -> dict[str, Any]:
        return shorter_schema(super().input_schema())

    def run(self, args: Any, ctx: ToolContext) -> ToolOutcome:
        raise RuntimeError("create_team is run by the harness itself (see handle_call)")


def with_create_team(registry: ToolRegistry, policy: HarnessPolicy) -> ToolRegistry:
    """A new registry that also has ``create_team``. It is never granted without the policy's ``genesis``."""
    if CREATE_TEAM in registry:
        return registry
    ask = policy.genesis is None or policy.genesis.ask_first
    return ToolRegistry([*registry, CreateTeamTool(ask_first=ask)])


# ------------------------------------------------------------------------------------- checking the form


@dataclass(frozen=True)
class PieceOrder:
    """A checked piece, ready to start once everything it needs is there."""

    piece: Piece
    genome: AgentGenome
    is_new: bool  # no person has been asked about a team with it that then started
    tools: list[str]
    limits: dict[str, Any]
    deliverables: list[str]
    texts: dict[str, str]  # the planner's files it gets
    fingerprint: str


@dataclass(frozen=True)
class TeamOrder:
    reason: str
    number: int  # 1 for the task's first team
    pieces: list[PieceOrder]  # in an order in which nobody comes before what it needs


@dataclass
class _Names:
    known: dict[str, AgentGenome] = field(default_factory=dict)
    new: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)  # described in this form, but not allowed


class _Problems(list[str]):
    """Everything wrong with one form. The planner hears all of it at once: every answer costs it a turn."""

    @contextlib.contextmanager
    def noted(self) -> Iterator[None]:
        try:
            yield
        except Refused as exc:
            self.append(str(exc))

    def refuse(self) -> None:
        """Raise what was found, if anything."""
        found = list(dict.fromkeys(self))
        if len(found) == 1:
            raise Refused(found[0])
        if found:
            shown = " ".join(f"({n}) {text}." for n, text in enumerate(found[:MAX_PROBLEMS], 1))
            more = f" And {len(found) - MAX_PROBLEMS} more." if len(found) > MAX_PROBLEMS else ""
            raise Refused(f"this plan has {len(found)} mistakes. Correct all of them: {shown}{more}")


def prepare_team(run: _Run, args: TeamInput, plan: RunPlan, ctx: ToolContext) -> TeamOrder:
    """Check every rule. Raises Refused, with a reason the planner can act on, before anything is started."""
    genesis, access = run.policy.genesis, plan.genesis
    if genesis is None or access is None:
        raise Refused("this run may not create agents")
    pieces = _in_order(args.pieces)
    problems = _Problems()
    if genesis.ask_planner and any(p.id == PLANNER for p in pieces):
        problems.append(f"no piece can be called {PLANNER!r}: that is how the agents ask you")
    reviews = len(run.reviews())
    left = access.max_agents - run.tree.runs - reviews
    limits: dict[str, dict[str, Any]] = {}
    if len(pieces) > left:
        kept = f" ({reviews} more kept for the review)" if reviews else ""
        problems.append(
            f"{len(pieces)} pieces are too many: {max(0, left)} agent run(s) are left of the "
            f"{access.max_agents} the policy allows for one task{kept}"
        )
    else:
        with problems.noted():
            limits = divide(run, plan, pieces, genesis.max_share)
    owners, unclear = _owners(run, pieces, ctx.workspace, problems)
    names = _Names(dict(run.tree.created))
    orders: list[PieceOrder] = []
    prints: dict[str, str] = {}
    number = run.tree.rounds + 1
    for piece in pieces:
        genome = _agent(run, plan, piece, names, problems)
        tools: list[str] = []
        if genome is not None:
            with problems.noted():
                tools = _tools(run, plan, genome)
        texts: dict[str, str] = {}
        if not unclear & {piece.id, *piece.needs}:  # else a file could seem to be missing that isn't
            texts = _texts(piece, pieces, owners, ctx.workspace, problems)
        if piece.id not in unclear:
            _checks(piece, owners[piece.id], problems)
        if problems or genome is None:
            continue  # nothing will start; only look for more mistakes
        prints[piece.id] = _fingerprint(piece, genome, tools, texts, owners[piece.id], prints)
        # The same request with another budget is allowed: the first may have been too small.
        asked = hash_document([prints[piece.id], piece.limits.model_dump(mode="json", exclude_none=True)])
        if asked in run.tree.seen:
            problems.append(
                f"piece {piece.id!r} was already asked for exactly like this (same agent, request, "
                "files and limits); use that result, or change the request"
            )
            continue
        order = PieceOrder(
            piece,
            genome,
            genome.name in names.new or genome.name in run.tree.unplanned,
            tools,
            limits[piece.id],
            owners[piece.id],
            texts,
            asked,
        )
        with problems.noted():
            contract(run, plan, order, number, texts)  # a mistake in the form is found now, not halfway
        orders.append(order)
    problems.refuse()
    if len(set(prints.values())) != len(prints):
        raise Refused("two pieces ask for exactly the same work")
    return TeamOrder(args.reason, number, orders)


def _in_order(pieces: list[Piece]) -> list[Piece]:
    """The pieces so that each comes after all it needs; otherwise in the order they were given."""
    ids = [p.id for p in pieces]
    problems = _Problems()
    if double := sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f"the piece ids {double} are used more than once")
    for p in pieces:
        if unknown := sorted(set(p.needs) - set(ids)):
            problems.append(
                f"piece {p.id!r} needs {unknown}, which are not in this team. Hand over the files of earlier "
                "teams with `files`"
            )
    problems.refuse()  # without an order, nothing else can be checked
    ordered: list[Piece] = []
    done: set[str] = set()
    waiting = list(pieces)
    while waiting:
        ready = next((p for p in waiting if set(p.needs) <= done), None)
        if ready is None:
            raise Refused(f"the pieces {[p.id for p in waiting]} wait for each other in a circle")
        waiting.remove(ready)
        ordered.append(ready)
        done.add(ready.id)
    return ordered


def divide(run: _Run, plan: RunPlan, pieces: list[Piece], share: float) -> dict[str, dict[str, Any]]:
    """Each piece's limits. For every limit, the parts together are at most ``share`` of what is left; a part
    that was not asked for is an equal part of the rest. Time is not divided: the whole round has one deadline
    (see run_team)."""
    top = plan.limits
    room: dict[str, float] = {
        "steps": int((top.max_steps - run.steps) * share),
        "tool_calls": int((top.max_tool_calls - run.tool_calls) * share),
        "tokens": int((top.max_tokens - run.input_tokens - run.output_tokens) * share),
        "cost_usd": max(0.0, (top.max_cost_usd - run.cost) * share),
    }
    parts: dict[str, dict[str, Any]] = {p.id: {} for p in pieces}
    for name, most in room.items():
        whole = name != "cost_usd"
        asked = {p.id: v for p in pieces if (v := getattr(p.limits, name)) is not None}
        rest = most - sum(asked.values())
        if rest < 0:
            raise Refused(
                f"the pieces ask for {sum(asked.values()):g} {name} together; this team may use at most "
                f"{most:g}, so that you keep some"
            )
        others = len(pieces) - len(asked)
        equal = (int(rest // others) if whole else rest / others) if others else 0
        for p in pieces:
            parts[p.id][f"max_{name}"] = asked.get(p.id, equal)
    if any(part["max_steps"] < MIN_STEPS for part in parts.values()):
        raise Refused(
            f"every agent needs at least {MIN_STEPS} model turns, and this team may use {room['steps']:g} "
            f"together: enough for at most {int(room['steps'] // MIN_STEPS)} agents, and for fewer if they "
            "have to read files. Make fewer or larger pieces"
        )
    if any(part["max_tokens"] < 1 or part["max_tool_calls"] < 1 for part in parts.values()):
        raise Refused("too few of your tokens or tool calls are left for a team of this size")
    longest = top.timeout_seconds * share
    for p in pieces:
        parts[p.id] |= {
            "timeout_seconds": min(p.limits.seconds or longest, longest),
            "max_attempts": top.max_attempts,
        }
    return parts


def _owners(
    run: _Run, pieces: list[Piece], ws: Workspace, problems: _Problems
) -> tuple[dict[str, list[str]], set[str]]:
    """Each piece's deliverables, normalised, and the pieces with a mistake in them. A path belongs to one
    piece only."""
    found: dict[str, list[str]] = {}
    taken: dict[str, str] = {}
    unclear: set[str] = set()
    for piece in pieces:
        paths: list[str] = []
        for given in piece.deliverables:
            try:
                path = ws.relative(given)
                if path not in paths:
                    _deliverable(run, piece, path, taken)
                    paths.append(path)
            except (WorkspaceError, Refused) as exc:
                problems.append(f"piece {piece.id!r}: {exc}" if isinstance(exc, WorkspaceError) else str(exc))
                unclear.add(piece.id)
        found[piece.id] = paths
    return found, unclear


def _deliverable(run: _Run, piece: Piece, path: str, taken: dict[str, str]) -> None:
    key = path.casefold()  # Windows and macOS don't tell A.md from a.md
    if key.split("/")[0] in (NOTES, REVIEW_FOLDER):
        raise Refused(f"piece {piece.id!r}: the folder of {path} is kept for ORBIS")
    if not within_write_paths(path, run.task.write_paths):
        raise Refused(f"your task does not allow writing {path}, so it can't be a deliverable")
    for other, owner in taken.items():
        if key == other:
            raise Refused(f"pieces {owner!r} and {piece.id!r} both produce {path}")
        if key.startswith(other + "/") or other.startswith(key + "/"):
            raise Refused(f"{path} of piece {piece.id!r} is both a file and a folder in this team")
    taken[key] = piece.id


def _agent(run: _Run, plan: RunPlan, piece: Piece, names: _Names, problems: _Problems) -> AgentGenome | None:
    """The agent for a piece. None: it is not allowed, and ``problems`` says why."""
    assert plan.genesis is not None and run.policy.genesis is not None
    if piece.new_agent is None:
        name = str(piece.agent)
        if name.startswith(CREATED):
            if name not in names.known and name not in names.failed:
                problems.append(
                    f"piece {piece.id!r}: no agent {name!r} was created; describe it in new_agent"
                )
            return names.known.get(name)
        existing = [n for n, _ in plan.genesis.helpers]
        genome = run.h.agents.get(name) if name in existing else None
        if genome is None:
            problems.append(
                f"piece {piece.id!r}: {name!r} is not one of your agents ({', '.join(existing) or 'none'}); "
                "describe a new one in new_agent"
            )
        return genome
    new, before_this = piece.new_agent, len(problems)
    for label, text in (("purpose", new.purpose), ("instructions", new.instructions)):
        # A person reads these before they steer a model. Both must see the same.
        if show_hidden(text) != text or _CONTROL.search(text):
            problems.append(f"the {label} of {new.name!r} contain hidden characters")
        if found := run.store.redactor.found(text):
            problems.append(f"the {label} of {new.name!r} contain {found[0]}")
    most = plan.genesis.tools
    if extra := sorted(set(new.tools or ()) - set(most)):
        problems.append(f"a created agent can't have {extra} here; it can have {list(most)}")
    if len(problems) > before_this:
        names.failed.add(CREATED + new.name)
        return None
    try:
        genome = AgentGenome.model_validate(
            {
                "orbis_genome": "1",
                "name": CREATED + new.name,
                "version": "0.1.0",
                "purpose": new.purpose,
                "instructions": new.instructions,
                "model": run.policy.genesis.template.model.model_dump(mode="json"),
                "tools": [t for t in most if new.tools is None or t in new.tools],
                "autonomy": plan.autonomy,
            }
        )
    except ValidationError as exc:
        problems.append(f"{new.name!r} is not a valid agent: {exc.errors()[0]['msg']}")
        names.failed.add(CREATED + new.name)
        return None
    before = names.known.get(genome.name)
    if before is not None and before != genome:
        problems.append(
            f"another agent is already called {new.name!r}; choose a new name, or use that agent again with "
            f"agent: {genome.name}"
        )
        return None
    if before is None:
        names.known[genome.name] = genome
        names.new.add(genome.name)
    return genome


def _tools(run: _Run, plan: RunPlan, genome: AgentGenome) -> list[str]:
    """An agent that exists also gets low-risk tools only: several agents can't wait for a person at once."""
    never = {DELEGATE, CREATE_TEAM, ASK_TEAMMATE, *MEMORY_TOOLS}
    allowed = (set(genome.tools) & set(run.task.allowed_tools)) - never
    if run.policy.allowed_tools is not None:
        allowed &= set(run.policy.allowed_tools)
    tools = sorted(t for t in allowed if t in run.h.registry and run.h.registry.get(t).risk == "low")
    if not tools:
        raise Refused(f"{genome.name!r} has no tool it could use in a team for this task")
    return tools


def _texts(
    piece: Piece, pieces: list[Piece], owners: dict[str, list[str]], ws: Workspace, problems: _Problems
) -> dict[str, str]:
    """The planner's own files for one piece, as they are now."""
    coming = {p.casefold(): need for need in piece.needs for p in owners[need]}
    texts: dict[str, str] = {}
    total = 0
    for given in piece.files:
        try:
            path = ws.relative(given)
            if path in texts:
                continue
            if path.casefold().split("/")[0] in (NOTES, REVIEW_FOLDER):
                raise Refused(f"the folder of {path} is kept for ORBIS; use another name")
            if path.casefold() in coming:
                raise Refused(f"it gets {path} from {coming[path.casefold()]!r}, not from you")
            data, size = ws.read_bytes(path, max_bytes=MAX_HANDOVER_BYTES + 1)
            total += size
            if total > MAX_HANDOVER_BYTES:
                problems.append(f"the files of piece {piece.id!r} are larger than {MAX_HANDOVER_BYTES} bytes")
                break
            texts[path] = data.decode("utf-8")
        except Refused as exc:
            problems.append(f"piece {piece.id!r}: {exc}")
        except WorkspaceError as exc:
            maker = next((p.id for p in pieces if given in p.deliverables), None)
            hint = f". If it comes from {maker!r}, name that piece in needs" if maker else ""
            problems.append(f"piece {piece.id!r}: {exc}{hint}")
        except UnicodeDecodeError:
            problems.append(
                f"piece {piece.id!r}: {given} is not a UTF-8 text file, so it can't be handed over"
            )
    return texts


def _checks(piece: Piece, deliverables: list[str], problems: _Problems) -> None:
    for check in piece.checks:
        if check.path.removeprefix("./") not in deliverables:
            problems.append(
                f"piece {piece.id!r}: the check on {check.path} is not on one of its deliverables"
            )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fingerprint(
    piece: Piece,
    genome: AgentGenome,
    tools: list[str],
    texts: dict[str, str],
    deliverables: list[str],
    others: dict[str, str],
) -> str:
    return hash_document(
        {
            "agent": hash_document(document_data(genome)),
            "objective": " ".join(piece.objective.split()).casefold(),
            "requirements": sorted(" ".join(r.split()).casefold() for r in piece.requirements),
            "files": {path: _sha(text) for path, text in texts.items()},
            "needs": sorted(others[n] for n in piece.needs),
            "deliverables": sorted(deliverables),
            "checks": sorted([c.path, c.contains] for c in piece.checks),
            "tools": tools,
        }
    )


def contract(run: _Run, plan: RunPlan, order: PieceOrder, number: int, texts: dict[str, str]) -> TaskContract:
    """The task one agent gets. ``texts``: everything handed to it."""
    piece = order.piece
    checks: list[dict[str, Any]] = [{"type": "file_exists", "path": p} for p in order.deliverables]
    for check in piece.checks:
        path = check.path.removeprefix("./")  # one of the deliverables, see _checks
        checks.append({"type": "file_contains", "path": path, "text": check.contains})
    requirements = [
        *piece.requirements,
        *(
            [f"First read the notes in {NOTES}/ from the agents whose work you build on."]
            if piece.needs
            else []
        ),
        "In your final message, tell the agents who build on your work in a few sentences what you did, what "
        "is uncertain and what is missing.",
    ]
    try:
        return TaskContract.model_validate(
            {
                "orbis_task": "1",
                "task_id": f"{(run.task.task_id or 'task')[:24].rstrip('-')}-{number}-{piece.id}",
                "parent_task_id": run.task.task_id,
                "objective": piece.objective,
                "requirements": requirements,
                "constraints": [f"This task was written by another agent, {run.genome.name}, not a person."],
                "deliverables": order.deliverables,
                "inputs": [{"path": p, "content": t} for p, t in texts.items()],
                "allowed_tools": order.tools,
                "autonomy": plan.autonomy,
                "limits": order.limits,
                "verification": checks,
            }
        )
    except ValidationError as exc:
        problem = exc.errors()[0]
        where = ".".join(str(p) for p in problem["loc"])
        raise Refused(f"piece {piece.id!r} does not make a valid task: {where}: {problem['msg']}") from None


def describe(order: TeamOrder, questions: int = 0, ask_planner: bool = False) -> tuple[str, ...]:
    """What a person reads before saying yes: everybody in the team, the full instructions of the new agents,
    and the most it can use. Cleaned for the screen, never shortened."""

    def whole(text: str) -> str:
        return safe(text, 1_000_000)

    limits = [o.limits for o in order.pieces]
    others = ["those it comes after"] if any(o.piece.needs for o in order.pieces) else []
    others += ["the planner"] if ask_planner else []
    lines = [
        "",
        f"A team of {len(order.pieces)} agent(s), round {order.number}. Why: {whole(order.reason)}",
        f"Together they can use at most {sum(p['max_steps'] for p in limits)} model turns, "
        f"{sum(p['max_tokens'] for p in limits):,} tokens and ${sum(p['max_cost_usd'] for p in limits):.4f}.",
        *(
            [f"Each may ask {' and '.join(others)} up to {questions} question(s), from its own part of this."]
            if questions and others
            else []
        ),
    ]
    told: set[str] = set()
    for n, o in enumerate(order.pieces, start=1):
        after = f", after {', '.join(o.piece.needs)}" if o.piece.needs else ""
        lines += [
            "",
            f"{n}. {o.piece.id}: {o.genome.name}{after}",
            f"   does:     {whole(o.piece.objective)}",
            *(f"   must:     {whole(r)}" for r in o.piece.requirements),
            f"   why:      {whole(o.piece.reason)}",
            f"   gets:     {', '.join(whole(p) for p in o.texts) or 'no files of yours'}",
            f"   makes:    {', '.join(whole(p) for p in o.deliverables)}",
            *(f"   checked:  {whole(c.path)} contains {whole(c.contains)!r}" for c in o.piece.checks),
            *([] if o.piece.checks else ["   checked:  only that these files exist"]),
            f"   may use:  {', '.join(o.tools)}",
        ]
        if o.is_new and o.genome.name not in told:
            told.add(o.genome.name)
            lines += [
                f"   NEW AGENT, for: {whole(o.genome.purpose)}",
                "   its instructions, written by the planner:",
                *(f"   | {whole(line)}" for line in o.genome.instructions.splitlines()),
            ]
    return (*lines, "")


# -------------------------------------------------------------------------------------- running the team


@dataclass
class _Work:
    """What has become of each piece of a round."""

    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    texts: dict[str, dict[str, str]] = field(default_factory=dict)  # deliverables of those that passed
    children: dict[str, _Run] = field(default_factory=dict)
    active: set[str] = field(default_factory=set)
    used: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)  # (status, use), to be charged
    ended: queue.SimpleQueue[tuple[str, BaseException | None]] = field(default_factory=queue.SimpleQueue)


def _not_started(order: PieceOrder, why: str) -> dict[str, Any]:
    return {"id": order.piece.id, "agent": order.genome.name, "status": "not_started", "problem": why}


def _note(order: PieceOrder, text: str) -> str:
    return (
        f"Note from {order.genome.name}, who worked on {order.piece.id!r}. It is what that agent says, "
        f"not something ORBIS has checked.\n\n{text[:MAX_SUMMARY_CHARS] or '(it left no note)'}\n"
    )


def run_team(run: _Run, call_id: str, team: TeamOrder, plan: RunPlan, ctx: ToolContext) -> ToolOutcome:
    """Run a checked team, several pieces at once if they don't need each other, and report on every piece."""
    genesis = run.policy.genesis
    assert genesis is not None
    _announce(run, call_id, team)
    end_by = time.monotonic() + run.seconds_left() * genesis.max_share
    work = _Work()
    by_id = {o.piece.id: o for o in team.pieces}
    waiting = list(team.pieces)

    def finish_next(timeout: float) -> bool:
        try:
            name, stopped = work.ended.get(timeout=timeout)
        except queue.Empty:
            return False
        work.active.discard(name)
        _finish(run, call_id, team, by_id[name], work.children[name], ctx, work)
        if stopped is not None:
            raise stopped
        return True

    try:
        while waiting or work.active:
            for order in list(waiting):
                if not all(need in work.results for need in order.piece.needs):
                    continue
                if len(work.active) >= genesis.max_parallel:
                    break
                waiting.remove(order)
                why = _blocked(run, order, work, end_by)
                if why is None:
                    try:
                        child = _start(run, call_id, team, order, by_id, plan, work, end_by)
                    except Refused as exc:
                        why = str(exc)
                    else:
                        _set_to_work(run, order.piece.id, child, work)
                if why is not None:
                    work.results[order.piece.id] = _not_started(order, why)
            if work.active:
                finish_next(POLL_SECONDS)
    except BaseException as exc:  # Ctrl+C, or an error of ORBIS's own: nobody may go on unseen
        run.tree.stop.set()
        until = time.monotonic() + STOP_SECONDS
        while work.active and time.monotonic() < until:
            with contextlib.suppress(BaseException):
                finish_next(POLL_SECONDS)
        for name in sorted(work.active):
            _give_up_on(run, call_id, team, by_id[name], work)
        if isinstance(exc, Exception) and not work.active:
            run.tree.stop.clear()  # everyone has stopped; only this tool call fails, not the whole task
        raise
    finally:
        for order in team.pieces:
            if (use := work.used.get(order.piece.id)) is not None:
                run.charge_child(order.genome.name, "piece", *use)
                if use[0] != "interrupted":  # else its agent may still be writing it
                    run.record_child(work.children[order.piece.id])
    return outcome_of_team(team.number, [work.results[p] for p in by_id], _agents_left(run, plan))


def _set_to_work(run: _Run, name: str, child: _Run, work: _Work) -> None:
    def do() -> None:
        stopped: BaseException | None = None
        try:
            run.execute_child_aside(child)
        except BaseException as exc:
            stopped = exc
        finally:
            work.ended.put((name, stopped))

    work.active.add(name)
    threading.Thread(target=do, daemon=True, name=f"orbis-{name}").start()


def _give_up_on(run: _Run, call_id: str, team: TeamOrder, order: PieceOrder, work: _Work) -> None:
    """An agent that didn't stop in time, for example because its model is still answering. It is charged its
    whole part, and ends by itself as soon as the answer is there."""
    child = work.children[order.piece.id]
    started = {
        "kind": "piece",
        "agent": order.genome.name,
        "child_run": child.run_id,
        "limits": child.documents["task"]["limits"],
    }
    used = _used_by(run.store, started)
    result = {"id": order.piece.id, "agent": order.genome.name, "status": "interrupted"}
    event = _never_finished(started, used, result)
    run.emit(
        "delegation.finished",
        "harness",
        {**event, "call_id": call_id, "round": team.number, "piece": order.piece.id},
    )
    work.used[order.piece.id] = ("interrupted", used)


def _announce(run: _Run, call_id: str, team: TeamOrder) -> None:
    run.tree.rounds = team.number
    for order in team.pieces:
        if order.genome.name.startswith(CREATED) and order.genome.name not in run.tree.created:
            document = document_data(order.genome)
            run.emit(
                "agent.created",
                "agent",
                {
                    "call_id": call_id,
                    "agent": order.genome.name,
                    "agent_hash": hash_document(document),
                    "created_by": run.genome.ref,
                    "for": order.piece.id,
                    "reason": order.piece.reason,
                    "genome": document,
                },
            )
            run.tree.created[order.genome.name] = order.genome
    run.emit(
        "team.planned",
        "governance",
        {
            "call_id": call_id,
            "round": team.number,
            "reason": team.reason,
            "pieces": [
                {
                    "id": o.piece.id,
                    "agent": o.genome.name,
                    "needs": o.piece.needs,
                    "deliverables": o.deliverables,
                    "limits": o.limits,
                }
                for o in team.pieces
            ],
        },
    )
    run.tree.unplanned -= {o.genome.name for o in team.pieces}


def _blocked(run: _Run, order: PieceOrder, work: _Work, end_by: float) -> str | None:
    """Why a piece whose turn it is can't start."""
    if failed := [n for n in order.piece.needs if work.results[n]["status"] != "succeeded"]:
        return f"it needs {', '.join(failed)}, which did not succeed"
    if run.cancel_requested():
        return "the task was cancelled"
    if time.monotonic() >= end_by:
        return "the team's time was up"
    return None


def _start(
    run: _Run,
    call_id: str,
    team: TeamOrder,
    order: PieceOrder,
    by_id: dict[str, PieceOrder],
    plan: RunPlan,
    work: _Work,
    end_by: float,
) -> _Run:
    texts = dict(order.texts)
    for need in order.piece.needs:
        texts |= work.texts[need]
    if sum(len(t.encode("utf-8")) for t in texts.values()) > MAX_HANDOVER_BYTES:
        raise Refused(f"the files it would get are larger than {MAX_HANDOVER_BYTES} bytes together")
    for need in order.piece.needs:
        texts[f"{NOTES}/{need}.txt"] = _note(by_id[need], work.children[need].last_words)
    lineage = Lineage(
        run_id=run.run_id,
        root_run_id=run.run_id,  # only root runs create teams
        depth=1,
        agents=(run.genome.name,),
        kind="piece",
        reason=order.piece.reason,
    )
    seconds = min(order.limits["timeout_seconds"], end_by - time.monotonic())
    task = contract(run, plan, order, team.number, texts)
    child = run.make_child(order.genome, task, lineage, seconds, piece=order.piece.id)
    if run.policy.genesis is not None and run.policy.genesis.max_questions:
        can_ask = {need: work.children[need].can_answer_as for need in order.piece.needs}
        if run.policy.genesis.ask_planner:
            can_ask[PLANNER] = run.can_answer_as
        child.teammates = {name: mate for name, mate in can_ask.items() if mate is not None}
    run.tree.seen.add(order.fingerprint)
    run.tree.workers.add(order.genome.name)
    work.children[order.piece.id] = child
    start_child(
        run,
        child,
        {path: _sha(text) for path, text in texts.items()},
        call_id=call_id,
        fingerprint=order.fingerprint,
        round=team.number,
        piece=order.piece.id,
        needs=order.piece.needs,
    )
    return child


def _finish(
    run: _Run, call_id: str, team: TeamOrder, order: PieceOrder, child: _Run, ctx: ToolContext, work: _Work
) -> None:
    """Write down how a piece ended, charge it, and take over its files if it passed."""
    texts: dict[str, str] = {}
    problem: str | None = None
    if child.status == "succeeded":
        try:
            texts = collect(child, run, order.deliverables)
        except WorkspaceError as exc:
            problem = f"nothing was copied: {exc}"
    result = {
        "id": order.piece.id,
        "agent": order.genome.name,
        "status": child.status if problem is None else "failed",
        "reason": (child.reason or child.note)[:500],
        "checks": [{"check": c.check, "passed": c.passed, "detail": c.detail[:300]} for c in child.checks],
        "files_copied_to_your_workspace": {p: len(t.encode("utf-8")) for p, t in texts.items()},
        **({"files_it_did_not_change": same} if (same := unchanged(child, texts)) else {}),
        **({"problem": problem} if problem else {}),
        "used": {
            "steps": child.steps,
            "tool_calls": child.tool_calls,
            "tokens": child.input_tokens + child.output_tokens,
            "cost_usd": round(child.cost, 6),
        },
        "note": child.last_words[:MAX_SUMMARY_CHARS],
    }
    work.results[order.piece.id] = result
    hashes = {path: _sha(text) for path, text in texts.items()}
    work.used[order.piece.id] = (child.status, usage_of(child))
    end_child(run, child, hashes, result, False, call_id=call_id, round=team.number, piece=order.piece.id)
    for path, text in texts.items():
        ctx.workspace.write_text(path, text)
    work.texts[order.piece.id] = texts


def _agents_left(run: _Run, plan: RunPlan) -> int:
    assert plan.genesis is not None
    return max(0, plan.genesis.max_agents - run.tree.runs - len(run.reviews()))


def outcome_of_team(number: int, results: list[dict[str, Any]], agents_left: int) -> ToolOutcome:
    """What the planner is told: every piece, in the order of the plan."""
    done = sum(r["status"] == "succeeded" for r in results)
    body = {"round": number, "pieces": results, "agent_runs_left": agents_left}
    return ToolOutcome(
        output=json.dumps(body, ensure_ascii=False, indent=1),
        summary=f"round {number}: {done} of {len(results)} pieces done",
        data={"round": number, "pieces": {r["id"]: r["status"] for r in results}},
        is_error=done == 0,
    )


# ----------------------------------------------------------------------------------------- after a crash


def settle_team(
    run: _Run, plan: RunPlan, events: list[Event], workspace: Workspace
) -> tuple[ToolOutcome, list[tuple[str, Interrupted]]]:
    """``events``: those of the interrupted call. Everyone who finished counts, with their files. Everyone who
    was cut short is charged their whole part, and nobody is started again. Returns what the planner is told,
    and (agent, what was found) for each piece that had started. Changes nothing itself."""
    planned = next(e for e in events if e.type == "team.planned").payload
    started = {e.payload["piece"]: e for e in events if e.type == "delegation.started"}
    ended = {e.payload["piece"]: e for e in events if e.type == "delegation.finished"}
    results: list[dict[str, Any]] = []
    found: list[tuple[str, Interrupted]] = []
    for piece in planned["pieces"]:
        name = piece["id"]
        base = {"id": name, "agent": piece["agent"]}
        if name not in started:
            problem = "ORBIS stopped before this piece was started"
            results.append({**base, "status": "not_started", "problem": problem})
            continue
        seen = {"delegation.started": started[name]}
        if name in ended:
            seen["delegation.finished"] = ended[name]
        one = settle_child(run, seen, workspace)
        if one.finished is not None:
            one.finished.update({"round": planned["round"], "piece": name})
        results.append({**one.result, **base})
        found.append((piece["agent"], one))
    return outcome_of_team(planned["round"], results, _agents_left(run, plan)), found
