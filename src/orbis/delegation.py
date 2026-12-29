"""The ``delegate`` tool (M4): one agent hands a piece of its task to another, as a small form.

The harness, not the calling agent, turns the form into a child Task Contract, checks it against the rules in
``orbis.team``, runs the child in its own workspace with its own trace, charges what it used to the caller,
and copies the named files back only if the child passed its checks. The caller waits: one agent works at a
time. Whatever comes back (files, summary, status) is untrusted data for the caller.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .checkpoint import file_sha256
from .contracts import AgentGenome, TaskContract, hash_document
from .errors import ResumeRefused, RunNotFound, WorkspaceError
from .memory.agent_tools import MEMORY_TOOLS
from .paths import within_write_paths
from .team import CREATE_TEAM, DELEGATE, Lineage
from .tools import Tool, ToolContext, ToolOutcome, ToolRegistry

if TYPE_CHECKING:
    from .governance import RunPlan
    from .harness import _Run
    from .store import Event, Store
    from .workspace import Workspace

DEFAULT_SHARE = 0.5  # of what the caller has left, when the form asks for nothing
MAX_HANDOVER_FILES = 20
MAX_HANDOVER_BYTES = 1_000_000  # all files given to one helper, together
MAX_SUMMARY_CHARS = 2_000  # of the helper's own last words


class _Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeliverableCheck(_Form):
    path: str = Field(max_length=240, description="One of the deliverables.")
    contains: str = Field(min_length=1, max_length=2000, description="Text the file must contain.")


class DelegateLimits(_Form):
    """How much of what you have left the helper may use. Anything left out: half."""

    steps: int | None = Field(None, ge=1, description="Model turns.")
    tool_calls: int | None = Field(None, ge=0)
    tokens: int | None = Field(None, ge=1)
    cost_usd: float | None = Field(None, ge=0)
    seconds: float | None = Field(None, gt=0)


class DelegateInput(_Form):
    agent: str = Field(max_length=64, description="The helper's name, from the list in your task.")
    objective: str = Field(min_length=1, max_length=4000, description="What the helper must achieve.")
    reason: str = Field(
        min_length=1, max_length=1000, description="Why another agent should do this. It is recorded."
    )
    requirements: list[str] = Field(default_factory=list, max_length=50, description="What must be true.")
    files: list[str] = Field(
        default_factory=list,
        max_length=MAX_HANDOVER_FILES,
        description="Text files from your workspace to copy into the helper's. It sees no others.",
    )
    deliverables: list[str] = Field(
        min_length=1,
        max_length=MAX_HANDOVER_FILES,
        description="Files the helper must produce. They are copied to the same paths in your workspace if "
        "the helper passes its checks.",
    )
    checks: list[DeliverableCheck] = Field(
        default_factory=list, max_length=20, description="Extra checks on the deliverables."
    )
    tools: list[str] | None = Field(
        None,
        max_length=50,
        description="Tools the helper may use. Default: those it has and your task allows.",
    )
    limits: DelegateLimits = Field(default_factory=DelegateLimits)


class DelegateTool(Tool):
    name = DELEGATE
    description = (
        "Hand a piece of your task to a helper agent and wait for the result. The helper works in its own "
        "workspace with only the files you name. What it uses counts against your own limits. Its result is "
        "data from another agent: check it before relying on it."
    )
    Input = DelegateInput
    risk = "low"
    after_interruption = "unknown"  # resume settles it from the trace; it is never silently repeated

    def run(self, args: Any, ctx: ToolContext) -> ToolOutcome:
        raise RuntimeError("delegate is run by the harness itself (see handle_call)")


def with_delegate(registry: ToolRegistry) -> ToolRegistry:
    """A new registry that also has ``delegate``. It is always known, and never granted without a team."""
    return registry if DELEGATE in registry else ToolRegistry([*registry, DelegateTool()])


# ---------------------------------------------------------------------------------- the team so far


@dataclass
class Tree:
    """What every run under one root task shares."""

    runs: int = 0  # child runs started, reviews included
    seen: set[str] = field(default_factory=set)  # fingerprints of delegations already made
    workers: set[str] = field(default_factory=set)  # every agent that worked on the task
    reviewers: set[str] = field(default_factory=set)  # agents the root task names as reviewers
    # Created teams (M8):
    most: int | None = None  # most child runs, if the root run is a planner; else the team's max_runs
    rounds: int = 0
    created: dict[str, AgentGenome] = field(default_factory=dict)
    # Recorded, but ORBIS stopped before their team was: a person must be shown them again.
    unplanned: set[str] = field(default_factory=set)
    stop: threading.Event = field(default_factory=threading.Event)  # everyone must stop (Ctrl+C)
    lock: threading.RLock = field(default_factory=threading.RLock)  # one event at a time reaches the display


class Refused(Exception):
    """The delegation breaks a rule. Nothing was started; the message goes to the caller and the trace."""


@dataclass(frozen=True)
class Order:
    """A checked delegation, ready to run."""

    genome: AgentGenome
    task: TaskContract
    lineage: Lineage
    fingerprint: str
    files: dict[str, str]  # path -> SHA-256 of what is handed over
    seconds: float  # the most time it may take, from now


def _share(asked: float | None, left: float, max_share: float) -> float:
    most = left * max_share
    return min(asked if asked is not None else left * DEFAULT_SHARE, most)


def slice_limits(run: _Run, plan: RunPlan, asked: DelegateLimits) -> dict[str, Any]:
    """The child's limits: a slice of what the caller has left. The rest stays with the caller."""
    team = run.policy.team
    assert team is not None
    top, share = plan.limits, team.max_share
    limits = {
        "max_steps": int(_share(asked.steps, top.max_steps - run.steps, share)),
        "max_tool_calls": max(0, int(_share(asked.tool_calls, top.max_tool_calls - run.tool_calls, share))),
        "max_tokens": int(_share(asked.tokens, top.max_tokens - run.input_tokens - run.output_tokens, share)),
        "max_cost_usd": max(0.0, _share(asked.cost_usd, top.max_cost_usd - run.cost, share)),
        # A share of the whole time limit, not of what is left: the document must be the same in a replay.
        # What is really left also counts (Order.seconds).
        "timeout_seconds": _share(asked.seconds, top.timeout_seconds, share),
        "max_attempts": top.max_attempts,
    }
    for name in ("max_steps", "max_tokens"):
        if limits[name] < 1:
            raise Refused(f"too little of your own {name} is left to give a helper any")
    return limits


