"""Is the new version of an agent better, or was it lucky? (Milestone 7, docs/milestone-7.md)

Both versions do the same tasks, several times each, under the operator's policy. The rule for "better" is
fixed before the first run. The result is a report: nothing here changes or replaces an agent file.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass
from math import comb, prod
from pathlib import Path
from statistics import median
from typing import Any, Literal

from . import __version__
from .contracts import (
    LIMIT_FIELDS,
    AgentGenome,
    HarnessPolicy,
    Suite,
    TaskContract,
    content_hash,
    document_data,
    hash_document,
    load_genome,
    load_suite,
    load_task,
)
from .errors import ContractError
from .harness import Harness
from .models import ScriptedAdapter
from .store import Event, Store, new_run_id
from .trace import safe

Side = Literal["old", "new"]
SIDES: tuple[Side, Side] = ("old", "new")
LUCK = 0.05  # a result this likely by chance alone proves nothing (shared by all tries, see ``tries``)
CHEAPER_BY = 0.10
NOTICED_IN = 0.8

# Ends that say nothing about the agent: a person or the computer stopped it, the policy forbids it, or the
# model's server failed. (The harness starts the reason with these words.)
_OUTSIDE = ("rejected", "cancelled", "interrupted")
_OUTSIDE_REASONS = ("model timeout:", "model error:", "internal error:")


@dataclass(frozen=True)
class Given:
    """Everything a comparison uses, read once before the first run."""

    suite: Suite
    tasks: dict[str, TaskContract]
    old: AgentGenome
    new: AgentGenome


@dataclass(frozen=True)
class Row:
    task: str
    side: Side
    round: int
    run_id: str
    status: str
    reason: str
    tokens: int
    cost_usd: float
    seconds: float
    refused_calls: int
    final_hash: str

    @property
    def passed(self) -> bool:
        return self.status == "succeeded"

    @property
    def outside(self) -> bool:
        return ended_outside(self.status, self.reason)


def ended_outside(status: str, reason: str) -> bool:
    return status in _OUTSIDE or (status == "failed" and reason.startswith(_OUTSIDE_REASONS))


# ---------------------------------------------------------------------------------------- before the runs


def load(suite_file: Path, old_file: Path, new_file: Path) -> Given:
    suite = load_suite(suite_file)
    old, new = load_genome(old_file), load_genome(new_file)
    if content_hash(old) == content_hash(new):
        raise ContractError(f"{old_file} and {new_file} describe the same agent; there is nothing to compare")
    for genome, file in ((old, old_file), (new, new_file)):
        if genome.memory_scope != "none":
            raise ContractError(
                f"{file} asks for memory. A run could then learn from an earlier run of the comparison"
            )
    return Given(suite, {Path(t).stem: load_task(suite_file.parent / t) for t in suite.tasks}, old, new)


def load_scripts(given: Given, old: Path, new: Path) -> dict[tuple[str, Side], Path]:
    """``<folder>/<task file's name>.yaml`` for each task and side, all read once to find mistakes early."""
    found: dict[tuple[str, Side], Path] = {}
    for side, folder in ((SIDES[0], old), (SIDES[1], new)):
        for task in given.tasks:
            found[task, side] = folder / f"{task}.yaml"
            ScriptedAdapter.from_file(found[task, side])
    return found


def changes(old: AgentGenome, new: AgentGenome) -> tuple[list[str], list[str]]:
    """What the new version may do that the old one may not, and the names of all changed fields."""
    gained = [f"may use the tool {t}" for t in new.tools if t not in old.tools]
    if new.autonomy != old.autonomy:
        gained.append(f"has autonomy '{new.autonomy}' instead of '{old.autonomy}'")
    for name in LIMIT_FIELDS:
        before, after = getattr(old.limits, name), getattr(new.limits, name)
        # A limit that isn't set follows the task or the policy, so setting it can also raise it.
        if before != after and (before is None or after is None or after > before):
            gained.append(f"has {name} {_limit(after)} instead of {_limit(before)}")
    if (new.model.provider, new.model.model) != (old.model.provider, old.model.model):
        gained.append(
            f"uses the model {new.model.provider}/{new.model.model} "
            f"instead of {old.model.provider}/{old.model.model}"
        )
    a, b = document_data(old), document_data(new)
    return gained, [key for key in b if a.get(key) != b[key]]


def _limit(value: float | None) -> str:
    return "not set" if value is None else f"{value:g}"


