"""Human-readable rendering of a run's trace.

Everything shown may contain text produced by a model or a tool, so control characters are stripped:
otherwise a model could emit terminal escape codes that rewrite what you see.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from .redaction import show_hidden
from .store import Event, RunRecord

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def safe(text: Any, limit: int = 160) -> str:
    """Single-line, length-limited text without control characters, and with invisible ones shown."""
    s = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, sort_keys=True)
    s = show_hidden(_CONTROL.sub("?", s)).replace("\n", "\\n").replace("\t", " ")
    return s if len(s) <= limit else s[: limit - 3] + "..."


_PREVIEW_TOTAL = re.compile(r"\.\.\.\[(\d+) chars total\]\Z")


def _args(arguments: Any) -> str:
    if not isinstance(arguments, dict):
        return safe(arguments, 80)
    parts = []
    for k, v in arguments.items():
        if isinstance(v, str) and len(v) > 40:
            # Long values are stored as a preview ending "...[N chars total]"; report the real length.
            total = _PREVIEW_TOTAL.search(v)
            parts.append(f"{k}=<{total.group(1) if total else len(v)} chars>")
        else:
            parts.append(f"{k}={safe(v, 40)}")
    return ", ".join(parts)


def summarize(event: Event) -> str:
    """One line about an event. A damaged one is shown as it is, so the rest of the trace stays readable."""
    try:
        text = _summarize(event)
    except (AttributeError, KeyError, TypeError, ValueError):
        text = f"(unexpected content) {safe(event.payload, 200)}"
    return safe(text, 4000)


def _summarize(event: Event) -> str:
    p = event.payload
    t = event.type
    if t == "run.created":
        text = f"task={p.get('task_id')} agent={p.get('agent')} model={p.get('provider')}/{p.get('model')}"
        return text + _origin_summary(p.get("origin")) + _parent_summary(p.get("parent"))
    if t == "run.started":
        lim = p.get("limits", {})
        return (
            f"tools={p.get('tools')} steps<={lim.get('max_steps')} tools<={lim.get('max_tool_calls')} "
            f"tokens<={lim.get('max_tokens')} cost<=${lim.get('max_cost_usd')} "
            f"timeout={lim.get('timeout_seconds')}s attempts<={lim.get('max_attempts')}"
            + _project_summary(p.get("project"))
        )
    if t == "run.rejected":
        return safe(p.get("reason"), 300)
    if t == "mcp.connected":
        info = p.get("server_info") if isinstance(p.get("server_info"), dict) else {}
        label = f"{safe(info.get('name'), 40)} {safe(info.get('version'), 20)}" if info else "unnamed"
        return (
            f"server {safe(p.get('server'), 40)} ({label}, protocol {safe(p.get('protocol'), 12)}): "
            f"approved tools checked {safe(p.get('tools'), 160)}"
        )
    if t == "approval.requested":
        return f"{safe(p.get('name'), 40)}({_args(p.get('arguments'))}) risk={safe(p.get('risk'), 12)}"
    if t in ("approval.granted", "approval.denied"):
        return f"{safe(p.get('name'), 40)}: {safe(p.get('reason'), 160)}"
    if t == "model.request":
        return f"step {p.get('step')}"
    if t == "checkpoint.saved":
        return f"{safe(p.get('stage'), 16)} step {p.get('step')} tool_calls {p.get('tool_calls')}"
    if t == "run.resumed":
        bits = [f"from checkpoint at event {p.get('checkpoint_seq')}", f"steps {p.get('steps')}"]
        bits.append(f"cost so far ${p.get('cost_usd', 0):.4f}")
        lost = p.get("lost_model_call")
        if isinstance(lost, dict):
            bits.append(
                f"lost model call charged ${lost.get('cost_usd', 0):.4f} ({safe(lost.get('basis'), 12)})"
            )
        flight = p.get("in_flight")
        if isinstance(flight, dict):
            bits.append(f"interrupted call {safe(flight.get('name'), 40)}: {safe(flight.get('outcome'), 24)}")
        return ", ".join(bits)
    if t in ("run.interrupted", "run.resume_failed"):
        return safe(p.get("reason"), 300)
    if t == "replay.diverged":
        return safe(p.get("detail"), 300)
    if t == "budget.reply_capped":
        return (
            f"step {p.get('step')}: reply limit {p.get('max_output_tokens')} tokens "
            f"(configured {p.get('configured')}) so the {safe(p.get('reason'), 10)} limit cannot be exceeded"
        )
    if t == "budget.nearly_out":
        return f"told the agent: {p.get('turns_left')} turns and {p.get('tool_calls_left')} tool calls left"
    if t == "model.response":
        calls = p.get("tool_calls") or []
        bits = []
        if p.get("text"):
            bits.append(f'"{safe(p["text"], 90)}"')
        if calls:
            bits.append("calls " + ", ".join(safe(c.get("name"), 30) for c in calls))
        served = p.get("served_by")
        if served:
            bits.append(f"served_by={served}")
        bits.append(f"tokens {p.get('input_tokens', 0)}+{p.get('output_tokens', 0)}")
        bits.append(f"${p.get('cost_usd', 0):.4f}")
        return "  ".join(bits)
    if t == "tool.requested":
        return f"{safe(p.get('name'), 40)}({_args(p.get('arguments'))})"
    if t == "tool.denied":
        return f"{safe(p.get('name'), 40)} DENIED: {safe(p.get('reason'), 200)}"
    if t == "tool.completed":
        return f"{safe(p.get('name'), 40)} -> {safe(p.get('summary'), 120)}"
    if t == "tool.failed":
        return f"{safe(p.get('name'), 40)} FAILED: {safe(p.get('error'), 200)}"
    if t == "agent.created":
        return (
            f"{safe(p.get('agent'), 60)} by {safe(p.get('created_by'), 60)} for {safe(p.get('for'), 40)}: "
            f"{safe(p.get('reason'), 120)}"
        )
    if t == "team.planned":
        pieces = [f"{safe(x.get('id'), 32)} ({safe(x.get('agent'), 40)})" for x in p.get("pieces") or []]
        return f"round {p.get('round')}: {', '.join(pieces)}: {safe(p.get('reason'), 120)}"
    if t == "question.asked":
        who = f"{safe(p.get('agent'), 60)}, who did {safe(p.get('piece'), 32)}"
        return f"to {who}: {safe(p.get('question'), 200)}"
    if t == "question.answered":
        said = (
            f'"{safe(p.get("text"), 200)}"'
            if p.get("answered")
            else f"NO ANSWER: {safe(p.get('problem'), 160)}"
        )
        tokens = f"{p.get('input_tokens', 0)}+{p.get('output_tokens', 0)}"
        return f"{safe(p.get('agent'), 60)}: {said}  tokens {tokens}  ${p.get('cost_usd', 0):.4f}"
    if t == "delegation.started":
        piece = f" {safe(p.get('piece'), 32)}" if p.get("piece") else ""
        return (
            f"{safe(p.get('kind'), 12)}{piece} -> {safe(p.get('agent_ref'), 60)} "
            f"run {safe(p.get('child_run'), 40)}: {safe(p.get('reason'), 120)}"
        )
    if t == "delegation.finished":
        found = p.get("used")
        used: dict[str, Any] = found if isinstance(found, dict) else {}
        return (
            f"{safe(p.get('agent'), 40)} {safe(p.get('status'), 20)}: steps={used.get('steps')} "
            f"tokens={used.get('input_tokens', 0) + used.get('output_tokens', 0)} "
            f"cost=${used.get('cost_usd', 0):.4f} "
            + (
                f"review {'passed' if (p.get('result') or {}).get('passed') else 'NOT passed'}"
                if p.get("kind") == "review"
                else f"files={len(p.get('files') or {})}"
            )
        )
    if t == "limit.exceeded":
        return f"{p.get('limit')}: {p.get('used')} / {p.get('allowed')}"
    if t == "agent.claimed_done":
        return f'attempt {p.get("attempt")}: "{safe(p.get("text"), 120)}"'
    if t == "verification.result":
        checks = p.get("checks") or []
        marks = "; ".join(
            f"{'PASS' if c.get('passed') else 'FAIL'} {safe(c.get('check'), 60)}" for c in checks
        )
        return f"{'PASSED' if p.get('passed') else 'FAILED'}: {marks}"
    if t == "mcp.result_returned":
        sent = p.get("files")
        files: dict[str, Any] = sent if isinstance(sent, dict) else {}
        listed = ", ".join(f"{safe(k, 60)} ({v} chars)" for k, v in list(files.items())[:10])
        return f"sent to the caller: {listed or 'no files'}" + (" (cut to the limit)" if p.get("cut") else "")
    if t == "mcp.call_cancelled":
        return safe(p.get("reason"), 200)
    if t in ("run.applied", "run.apply_failed"):
        done = p.get("done")
        text = (
            f"{len(done) if isinstance(done, list) else 0} change(s) copied into {safe(p.get('folder'), 200)}"
        )
        return text + (f"; then failed: {safe(p.get('error'), 200)}" if t == "run.apply_failed" else "")
    if t == "run.finished":
        changes = p.get("changes")
        changed = f" files_changed={len(changes)}" if isinstance(changes, dict) else ""
        return (
            f"status={p.get('status')} steps={p.get('steps')} tool_calls={p.get('tool_calls')}{changed} "
            f"tokens={p.get('total_tokens')} cost=${p.get('cost_usd', 0):.4f}"
            + (" (conservative estimate)" if p.get("cost_conservative") else "")
            + (f" reason: {safe(p.get('reason'), 120)}" if p.get("reason") else "")
            + (f" note: {safe(p.get('note'), 160)}" if p.get("note") else "")
        )
    if t == "verification.started" and p.get("after"):
        return f"{p.get('checks')} check(s), although the agent did not finish: {safe(p.get('after'), 160)}"
    return safe(p, 200)


def render(run: RunRecord, events: Iterable[Event]) -> str:
    events = list(events)
    lines = [
        f"run {run.run_id}  status={run.status}",
        f"  task={run.task_id}  agent={run.agent_ref}  model={run.provider}/{run.model}",
        f"  hashes: task={(run.task_hash or '')[:12]} genome={(run.genome_hash or '')[:12]} "
        f"policy={(run.policy_hash or '')[:12]}  orbis={run.orbis_version}",
        f"  workspace={run.workspace}",
        "",
    ]
    start = events[0].ts if events else run.created_at
    for ev in events:
        lines.append(f"{ev.ts - start:8.3f}s  {ev.type:<20} {summarize(ev)}")
    lines.append("")
    lines.append(f"final trace hash: {run.last_hash}")
    return "\n".join(lines)


def to_jsonl(events: Iterable[Event]) -> str:
    return "".join(json.dumps(e.to_dict(), ensure_ascii=False, sort_keys=True) + "\n" for e in events)


# Payload keys that legitimately differ between a run and its replay: the replay marker, wall-clock time
# used (which also feeds the checkpoint's hash), and the machine's versions (a replay may run elsewhere).
# Child runs (M4) get new run ids, and so other hashes.
REPLAY_VOLATILE_KEYS = frozenset(
    {
        "replayed_from",
        "elapsed_seconds",
        "checkpoint_sha256",
        "environment",
        "lineage",
        "child_run",
        "child_hash",
    }
)


def comparable(events: list[Event]) -> list[tuple[str, str, Any]]:
    """A run's events with everything that may differ between a run and its replay removed (timestamps,
    run IDs, chain hashes and the replay marker). Two runs "replay identically" when these are equal."""
    return [
        (e.type, e.actor, {k: v for k, v in e.payload.items() if k not in REPLAY_VOLATILE_KEYS})
        for e in events
    ]


def _project_summary(project: Any) -> str:
    if not isinstance(project, dict):
        return ""
    skipped = project.get("skipped")
    parts = [f"{n} {safe(r, 40)}" for r, n in skipped.items()] if isinstance(skipped, dict) else []
    return (
        f" project={safe(project.get('root'), 40)}: copied {project.get('files')} files "
        f"({project.get('bytes')} bytes, listed by {safe(project.get('listed_by'), 12)})"
        + (f", skipped {', '.join(parts)}" if parts else "")
    )


def _parent_summary(parent: Any) -> str:
    if not isinstance(parent, dict):
        return ""
    above = parent.get("agents_above")
    chain = " > ".join(safe(a, 40) for a in above) if isinstance(above, list) else "?"
    return f"; child run ({safe(parent.get('kind'), 12)}) started by {chain}"


def _origin_summary(origin: Any) -> str:
    if not isinstance(origin, dict):
        return ""
    if origin.get("via") == "a2a_server":  # signed in with that caller's token
        return f" via a2a_server from {safe(origin.get('caller'), 64)}; verifiers written by the caller"
    if origin.get("via") == "compare":
        suite, version, number = (safe(origin.get(k), 64) for k in ("suite", "version", "round"))
        return f" for the comparison {suite}: {version} version, run {number}"
    if origin.get("via") == "propose":
        return f" to improve {safe(origin.get('agent'), 80)}: {safe(origin.get('part'), 80)}"
    client = origin.get("client") if isinstance(origin.get("client"), dict) else {}
    name = f"{safe(client.get('name'), 40)} {safe(client.get('version', ''), 20)}".strip() if client else "?"
    text = f" via {safe(origin.get('via'), 20)} (caller says it is {name}, unverified)"
    if origin.get("verifiers_written_by") == "caller":
        text += "; verifiers written by the caller"
    return text