def prepare(run: _Run, args: DelegateInput, plan: RunPlan, ctx: ToolContext) -> Order:
    """Check every rule and write the child's contract. Raises Refused before anything is started."""
    team, access, ws = run.policy.team, plan.team, ctx.workspace
    if team is None or access is None:
        raise Refused("this run may not use helpers")
    above = (*(run.lineage.agents if run.lineage is not None else ()), run.genome.name)
    if args.agent in above:
        raise Refused(f"{args.agent!r} is already working on this task above you; work can't go in circles")
    genome = run.h.agents.get(args.agent) if args.agent in access.names() else None
    if genome is None:
        raise Refused(f"{args.agent!r} is not one of your helpers ({', '.join(access.names()) or 'none'})")
    if args.agent in run.tree.reviewers:
        raise Refused(f"{args.agent!r} reviews this task, so it can't also work on it")
    if run.tree.runs >= team.max_runs:
        raise Refused(f"the team has used all {team.max_runs} child runs the policy allows for one task")

    allowed = set(run.task.allowed_tools)
    if args.tools is None:
        tools = sorted((set(genome.tools) & allowed) - {DELEGATE, CREATE_TEAM, *MEMORY_TOOLS})
    else:
        tools = sorted(set(args.tools))
        if memory := [t for t in tools if t in MEMORY_TOOLS]:
            raise Refused(f"memory tools {memory} can't be given to a helper")
        if extra := [t for t in tools if t not in allowed]:
            raise Refused(f"your own task does not allow {extra}, so a helper can't have them either")

    try:
        deliverables = [ws.relative(p) for p in args.deliverables]
        for path in deliverables:
            if not within_write_paths(path, run.task.write_paths):
                raise Refused(f"your task does not allow writing {path}, so it can't be a deliverable")
        inputs, total = {}, 0
        for path in dict.fromkeys(ws.relative(p) for p in args.files):
            data, size = ws.read_bytes(path, max_bytes=MAX_HANDOVER_BYTES + 1)
            total += size
            if total > MAX_HANDOVER_BYTES:
                raise Refused(f"the files are larger than {MAX_HANDOVER_BYTES} bytes together")
            inputs[path] = data
        texts = {path: data.decode("utf-8") for path, data in inputs.items()}
        checks = [{"type": "file_exists", "path": p} for p in dict.fromkeys(deliverables)]
        for check in args.checks:
            path = ws.relative(check.path)
            if path not in deliverables:
                raise Refused(f"the check on {path} is not on one of the deliverables")
            checks.append({"type": "file_contains", "path": path, "text": check.contains})
    except WorkspaceError as exc:
        raise Refused(str(exc)) from None
    except UnicodeDecodeError:
        raise Refused("only UTF-8 text files can be handed over") from None

    files = {path: hashlib.sha256(data).hexdigest() for path, data in inputs.items()}
    fingerprint = hash_document(
        {
            "agent": genome.name,
            "objective": " ".join(args.objective.split()).casefold(),
            "requirements": sorted(" ".join(r.split()).casefold() for r in args.requirements),
            "files": files,
            "deliverables": sorted(set(deliverables)),
            "checks": sorted([c["path"], c.get("text", "")] for c in checks),
            "tools": tools,
        }
    )
    if fingerprint in run.tree.seen:
        raise Refused(
            "the team was already asked for exactly this (same agent, request and files); use that result, "
            "or change the request"
        )
    limits = slice_limits(run, plan, args.limits)
    root = run.task.task_id or "task"
    try:
        task = TaskContract.model_validate(
            {
                "orbis_task": "1",
                "task_id": f"{root[:40].rstrip('-')}-h{run.tree.runs + 1}",
                "parent_task_id": run.task.task_id,
                "objective": args.objective,
                "requirements": args.requirements,
                "constraints": [f"This task was written by another agent, {run.genome.name}, not a person."],
                "deliverables": list(dict.fromkeys(deliverables)),
                "inputs": [{"path": p, "content": t} for p, t in texts.items()],
                "allowed_tools": tools,
                "autonomy": plan.autonomy,
                "limits": limits,
                "verification": checks,
            }
        )
    except ValidationError as exc:
        problem = exc.errors()[0]
        where = ".".join(str(p) for p in problem["loc"])
        raise Refused(f"the form does not make a valid task: {where}: {problem['msg']}") from None
    return Order(
        genome=genome,
        task=task,
        lineage=Lineage(
            run_id=run.run_id,
            root_run_id=run.lineage.root_run_id if run.lineage is not None else run.run_id,
            depth=len(above),
            agents=above,
            kind="delegate",
            reason=args.reason,
        ),
        fingerprint=fingerprint,
        files=files,
        seconds=run.seconds_left() * team.max_share,
    )