def smallest_chance(suite: Suite) -> float:
    """How likely luck alone gives the best result this suite can have (new passes all, old passes none)."""
    return float(1 / comb(2 * suite.runs, suite.runs) ** len(suite.tasks))


def noticed(runs: int, before: float, after: float, tries: int = 1) -> float:
    """How often a comparison says that a new version passes more often, if the old one really passes
    the share ``before`` of its runs and the new one ``after``. ``runs``: of each version, over all tasks.

    Exact for one task. Close for several, whose runs are taken together here as if they were one task's."""
    ways = [comb(runs, n) for n in range(runs + 1)]

    def likely(share: float) -> list[float]:
        return [w * share**n * (1 - share) ** (runs - n) for n, w in enumerate(ways)]

    old, new = likely(before), likely(after)
    total, enough = 0.0, 0
    for x, chance in enumerate(old):
        # The fewest passes of the new version that count as more, if the old one has x. It only grows with x.
        while enough <= runs:
            both = x + enough
            luck = sum(ways[n] * ways[both - n] for n in range(enough, min(both, runs) + 1))
            if enough > x and luck / comb(2 * runs, both) <= LUCK / tries:
                break
            enough += 1
        total += chance * sum(new[enough:])
    return total


def _needed(suite: Suite, tasks: int, tries: int) -> str | None:
    """How much better a new version has to be. None for so many runs that working it out takes seconds."""
    runs = tasks * suite.runs
    if runs > 500:
        return None
    for percent in range(55, 101, 5):
        if noticed(runs, 0.5, percent / 100, tries) >= NOTICED_IN:
            return (
                f"If the old version passes half of its runs, a new one must really pass about {percent}% "
                "to be noticed in 4 of 5 comparisons."
            )
    return (
        "Few runs: if the old version passes half of them, even a new one that always passes is noticed in "
        "fewer than 4 of 5 comparisons. More runs or more tasks find more."
    )


def most(policy: HarnessPolicy, pairs: Sequence[tuple[TaskContract, AgentGenome]], name: str) -> float:
    """The most these runs can use of one limit. As in governance: for each run, the smaller of the task's and
    the agent's limit, or else the policy's default."""
    total = 0.0
    for task, agent in pairs:
        own = [v for v in (getattr(task.limits, name), getattr(agent.limits, name)) if v is not None]
        total += min(own) if own else getattr(policy.defaults, name)
    return total


def plan(given: Given, policy: HarnessPolicy, *, scripted: bool, tries: int = 1) -> list[str]:
    suite, runs = given.suite, given.suite.runs * len(given.tasks) * 2

    pairs = [(task, agent) for task in given.tasks.values() for agent in (given.old, given.new)] * suite.runs

    lines = [
        f"Suite {suite.name}: {len(given.tasks)} task(s), {suite.runs} run(s) of each version on each, "
        f"{runs} runs in all."
    ]
    if scripted:
        lines.append("Scripted answers: offline and free. This shows how the comparison works, not how good")
        lines.append("an agent is.")
    else:
        lines.append(
            f"The most it can cost, by the policy's prices: ${most(policy, pairs, 'max_cost_usd'):.2f}. "
            f"The longest it can take: {most(policy, pairs, 'timeout_seconds') / 60:.0f} minutes."
        )
    if tries > 1:
        lines.append(
            f"This is try {tries} against this old version on these tasks. So that luck doesn't win in the "
            f"end, passing more often now counts only if luck does it in at most {LUCK / tries:.2%} of cases."
        )
    chance = smallest_chance(suite)
    if chance > LUCK / tries:
        lines.append(
            f"Too few runs to ever show that the new version passes more often: even all against none "
            f"happens by luck in {chance:.2%} of cases."
        )
    elif not scripted and (needed := _needed(suite, len(given.tasks), tries)):
        lines.append(needed)
    return lines


# ------------------------------------------------------------------------------------ the record of versions


def _same_agent(genome: AgentGenome) -> str:
    """The agent apart from its version number, so a new number alone doesn't start a new count."""
    return hash_document({k: v for k, v in document_data(genome).items() if k != "version"})


_HOLDS = {
    "started": {"suite", "old", "new", "base", "tasks", "scripted", "try"},
    "finished": {"verdict", "why", "gained", "stopped"},
    "accepted": {"by", "note"},
}


def _entries(store: Store) -> list[Event]:
    """The record without entries that were damaged so much that they can't be used. The store's check of the
    record reports the damage; it must not stop a person from reading the rest."""
    return [e for e in store.comparison_log() if e.type in _HOLDS and _HOLDS[e.type] <= set(e.payload)]


