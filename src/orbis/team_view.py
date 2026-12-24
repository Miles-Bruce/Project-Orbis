"""``orbis trace --tree``: every run of a team, from the traces alone. Reads only.

Each caller's trace names its child runs and holds the final hash of each child's trace, so one intact root
trace vouches for the whole team."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import RunNotFound
from .store import RunRecord, Store
from .trace import safe


@dataclass
class Node:
    run_id: str
    run: RunRecord | None  # None: ORBIS stopped before the child run was created
    kind: str = "root"
    agent: str = ""
    reason: str = ""
    status: str = ""
    verdict: str = ""  # of a review: what it told the harness
    linked_hash: str | None = None  # what the caller's trace says the child's final hash is
    checks: list[dict[str, Any]] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)
    piece: str = ""  # of a created team (M8): what it did, in which round, after whom
    asked: list[str] = field(default_factory=list)  # its questions to others of the team (M11)
    waited: list[str] = field(default_factory=list)  # pieces this agent planned and nobody started
    loop: bool = False  # it is listed below itself, which no real run can be


def load_tree(store: Store, run_id: str, above: tuple[str, ...] = ()) -> Node:
    if run_id in above:  # only possible in a database that was tampered with
        return Node(run_id, None, loop=True)
    try:
        run = store.get_run(run_id)
    except RunNotFound:
        return Node(run_id, None)
    events = store.events(run_id)
    node = Node(run_id, run, agent=run.agent_ref or "", status=run.status)
    made = {str(e.payload.get("agent")) for e in events if e.type == "agent.created"}
    begun = {
        (e.payload.get("round"), e.payload.get("piece")) for e in events if e.type == "delegation.started"
    }
    ended = {e.payload.get("child_run"): e.payload for e in events if e.type == "delegation.finished"}
    for e in events:
        if e.type == "verification.result":
            node.checks = [c for c in e.payload.get("checks") or [] if isinstance(c, dict)]
        elif e.type == "question.asked":
            node.asked.append(f"{safe(e.payload.get('piece'), 32)}: {safe(e.payload.get('question'), 160)}")
        elif e.type == "team.planned":
            number = e.payload.get("round")
            node.waited += [
                f"{safe(x.get('id'), 32)} ({safe(x.get('agent'), 68)}), round {number}"
                for x in e.payload.get("pieces") or []
                if (number, x.get("id")) not in begun
            ]
        elif e.type == "delegation.started":
            p = e.payload
            child = load_tree(store, str(p.get("child_run")), (*above, run_id))
            child.kind, child.reason = str(p.get("kind")), str(p.get("reason"))
            child.agent = str(p.get("agent_ref"))
            end = ended.get(p.get("child_run"), {})
            child.linked_hash = end.get("child_hash")
            if child.kind == "piece":
                needs = ", ".join(safe(n, 32) for n in p.get("needs") or [])
                child.piece = f"{safe(p.get('piece'), 32)}, round {p.get('round')}" + (
                    f", after {needs}" if needs else ""
                )
                if p.get("agent") in made:
                    child.piece += f"; agent created by {safe(node.agent, 60)}"
            if child.kind == "review":
                child.verdict = review_result(end.get("result"))
            node.children.append(child)
    return node


def review_result(result: Any) -> str:
    """ "passed: ..." or "not passed: ...": a review's run can succeed and still say no."""
    if not isinstance(result, dict) or "passed" not in result:
        return "no result"
    return f"{'passed' if result['passed'] else 'not passed'}: {safe(result.get('detail'), 160)}"


def _use(run: RunRecord | None) -> tuple[int, int, int, float]:
    if run is None:
        return 0, 0, 0, 0.0
    u = run.usage
    tokens = int(u.get("input_tokens", 0)) + int(u.get("output_tokens", 0))
    return int(u.get("steps", 0)), int(u.get("tool_calls", 0)), tokens, run.cost_usd


def _use_text(use: tuple[int, int, int, float]) -> str:
    steps, calls, tokens, cost = use
    return f"steps {steps}, tool calls {calls}, tokens {tokens:,}, est. cost ${cost:.4f}"


def render_tree(node: Node) -> str:
    lines = [f"{safe(node.agent, 60)}  {node.status}  run {node.run_id}"]
    _details(node, "  ", lines)
    _children(node, "", lines)
    if node.children:
        own = _use(node.run)
        for child in node.children:
            own = tuple(a - b for a, b in zip(own, _use(child.run), strict=True))  # type: ignore[assignment]
        lines += [
            "",
            f"{_count(node) - 1} child run(s)",
            f"the first agent itself: {_use_text((own[0], own[1], own[2], max(0.0, own[3])))}",
            f"the whole team:         {_use_text(_use(node.run))}",
        ]
    return "\n".join(lines)


def _children(node: Node, indent: str, lines: list[str]) -> None:
    for i, child in enumerate(node.children):
        last = i == len(node.children) - 1
        status = child.status if child.run is not None else "never started"
        lines.append(
            f"{indent}{'`-' if last else '|-'} {safe(child.kind, 12)}: {safe(child.agent, 60)}  {status}  "
            f"run {safe(child.run_id, 40)}"
        )
        deeper = indent + ("   " if last else "|  ")
        if child.piece:
            lines.append(f"{deeper}  piece: {child.piece}")
        lines.append(f"{deeper}  why: {safe(child.reason, 200)}")
        _details(child, deeper + "  ", lines)
        _children(child, deeper, lines)


def _details(node: Node, indent: str, lines: list[str]) -> None:
    lines.append(f"{indent}used: {_use_text(_use(node.run))}")
    lines += [f"{indent}asked {question}" for question in node.asked]
    lines += [f"{indent}planned, but never started: {w}" for w in node.waited]
    if node.verdict:
        lines.append(f"{indent}review {node.verdict}")
    elif node.checks:
        marks = ", ".join(
            f"{'PASS' if c.get('passed') else 'FAIL'} {safe(c.get('check'), 60)}" for c in node.checks
        )
        lines.append(f"{indent}checks: {marks}")


def _count(node: Node) -> int:
    return 1 + sum(_count(c) for c in node.children)


def tree_problems(store: Store, node: Node) -> list[str]:
    """What is wrong with any trace of the team, or with the links between them. Empty: all intact."""
    problems: list[str] = []
    if node.run is not None:
        report = store.verify_chain(node.run_id)
        if not report.ok:
            problems.append(f"run {node.run_id}: {report.reason} (at event {report.first_bad_seq})")
    for child in node.children:
        if child.loop:
            problems.append(f"run {child.run_id} is listed as its own child")
        elif child.linked_hash is not None and (
            child.run is None or child.run.last_hash != child.linked_hash
        ):
            problems.append(f"run {child.run_id} is not the one its caller's trace recorded")
        problems += tree_problems(store, child)
    return problems