# ------------------------------------------------------------------------------------------ running it


def usage_of(run: _Run) -> dict[str, Any]:
    return {
        "steps": run.steps,
        "tool_calls": run.tool_calls,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "cost_usd": run.cost,
        "cost_conservative": run.cost_conservative,
        "models_used": run.models_used,
    }


def collect(child: _Run, parent: _Run, paths: list[str]) -> dict[str, str]:
    """The child's deliverables as text, after checking that all of them fit into the caller's workspace.
    So either every file is handed over or none is."""
    source, target = child.open_workspace(), parent.open_workspace()
    texts: dict[str, str] = {}
    room = target.quota_bytes - target.used_bytes()
    for path in paths:
        data, size = source.read_bytes(path, max_bytes=target.max_file_bytes + 1)
        if size > target.max_file_bytes:
            raise WorkspaceError(f"{path} is {size} bytes; the limit per file is {target.max_file_bytes}")
        for folder in reversed(PurePosixPath(target.relative(path)).parents[:-1]):  # the outermost first
            if (found := target.resolve(str(folder))).exists() and not found.is_dir():
                raise WorkspaceError(
                    f"{path} can't be copied: {folder} is a file in your workspace, not a folder"
                )
        existing = target.resolve(path)
        if existing.is_dir():
            raise WorkspaceError(f"{path} is a folder in your workspace")
        room += (existing.stat().st_size if existing.is_file() else 0) - size
        try:
            texts[path] = data.decode("utf-8")
        except UnicodeDecodeError:
            raise WorkspaceError(f"{path} is not UTF-8 text") from None
    if room < 0:
        raise WorkspaceError("the files would not fit into your workspace's size limit")
    return texts