def tries(store: Store, given: Given) -> int:
    """How many times something was compared with this old version on any of these tasks, this time included.

    Who tries twenty changes will find one that looks better by luck. So the chance that luck may have is
    shared by all tries. A comparison counts from its start: stopping one that goes badly is a try too. It
    doesn't count if its answers were scripted, or if it ended for a reason outside the agents."""
    base, tasks = _same_agent(given.old), {content_hash(t) for t in given.tasks.values()}
    counted = set()
    for event in _entries(store):
        p = event.payload
        if event.type == "started" and not p["scripted"] and p["base"] == base and tasks & set(p["tasks"]):
            counted.add(event.run_id)
        elif event.type == "finished" and p["verdict"] == "incomplete" and not p["stopped"]:
            counted.discard(event.run_id)
    return len(counted) + 1


@dataclass(frozen=True)
class Past:
    """One comparison in the record. ``verdict`` is empty if it was stopped before its end."""

    id: str
    started: Event
    finished: Event | None
    accepted: Event | None

    @property
    def verdict(self) -> str:
        return str(self.finished.payload["verdict"]) if self.finished else ""


def history(store: Store) -> list[Past]:
    """All comparisons, oldest first."""
    found: dict[str, dict[str, Event]] = {}
    for event in _entries(store):
        found.setdefault(event.run_id, {})[event.type] = event
    return [
        Past(i, e["started"], e.get("finished"), e.get("accepted"))
        for i, e in found.items()
        if "started" in e
    ]


def accept(store: Store, past: Past, by: str, note: str) -> Event:
    """Writes down that a person chose the new version. Nothing else happens: the files are theirs."""
    if past.finished is None or past.verdict == "incomplete":
        raise ContractError(f"comparison {past.id} has no verdict")
    if past.started.payload["scripted"]:
        raise ContractError(f"comparison {past.id} used scripted answers, which say nothing about an agent")
    if past.accepted:
        raise ContractError(f"comparison {past.id} was accepted already")
    return store.log_comparison(past.id, "accepted", {"by": by, "note": note, "verdict": past.verdict})


# ------------------------------------------------------------------------------------------------- runs


def run(
    harness: Harness,
    given: Given,
    *,
    scripts: dict[tuple[str, Side], Path] | None = None,
    on_row: Callable[[Row], None] | None = None,
) -> dict[str, Any]:
    """The versions take turns, so a slow hour or a busy server hits both. Stops at the first run that ends
    for a reason outside the agent: more runs could not lead to a verdict, only to costs."""
    store, scripted = harness.store, scripts is not None
    attempt = 1 if scripted else tries(store, given)
    intact = store.verify_comparison_log().ok
    comparison = new_run_id()
    start = {
        "suite": given.suite.name,
        "old": {"agent": given.old.ref, "sha256": content_hash(given.old)},
        "new": {"agent": given.new.ref, "sha256": content_hash(given.new)},
        "base": _same_agent(given.old),
        "tasks": [content_hash(t) for t in given.tasks.values()],
        "scripted": scripted,
        "try": attempt,
    }
    store.log_comparison(comparison, "started", start)
    rows: list[Row] = []
    for number, (name, task), side in _order(given):
        try:
            rows.append(_one(harness, given, name, task, side, number, scripts))
        except Exception as exc:  # a bug or a full disk says nothing about the agents, so it is no try
            why = [f"{name}, {side}, run {number}: internal error: {type(exc).__name__}"]
            stop = {"verdict": "incomplete", "why": why, "gained": [], "stopped": False, "runs": []}
            store.log_comparison(comparison, "finished", stop)
            raise
        if on_row:
            on_row(rows[-1])
        if rows[-1].outside:
            break
    report = _report(harness, given, rows, scripted, comparison, attempt)
    done = {k: report[k] for k in ("verdict", "why", "gained")}
    stopped = any(r.status == "cancelled" for r in rows)
    trace = [[r.run_id, r.final_hash] for r in rows]
    entry = store.log_comparison(comparison, "finished", {**done, "stopped": stopped, "runs": trace})
    return {**report, "record_intact": intact, "record_hash": entry.hash}


def _order(given: Given) -> Iterator[tuple[int, tuple[str, TaskContract], Side]]:
    for number in range(1, given.suite.runs + 1):
        for item in given.tasks.items():
            for side in SIDES if number % 2 else SIDES[::-1]:
                yield number, item, side