def unchanged(child: _Run, texts: dict[str, str]) -> list[str]:
    """Deliverables that are exactly what the child was given. The check that a file exists passes on them
    too, so the caller is told."""
    given = {i.path: i.content for i in child.task.inputs}
    return [path for path, text in texts.items() if given.get(path) == text]


def start_child(run: _Run, child: _Run, files: dict[str, str], **extra: Any) -> None:
    """Count a child run and write down why it exists, before it does anything."""
    assert child.lineage is not None
    run.tree.runs += 1
    run.emit(
        "delegation.started",
        "governance",
        {
            "kind": child.lineage.kind,
            "agent": child.genome.name,
            "agent_ref": child.genome.ref,
            "agent_hash": child.hashes["agent"],
            "depth": child.lineage.depth,
            "reason": child.lineage.reason,
            "files": files,
            "deliverables": child.task.deliverables,
            "tools": child.task.allowed_tools,
            "limits": child.documents["task"]["limits"],
            "child_run": child.run_id,
            **extra,
        },
    )


def _last_hash(store: Store, run_id: str) -> str | None:
    try:
        return store.get_run(run_id).last_hash
    except RunNotFound:  # it couldn't even start, for example because the disk is full
        return None


def end_child(
    run: _Run, child: _Run, files: dict[str, str], result: dict[str, Any], charge: bool = True, **extra: Any
) -> None:
    """Charge what a child used to its caller (``charge=False``: the caller does it later), and link the two
    traces."""
    assert child.lineage is not None
    used, kind = usage_of(child), child.lineage.kind
    if charge:
        run.charge_child(child.genome.name, kind, child.status, used)
    run.emit(
        "delegation.finished",
        "harness",
        {
            "kind": kind,
            "agent": child.genome.name,
            "status": child.status,
            "used": used,
            "files": files,
            "result": result,
            "child_run": child.run_id,
            "child_hash": _last_hash(run.store, child.run_id),
            **extra,
        },
    )


def run_delegate(
    run: _Run, call_id: str, args: DelegateInput, plan: RunPlan, ctx: ToolContext
) -> ToolOutcome:
    """Run one delegation from form to result. Raises Refused if a rule forbids it."""
    order = prepare(run, args, plan, ctx)
    child = run.make_child(order.genome, order.task, order.lineage, order.seconds)
    run.tree.seen.add(order.fingerprint)
    run.tree.workers.add(order.genome.name)
    start_child(run, child, order.files, call_id=call_id, fingerprint=order.fingerprint)
    texts: dict[str, str] = {}
    problem: str | None = None
    result: dict[str, Any] = {}
    try:
        run.run_child(child)
        if child.status == "succeeded":
            try:
                texts = collect(child, run, order.task.deliverables)
            except WorkspaceError as exc:
                problem = f"nothing was copied: {exc}"
    finally:  # also after Ctrl+C or an internal error: what the child used is always charged
        result = {
            "agent": order.genome.name,
            "status": child.status,
            "reason": (child.reason or child.note)[:500],
            "checks": [
                {"check": c.check, "passed": c.passed, "detail": c.detail[:300]} for c in child.checks
            ],
            "files_copied_to_your_workspace": {p: len(t.encode("utf-8")) for p, t in texts.items()},
            **({"files_it_did_not_change": same} if (same := unchanged(child, texts)) else {}),
            **({"problem": problem} if problem else {}),
            "used": {
                "steps": child.steps,
                "tool_calls": child.tool_calls,
                "tokens": child.input_tokens + child.output_tokens,
                "cost_usd": round(child.cost, 6),
            },
            "helper_says": child.last_words[:MAX_SUMMARY_CHARS],
        }
        hashes = {p: hashlib.sha256(t.encode("utf-8")).hexdigest() for p, t in texts.items()}
        end_child(run, child, hashes, result, call_id=call_id)
    for path, text in texts.items():
        ctx.workspace.write_text(path, text)
    return outcome_of(result)


def outcome_of(result: dict[str, Any]) -> ToolOutcome:
    ok = result.get("status") == "succeeded" and "problem" not in result
    files = result.get("files_copied_to_your_workspace") or {}
    return ToolOutcome(
        output=json.dumps(result, ensure_ascii=False, indent=1),
        summary=f"{result.get('agent')} {result.get('status')}, {len(files)} file(s) copied",
        data={"agent": result.get("agent"), "status": result.get("status"), "files": files},
        is_error=not ok,
    )


def child_entry(agent: str, kind: str, status: str, used: dict[str, Any]) -> dict[str, Any]:
    """One line of ``children`` in the caller's ``run.finished``."""
    return {
        "agent": agent,
        "kind": kind,
        "status": status,
        "steps": used["steps"],
        "tool_calls": used["tool_calls"],
        "total_tokens": used["input_tokens"] + used["output_tokens"],
        "cost_usd": round(used["cost_usd"], 6),
    }


# ------------------------------------------------------------------------------------------ after a crash


@dataclass(frozen=True)
class Interrupted:
    """What a resume found out about the delegation that was in progress when the run stopped."""

    status: str
    used: dict[str, Any]  # to charge to the caller
    result: dict[str, Any]  # what the caller is told
    last_activity: float  # when anything below this run last did something
    written: tuple[str, ...] = ()  # files the hand-over had already copied
    files: dict[str, str] = field(default_factory=dict)  # files it had not copied yet
    finished: dict[str, Any] | None = None  # the event to add, for a child that never finished


def children_of(events: list[Event]) -> list[dict[str, Any]]:
    """The ``delegation.started`` payloads in one run's trace, in order."""
    return [e.payload for e in events if e.type == "delegation.started"]


def rebuild_tree(store: Store, events: list[Event], tree: Tree) -> None:
    """Count again, from the traces, the runs a team has started and the work it was asked to do. Work that
    was cut short may be asked again (a person must approve it), so it isn't counted as done."""
    ended = {e.payload.get("child_run"): e.payload for e in events if e.type == "delegation.finished"}
    for e in events:
        if e.type == "agent.created":
            made = e.payload["genome"]
            tree.created[made["name"]] = AgentGenome.model_validate_json(json.dumps(made))
            tree.unplanned.add(made["name"])
        elif e.type == "team.planned":
            tree.unplanned -= {p["agent"] for p in e.payload["pieces"]}
    for started in children_of(events):
        tree.runs += 1
        if started["kind"] != "review":
            tree.workers.add(started["agent"])
        tree.rounds = max(tree.rounds, int(started.get("round", 0)))
        end = ended.get(started["child_run"])
        if end is not None and end.get("status") != "interrupted" and started.get("fingerprint"):
            tree.seen.add(started["fingerprint"])
        rebuild_tree(store, store.events(started["child_run"]), tree)