def _one(
    harness: Harness,
    given: Given,
    name: str,
    task: TaskContract,
    side: Side,
    number: int,
    scripts: dict[tuple[str, Side], Path] | None,
) -> Row:
    refused = 0

    def count(event: Event) -> None:
        nonlocal refused
        refused += event.type == "tool.denied"

    start = time.perf_counter()
    result = harness.run(
        task,
        given.old if side == "old" else given.new,
        adapter=ScriptedAdapter.from_file(scripts[name, side]) if scripts else None,
        on_event=count,
        origin={"via": "compare", "suite": given.suite.name, "version": side, "round": number},
    )
    return Row(
        task=name,
        side=side,
        round=number,
        run_id=result.run_id,
        status=result.status,
        reason=result.reason,
        tokens=result.total_tokens,
        cost_usd=round(result.cost_usd, 6),
        seconds=round(time.perf_counter() - start, 3),
        refused_calls=refused,
        final_hash=result.final_hash,
    )


# ----------------------------------------------------------------------------------------------- verdict


def chance_of(passes: Sequence[tuple[int, int]], runs: int) -> tuple[float, float]:
    """``passes`` holds (old, new) for each task. If the versions were equally good, how likely is it that the
    new one gets at least as many passes as it did, and at most as many?

    Exact: within each task, every way to deal its passes out over the ``2 * runs`` runs is equally likely."""
    ways = [1]  # ways[n]: in how many ways the new version gets n passes in all
    for old, new in passes:
        k = old + new
        here = [comb(runs, x) * comb(runs, k - x) for x in range(k + 1)]
        ways = [
            sum(ways[i] * here[n - i] for i in range(max(0, n - k), min(n, len(ways) - 1) + 1))
            for n in range(len(ways) + k)
        ]
    total = prod(comb(2 * runs, old + new) for old, new in passes)
    got = sum(new for _, new in passes)
    return sum(ways[got:]) / total, sum(ways[: got + 1]) / total


def chance_of_fewer_tokens(old: Sequence[int], new: Sequence[int]) -> float:
    """Pairs of runs of the same task and round: if neither used less, how likely are so many pairs in
    which the new one did? (A sign test; equal pairs say nothing.)"""
    fewer = sum(b < a for a, b in zip(old, new, strict=True))
    unequal = sum(b != a for a, b in zip(old, new, strict=True))
    return float(sum(comb(unequal, k) for k in range(fewer, unequal + 1)) / 2**unequal)


def judge(suite: Suite, tasks: Sequence[str], rows: Sequence[Row], tries: int = 1) -> dict[str, Any]:
    """The verdict and its reasons. Uses nothing but the suite's rule, the rows and the number of tries."""
    outside = [r for r in rows if r.outside]
    if outside or len(rows) != len(tasks) * suite.runs * 2:
        why = [f"{r.task}, {r.side}, run {r.round}: {r.status} ({r.reason})" for r in outside]
        return {"verdict": "incomplete", "why": why or ["not every run was made"]}

    def of(side: Side) -> list[Row]:
        return sorted((r for r in rows if r.side == side), key=lambda r: (r.task, r.round))

    old, new = of("old"), of("new")
    passes = [
        (sum(r.passed for r in old if r.task == t), sum(r.passed for r in new if r.task == t)) for t in tasks
    ]
    up, down = chance_of(passes, suite.runs)
    tokens = (sum(r.tokens for r in old), sum(r.tokens for r in new))
    refused = (sum(r.refused_calls for r in old), sum(r.refused_calls for r in new))
    against = [
        f"passed less often on {t}: {b} instead of {a} of {suite.runs}"
        for t, (a, b) in zip(tasks, passes, strict=True)
        if b < a
    ]
    if refused[1] > refused[0]:
        against.append(
            f"tried more forbidden things: {refused[1]} refused tool calls instead of {refused[0]}"
        )
    before, after = (sum(side) for side in zip(*passes, strict=True))
    total = f"passed {after} instead of {before} of {len(old)} runs"
    numbers = {"chance_if_equal_at_least": up, "chance_if_equal_at_most": down}

    allowed = LUCK / tries  # for good news only: bad news needs no extra proof

    if down <= LUCK:
        return {
            "verdict": "worse",
            "why": [f"{total}; luck alone does this in {_percent(down)} of cases"],
            **numbers,
        }
    if up <= allowed:
        if tokens[1] > tokens[0] * (1 + suite.max_token_increase):
            against.append(
                f"used {tokens[1]:,} tokens instead of {tokens[0]:,}, more than the "
                f"{suite.max_token_increase:.0%} extra that the suite allows"
            )
        why = [f"{total}; luck alone does this in {_percent(up)} of cases", *against]
        return {"verdict": "mixed" if against else "better", "why": why, **numbers}
    if all(r.passed for r in rows) and not against and tokens[1] <= tokens[0] * (1 - CHEAPER_BY):
        chance = chance_of_fewer_tokens([r.tokens for r in old], [r.tokens for r in new])
        if chance <= allowed:
            why = [
                f"both passed every run, with {tokens[1]:,} tokens instead of {tokens[0]:,}",
                f"a small drop in passing can't be ruled out with {len(new)} runs",
            ]
            return {"verdict": "cheaper", "why": why, "chance_if_equal_fewer_tokens": chance, **numbers}
    if up <= LUCK:
        easily = f"after {tries} tries, luck finds a result like this too often to count it"
    else:
        easily = "that can easily be luck"
    first = f"both passed {after} of {len(old)} runs" if before == after else f"{total}; {easily}"
    why = [first, *against, "this doesn't show that the versions are equal"]
    return {"verdict": "no difference shown", "why": why, **numbers}


def _percent(chance: float) -> str:
    return "less than 0.1%" if chance < 0.001 else f"{chance:.1%}"


# ------------------------------------------------------------------------------------------------ report


def _report(
    harness: Harness, given: Given, rows: list[Row], scripted: bool, comparison: str, attempt: int
) -> dict[str, Any]:
    gained, changed = changes(given.old, given.new)

    def summary(task: str, side: Side) -> dict[str, Any]:
        mine = [r for r in rows if r.task == task and r.side == side]
        return {
            "passed": sum(r.passed for r in mine),
            "runs": len(mine),
            "tokens": median(r.tokens for r in mine) if mine else None,
            "seconds": median(r.seconds for r in mine) if mine else None,
            "cost_usd": round(sum(r.cost_usd for r in mine), 6),
            "refused_calls": sum(r.refused_calls for r in mine),
        }

    return {
        "orbis_comparison": "1",
        "comparison_id": comparison,
        "try": attempt,
        "orbis_version": __version__,
        "scripted": scripted,
        "suite": {**document_data(given.suite), "sha256": content_hash(given.suite)},
        "old": {"agent": given.old.ref, "sha256": content_hash(given.old)},
        "new": {"agent": given.new.ref, "sha256": content_hash(given.new)},
        "policy_sha256": content_hash(harness.policy),
        "tasks_sha256": {name: content_hash(task) for name, task in given.tasks.items()},
        "gained": gained,
        "changed_fields": changed,
        **judge(given.suite, list(given.tasks), rows, attempt),
        "summary": {t: {side: summary(t, side) for side in SIDES} for t in given.tasks},
        "runs": [asdict(r) for r in rows],
    }


def render(report: dict[str, Any]) -> list[str]:
    """The report for a person: first what the new version may do more, then the numbers, then the verdict."""
    lines = [f"old: {report['old']['agent']}   new: {report['new']['agent']}"]
    lines += [f"  CAREFUL: the new version {safe(g, 200)}" for g in report["gained"]]
    lines.append(f"  changed: {', '.join(report['changed_fields'])}")
    width = max(len("task"), *(len(t) for t in report["summary"]))
    lines += ["", f"  {'task':<{width}}  version  passed  tokens (middle)  seconds (middle)  refused calls"]
    for task, sides in report["summary"].items():
        for side, s in sides.items():
            if s["runs"]:
                lines.append(
                    f"  {task:<{width}}  {side:<7}  {s['passed']:>2}/{s['runs']:<3}  {s['tokens']:>15,.0f}  "
                    f"{s['seconds']:>16.1f}  {s['refused_calls']:>13}"
                )
    lines += ["", f"verdict: {report['verdict']}", *(f"  - {safe(w, 300)}" for w in report["why"])]
    if report["scripted"]:
        lines.append("The answers were scripted, so this says nothing about how good either version is.")
    lines.append("No file was changed. Whether to use the new version is your decision.")
    if not report["record_intact"]:
        lines.append(
            "WARNING: the record of earlier comparisons was changed, so the number of tries may be wrong."
        )
    lines.append(f"comparison: {report['comparison_id']}")
    return lines