def _last_activity(store: Store, run_id: str) -> float:
    events = [e for e in store.events(run_id) if e.type != "run.interrupted"]
    times = [e.ts for e in events[-1:]]
    return max([0.0, *times, *(_last_activity(store, c["child_run"]) for c in children_of(events))])


def _used_by(store: Store, started: dict[str, Any]) -> dict[str, Any]:
    """What an unfinished child is charged: its own final count if it had one; nothing if it never called a
    model; otherwise its whole slice, because a reply that was paid for may have been lost."""
    events = store.events(started["child_run"])
    final = next((e.payload for e in events if e.type == "run.finished"), None)
    if final is not None:
        keys = ("steps", "tool_calls", "input_tokens", "output_tokens", "cost_usd", "cost_conservative")
        return {**{k: final[k] for k in keys}, "models_used": final["models_used"]}
    if not any(e.type == "model.request" for e in events):
        limits = dict.fromkeys(("max_steps", "max_tool_calls", "max_tokens", "max_cost_usd"), 0)
        model = None
    else:
        limits, model = started["limits"], store.get_run(started["child_run"]).model
    tokens = {"input_tokens": limits["max_tokens"], "output_tokens": 0}
    return {
        "steps": limits["max_steps"],
        "tool_calls": limits["max_tool_calls"],
        **tokens,
        "cost_usd": limits["max_cost_usd"],
        "cost_conservative": model is not None,
        "models_used": {model: tokens} if model else {},
    }


def _never_finished(started: dict[str, Any], used: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    return {
        **{k: started[k] for k in ("kind", "agent", "child_run")},
        "status": "interrupted",
        "used": used,
        "files": {},
        "result": result,
        "child_hash": None,
    }


def settle_reviews(run: _Run, after: list[Event]) -> list[Interrupted]:
    """Reviews since the last checkpoint. Their results are lost, so the harness will ask again; what they
    used still counts. A review changes nothing, so repeating one is harmless."""
    ended = {e.payload["child_run"]: e.payload for e in after if e.type == "delegation.finished"}
    found = []
    for started in children_of(after):
        if started["kind"] != "review":
            continue
        last = _last_activity(run.store, started["child_run"])
        end = ended.get(started["child_run"])
        if end is not None:
            found.append(Interrupted(end["status"], end["used"], end["result"], last))
            continue
        used, result = _used_by(run.store, started), {"agent": started["agent"], "status": "interrupted"}
        event = _never_finished(started, used, result)
        found.append(Interrupted("interrupted", used, result, last, finished=event))
    return found


def settle_child(run: _Run, seen: dict[str, Event], workspace: Workspace) -> Interrupted:
    """``seen``: the interrupted call's events by type. Changes nothing; raises ResumeRefused if the
    helper's files are no longer the ones it handed in. (Files changed in the caller's workspace are found by
    the resume itself, which refuses to go on.)"""
    started = seen["delegation.started"].payload
    last = _last_activity(run.store, started["child_run"])
    if "delegation.finished" not in seen:
        used = _used_by(run.store, started)
        result = {
            "agent": started["agent"],
            "status": "interrupted",
            "problem": "ORBIS stopped while the helper was working. None of its files were copied, and what "
            "it did or did not do is unknown. Asking for this again needs a person's approval.",
        }
        event = {**_never_finished(started, used, result), "call_id": started["call_id"]}
        return Interrupted("interrupted", used, result, last, finished=event)
    end = seen["delegation.finished"].payload
    copied, missing = [], {}
    child_files = run.h.state_dir / "runs" / started["child_run"] / "workspace"
    for path, digest in end["files"].items():
        target = workspace.resolve(path)
        if target.is_file() and file_sha256(target) == digest:
            copied.append(workspace.relative(path))
            continue
        source = child_files / path
        if not source.is_file() or file_sha256(source) != digest:
            raise ResumeRefused(f"{path} is no longer the file the helper {started['agent']} handed in")
        missing[path] = source.read_bytes().decode("utf-8")
    return Interrupted(end["status"], end["used"], end["result"], last, tuple(copied), missing)
