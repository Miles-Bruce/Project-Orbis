"""The ``orbis`` command. A thin layer over the library: every command maps to a public API call."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sqlite3
import sys
import textwrap
import time
import webbrowser
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

from . import __version__, compare, created, demo, propose, sandbox, sandbox_check, skills, starter
from .a2a_server import CARD_PATH, build_server
from .approvals import TerminalApprover
from .bundle import BundleError, verify_bundle
from .contracts import (
    CREATED,
    AgentGenome,
    HarnessPolicy,
    MemorySettings,
    Suite,
    TaskContract,
    json_schema,
    load_document,
    load_genome,
    load_policy,
    load_task,
)
from .desk import Desk, Job
from .errors import ContractError, OrbisError, ResumeRefused, RunNotFound
from .harness import Harness, RunResult, default_state_dir
from .kit import Kit
from .live import LiveDisplay, LiveView, Screen, can_redraw
from .local_http import ADDRESS
from .mcp import inspect_server, tool_pin
from .mcp_server import McpServerSession
from .memory.store import MemoryStore
from .memory.usage import RunUse, runs_that_used
from .models import ModelAdapter, ReplayAdapter, ScriptedAdapter
from .page import PageServer
from .project import ApplyRefused
from .redaction import Redactor
from .serve import TaskService, load_serve_config
from .store import Event, RunRecord, Store
from .team import AgentRegistry
from .team_view import load_tree, render_tree, tree_problems
from .trace import render, safe, summarize, to_jsonl


def _print(text: str = "") -> None:
    print(text, flush=True)


def _safe(exc: object) -> str:
    """An error message fit for the screen: key shapes and the default secrets' values hidden."""
    return Redactor.from_env(HarnessPolicy().secret_names()).text(str(exc))


def _harness(args: argparse.Namespace, *, agents: bool = False) -> Harness:
    """``agents=True`` for commands that run agents: only they need the team's agent files to be there."""
    policy = _load_policy(args)
    registry = AgentRegistry.load(policy, _policy_path(args).parent) if agents else None
    return Harness(state_dir=args.state_dir or default_state_dir(), policy=policy, agents=registry)


@contextlib.contextmanager
def _display(
    args: argparse.Namespace, title: str, plain: Callable[[Event], None]
) -> Iterator[Callable[[Event], None]]:
    """With --live, in a terminal that can redraw: the live view. Otherwise the plain lines."""
    if not args.live:
        yield plain
        return
    if args.quiet or args.json:
        raise ContractError("--live can't be combined with --quiet or --json")
    if not can_redraw(sys.stdout):
        yield plain
        return
    with LiveDisplay(LiveView(title), Screen(sys.stdout)) as live:
        yield live


def _who() -> Callable[[Event], str]:
    """Names the agent in front of a child run's events, so a team's lines can be told apart."""
    children: dict[str, str] = {}

    def label(event: Event) -> str:
        if event.type == "run.created" and event.payload.get("parent"):
            children[event.run_id] = f"[{safe(str(event.payload.get('agent')).split('@')[0], 20)}] "
        return children.get(event.run_id, "")

    return label


# ------------------------------------------------------------------------------------- commands


def cmd_run(args: argparse.Namespace) -> int:
    task = load_task(args.task)
    genome = load_genome(args.agent)
    adapter: ModelAdapter | None = None
    if args.script and args.replay:
        raise ContractError("use either --script or --replay, not both")
    if args.script:
        adapter = ScriptedAdapter.from_file(args.script)
    elif args.replay:
        adapter = ReplayAdapter.from_file(args.replay, mode="lenient" if args.lenient else "strict")
    with _harness(args, agents=True) as harness:
        start = time.time()
        who = _who()

        def show(event: Event) -> None:
            if args.quiet or args.json:
                return
            _print(f"{event.ts - start:7.2f}s  {who(event)}{event.type:<20} {summarize(event)}")

        if not (args.quiet or args.json):
            model = f"{genome.model.provider}/{genome.model.model}"
            if isinstance(adapter, ScriptedAdapter):
                model = "scripted (offline)"
            elif isinstance(adapter, ReplayAdapter):
                model = f"{adapter.provider}/{adapter.model}, replayed from {args.replay} (offline, free)"
            _print(
                f"ORBIS {__version__}: running task {task.task_id or args.task} with {genome.ref} on {model}"
            )
        # Sensitive tool calls are put to a person only in an interactive terminal; otherwise they are denied.
        interactive = not args.json and sys.stdin.isatty() and sys.stderr.isatty()
        approver = TerminalApprover() if interactive else None
        with _display(args, task.task_id or str(args.task), show) as on_event:
            result = harness.run(
                task, genome, adapter=adapter, on_event=on_event, record=args.record, approver=approver
            )
        _report(result, args.json)
        if not args.json:
            if isinstance(adapter, ReplayAdapter):
                _print("replayed: no model was called and nothing was spent")
                _print("(costs shown are the original run's estimates)")
            if result.recording:
                _print(f"recording: {result.recording}")
        return result.exit_code


def _print_wrapped(text: str, first: str = "", rest: str = "") -> None:
    """Break at spaces to fit the terminal. Piped output keeps its lines whole."""
    width = max(20, shutil.get_terminal_size().columns - 1) if sys.stdout.isatty() else 10**6
    for line in text.splitlines():
        _print(
            textwrap.fill(line, width, initial_indent=first, subsequent_indent=rest, break_long_words=False)
        )


def cmd_new(args: argparse.Namespace) -> int:
    folder: Path = args.folder
    starter.create(folder)
    print(f"created {_safe(folder)} with {', '.join(starter.FILES)}\n")
    print("Try it now, free and offline (the agent's answers are written in advance):")
    if folder.resolve() != Path.cwd():
        print(f'  cd "{_safe(folder)}"' if " " in str(folder) else f"  cd {_safe(folder)}")
    print("  orbis run task.yaml --agent agent.yaml --policy policy.yaml --script script.yaml\n")
    print("Then read README.md there: how to use a real model, and how to make the agent your own.")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    state_dir = Path(args.state_dir or default_state_dir())
    start = time.time()
    who = _who()

    def plain(event: Event) -> None:
        _print(f"{event.ts - start:7.2f}s  {who(event)}{event.type:<20} {summarize(event)}")

    _print_wrapped(demo.INTRO)
    _print()
    result, events = demo.play(
        state_dir, plain, live=not args.plain and can_redraw(sys.stdout), fast=args.fast
    )
    _print("\nWhat happened:")
    for line in demo.story(result, events):
        _print_wrapped(line, "  ", "     ")
    report = result.workspace / "report.md"
    if report.is_file():
        _print(f"\nThe report ({report}):")
        for line in report.read_text(encoding="utf-8").splitlines():
            _print(f"  | {safe(line, 200)}")
    option = f'--state-dir "{args.state_dir}" ' if args.state_dir else ""
    _print("\nLook further:")
    _print_wrapped("who did what, and is the record intact?", "  ", "  ")
    _print(f"    orbis {option}trace {result.run_id} --tree --verify")
    _print_wrapped("every step of the coordinator:", "  ", "  ")
    _print(f"    orbis {option}trace {result.run_id}\n")
    _print_wrapped(
        "Remember: the agents' words were pre-written. This shows what ORBIS does, not how good a model is."
    )
    return result.exit_code


def cmd_compare(args: argparse.Namespace) -> int:
    given = compare.load(args.suite, args.old, args.new)
    if bool(args.old_scripts) != bool(args.new_scripts):
        raise ContractError("--old-scripts and --new-scripts go together")
    if args.out:
        _new_file(args.out)
    scripts = compare.load_scripts(given, args.old_scripts, args.new_scripts) if args.old_scripts else None
    with _harness(args, agents=True) as harness:
        notes = sys.stderr if args.json else sys.stdout
        for line in compare.plan(
            given,
            harness.policy,
            scripted=scripts is not None,
            tries=1 if scripts else compare.tries(harness.store, given),
        ):
            print(line, file=notes, flush=True)
        if scripts is None and not args.yes:
            print("Nothing was run. Add --yes to do it.", file=notes)
            return 2

        def show(row: compare.Row) -> None:
            how = f"{row.tokens:,} tokens, {row.seconds:.1f} s"
            print(
                f"  {row.task}  {row.side}  run {row.round}: {safe(row.status)}, {how}",
                file=notes,
                flush=True,
            )

        report = compare.run(harness, given, scripts=scripts, on_row=show)
    text = json.dumps(report, indent=2)
    # Shown first: after hours of runs, the result must not depend on a file that can't be written.
    _print(text if args.json else "\n" + "\n".join(compare.render(report)))
    if args.out:
        try:
            with args.out.open("x", encoding="utf-8") as file:
                file.write(text + "\n")
        except OSError as exc:
            raise ContractError(f"the report could not be written to {args.out}: {exc.strerror}") from None
    return 0


def _new_file(path: Path) -> None:
    """Checked before the first run, not after the last one."""
    if path.exists():
        raise ContractError(f"{path} exists already; choose a new file")
    if not path.parent.is_dir():
        raise ContractError(f"the folder {path.parent} doesn't exist")


def cmd_propose(args: argparse.Namespace) -> int:
    given = propose.load(args.suite, args.agent, args.by)
    _new_file(args.out)
    if args.scripts:
        propose.load_scripts(given, args.scripts)
    with _harness(args, agents=True) as harness:
        for line in propose.plan(given, harness.policy, args.runs, scripted=args.scripts is not None):
            _print(line)
        if args.scripts is None and not args.yes:
            _print("Nothing was run. Add --yes to do it.")
            return 2
        proposal = propose.run(harness, given, args.runs, scripts=args.scripts, on_line=_print)
        if proposal is None:
            _print("It passed every practice run, so there is nothing to learn from. No file was written.")
            return 0
        propose.write(proposal, args.out)
    _print(f"\nProposed by {proposal.author} (run {proposal.run_id}). Only the instructions change:")
    for line in proposal.diff:
        _print(f"  {line}")
    _print(f"\nWritten to {args.out}. Your agent file is unchanged. A proposal is only an idea; test it:")
    _print(f'  orbis compare "{args.suite}" --old "{args.agent}" --new "{args.out}"')
    return 0


def cmd_comparisons_list(args: argparse.Namespace) -> int:
    with _harness(args) as harness:
        chain = harness.store.verify_comparison_log()
        found = compare.history(harness.store)
    if not found:
        _print("no comparisons yet")
    for past in found:
        p = past.started.payload
        day = time.strftime("%Y-%m-%d %H:%M", time.gmtime(past.started.ts))
        verdict = past.verdict or "stopped before the end"
        extra = " (scripted)" if p["scripted"] else f" (try {p['try']})" if p["try"] > 1 else ""
        _print(
            f"{past.id}  {day}  {safe(p['old']['agent'], 80)} -> {safe(p['new']['agent'], 80)}  "
            f"on {safe(p['suite'])}: {verdict}{extra}"
        )
        if past.accepted:
            who, note = (safe(past.accepted.payload[k], 200) for k in ("by", "note"))
            _print(f"    accepted by {who}{': ' + note if note else ''}")
    if not chain.ok:
        print(
            f"WARNING: this record was changed (entry {chain.first_bad_seq}: {chain.reason})", file=sys.stderr
        )
        return 1
    return 0


def cmd_comparisons_accept(args: argparse.Namespace) -> int:
    with _harness(args) as harness:
        found = [p for p in compare.history(harness.store) if p.id == args.comparison]
        if not found:
            raise ContractError(f"no comparison with id {args.comparison!r}")
        past = found[0]
        if past.finished:
            _print(f"{safe(past.started.payload['new']['agent'], 80)}: {past.verdict}")
            for line in past.finished.payload["gained"]:
                _print(f"  CAREFUL: it {safe(line, 200)}")
            for line in past.finished.payload["why"]:
                _print(f"  - {safe(line, 300)}")
        compare.accept(harness.store, past, args.by, args.note)
        _print(f"written down: accepted by {safe(args.by)}. No file was changed.")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    adapter: ModelAdapter | None = ScriptedAdapter.from_file(args.script) if args.script else None
    with _harness(args, agents=True) as harness:
        start = time.time()
        who = _who()

        def show(event: Event) -> None:
            if not (args.quiet or args.json):
                _print(f"{event.ts - start:7.2f}s  {who(event)}{event.type:<20} {summarize(event)}")

        if not (args.quiet or args.json):
            _print(f"ORBIS {__version__}: resuming run {args.run}")
        interactive = not args.json and sys.stdin.isatty() and sys.stderr.isatty()
        approver = TerminalApprover() if interactive else None
        try:
            with _display(args, f"resumed {args.run}", show) as on_event:
                result = harness.resume(args.run, adapter=adapter, on_event=on_event, approver=approver)
        except ResumeRefused as exc:
            print(f"cannot resume {args.run}: {_safe(exc)}", file=sys.stderr)
            return 2
        _report(result, args.json)
        return result.exit_code


def cmd_diff(args: argparse.Namespace) -> int:
    with _harness(args) as harness:
        try:
            sys.stdout.write(harness.diff(args.run, stat_only=args.stat))
        except ApplyRefused as exc:
            print(f"cannot show changes for {args.run}: {_safe(exc)}", file=sys.stderr)
            return 2
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    with _harness(args) as harness:
        try:
            plan = harness.plan_apply(args.run)
        except ApplyRefused as exc:
            print(f"cannot apply {args.run}: {_safe(exc)}", file=sys.stderr)
            return 2
        if not plan.changes:
            _print(f"run {plan.run_id} changed nothing; your folder is untouched")
            return 0
        _print(f"These changes from run {plan.run_id} will be copied into {plan.folder}:")
        sys.stdout.write(harness.diff(plan.run_id, stat_only=True))
        if not args.yes:
            if not (sys.stdin.isatty() and sys.stderr.isatty()):
                print("cannot apply: no one to confirm; run in a terminal, or add --yes", file=sys.stderr)
                return 2
            sys.stderr.write("Apply them? Type y and press Enter (anything else cancels): ")
            sys.stderr.flush()
            if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                _print("cancelled; your folder is untouched")
                return 1
        done = harness.apply(plan)
        _print(f"applied {len(done)} change(s) to {plan.folder}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    with _harness(args) as harness:
        run_id = harness.store.find_run(args.run).run_id
        out = args.out or Path.cwd() / f"orbis-bundle-{run_id}"
        try:
            path = harness.export(run_id, out, include_files=args.include_files, as_zip=args.zip)
        except BundleError as exc:
            print(f"cannot export {run_id}: {_safe(exc)}", file=sys.stderr)
            return 2
    print(
        "note: the bundle holds the run's prompts, model replies and file contents. Configured secrets and "
        "common key shapes were removed; nothing else was. Read it before sharing (README.txt).",
        file=sys.stderr,
    )
    _print(f"bundle written: {path}")
    _print(f"check it with: orbis verify-bundle {path}")
    return 0


def cmd_verify_bundle(args: argparse.Namespace) -> int:
    try:
        report = verify_bundle(args.path)
    except BundleError as exc:
        print(f"cannot read the bundle: {_safe(exc)}", file=sys.stderr)
        return 2
    if args.json:
        _print(
            json.dumps(
                {
                    "ok": report.ok,
                    "run_id": report.run_id,
                    "final_hash": report.final_hash,
                    "checks": [{"check": c.name, "ok": c.ok, "detail": c.detail} for c in report.checks],
                },
                indent=2,
            )
        )
    else:
        for c in report.checks:
            _print(f"{'PASS' if c.ok else 'FAIL'}  {c.name:<16} {safe(c.detail, 400)}")
        _print()
        _print(f"bundle {'is consistent' if report.ok else 'FAILED its checks'}: run {report.run_id}")
        _print(f"final trace hash: {report.final_hash}")
        _print("compare that hash with one kept elsewhere to know this is the original run")
    return 0 if report.ok else 1


def _report(result: RunResult, as_json: bool) -> None:
    passed = sum(1 for c in result.checks if c.passed)
    if as_json:
        _print(
            json.dumps(
                {
                    "run_id": result.run_id,
                    "status": result.status,
                    "reason": result.reason,
                    **({"note": result.note} if result.note else {}),
                    "steps": result.steps,
                    "tool_calls": result.tool_calls,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "cost_usd": round(result.cost_usd, 6),
                    "cost_conservative": result.cost_conservative,
                    "checks": [
                        {"check": c.check, "passed": c.passed, "detail": c.detail} for c in result.checks
                    ],
                    **({"children": result.children} if result.children else {}),
                    "final_hash": result.final_hash,
                    "workspace": str(result.workspace),
                },
                indent=2,
            )
        )
        return
    _print()
    _print(
        f"status: {result.status}   verifiers: {passed}/{len(result.checks)} passed   "
        f"steps: {result.steps}   "
        f"tool calls: {result.tool_calls}   tokens: {result.total_tokens:,}   "
        f"est. cost: ${result.cost_usd:.4f}{' (conservative)' if result.cost_conservative else ''}"
    )
    if result.reason:
        _print(f"reason: {safe(result.reason, 500)}")
    if result.note:
        _print(f"note: {safe(result.note, 500)}")
    _print(f"run id: {result.run_id}")
    _print(f"workspace: {result.workspace}")
    _print(f"final trace hash: {result.final_hash}")
    if result.children:
        kinds = ", ".join(f"{safe(c['kind'], 12)} {safe(c['agent'], 30)}" for c in result.children)
        _print(f"child runs: {len(result.children)} ({kinds}); their use is included above")
    _print(f"inspect: orbis trace {result.run_id}{' --tree' if result.children else ''}")


def _run_line(r: RunRecord) -> str:
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r.created_at))
    task = safe(r.task_id or "-", 24)
    return f"{r.run_id:<24} {r.status:<16} {when}  {task:<24} {safe(r.agent_ref or '-', 28)}"


def cmd_status(args: argparse.Namespace) -> int:
    with Store(args.state_dir or default_state_dir()) as store:
        store.mark_interrupted_runs()
        if args.run:
            r = store.find_run(args.run)
            if args.json:
                _print(json.dumps(r.__dict__, indent=2, default=str))
            else:
                _print(_run_line(r))
                _print(f"  model={r.provider}/{r.model}  tools={r.effective_tools}  cost=${r.cost_usd:.4f}")
                _print(f"  usage={r.usage}")
                if r.error:
                    _print(f"  reason: {safe(r.error, 500)}")
            return 0
        runs = store.list_runs(args.limit)
        if args.json:
            _print(json.dumps([r.__dict__ for r in runs], indent=2, default=str))
        elif not runs:
            _print("no runs yet")
        else:
            _print(f"{'RUN':<24} {'STATUS':<16} {'CREATED':<17} {'TASK':<24} AGENT")
            for r in runs:
                _print(_run_line(r))
        return 0


def cmd_trace(args: argparse.Namespace) -> int:
    with Store(args.state_dir or default_state_dir()) as store:
        r = store.find_run(args.run)
        if args.tree:
            if args.json:
                raise ContractError("use either --tree or --json, not both")
            node = load_tree(store, r.run_id)
            _print(render_tree(node))
            if not args.verify:
                return 0
            problems = tree_problems(store, node)
            for problem in problems:
                _print(f"TRACE TAMPERED: {problem}")
            if not problems:
                _print("all traces intact, and linked to each other")
            return 1 if problems else 0
        events = store.events(r.run_id)
        if args.verify:
            report = store.verify_chain(r.run_id)
            if report.ok:
                _print(f"trace intact: {report.checked} events, final hash {r.last_hash}")
                return 0
            _print(f"TRACE TAMPERED: {report.reason} (at event {report.first_bad_seq})")
            return 1
        if args.json:
            sys.stdout.write(to_jsonl(events))
        else:
            _print(render(r, events))
        return 0


def cmd_agents_list(args: argparse.Namespace) -> int:
    with Store(args.state_dir or default_state_dir()) as store:
        made = created.created_agents(store, args.limit)
    if not made:
        _print("no agents were created yet (see 'Agents that create agents' in the README)")
        return 0
    for a in made:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(a.created_at))
        _print(f"{safe(a.name, 68)}   {when}   run {a.run_id}")
        _print(f"  for:   {safe(a.purpose, 200)}")
        _print(f"  why:   {safe(a.reason, 200)} (created by {safe(a.created_by, 60)})")
        work = ", ".join(f"{safe(piece, 32)} {safe(status, 20)}" for piece, status in a.work)
        _print(f"  work:  {work or 'never started'}")
    _print("\nKeep one as a file: orbis agents keep <run id> <name>")
    return 0


def cmd_agents_keep(args: argparse.Namespace) -> int:
    """Show an agent's whole text, and save it after a person's yes."""
    with Store(args.state_dir or default_state_dir()) as store:
        run_id = store.find_run(args.run).run_id
        genome = created.find_created(store, run_id, args.name)
    genome = created.renamed(genome, args.as_name or genome.name.removeprefix(CREATED))
    if created.named_in(_load_policy(args), genome.name):
        raise ContractError(
            f"your policy already names {genome.name!r}, and permissions go by name; choose another with --as"
        )
    text = created.as_file(genome, run_id)
    out = args.out or Path(f"{genome.name}.yaml")
    if out.exists():
        raise ContractError(f"{out} exists already; choose a new file with --out")
    for line in text.splitlines():
        _print(safe(line, 1_000_000))
    _print("---- end of the file ----")
    if not args.yes:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            print("not kept: no one to confirm; run in a terminal, or add --yes", file=sys.stderr)
            return 2
        sys.stderr.write(
            f"Another agent wrote these instructions. Keep it as {out}? Type y and press Enter: "
        )
        sys.stderr.flush()
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            _print("not kept")
            return 1
    created.save(genome, text, out)
    _print(f"Kept as {out}. Your policy is unchanged, so no agent can use it yet.")
    _print(
        "To let a planner use it, add it to 'team' in your policy: under agents, and in the planner's list "
        "under delegates."
    )
    return 0


def cmd_cancel(args: argparse.Namespace) -> int:
    with Store(args.state_dir or default_state_dir()) as store:
        r = store.find_run(args.run)
        if store.request_cancel(r.run_id):
            _print(f"cancel requested for {r.run_id}; it will stop before its next step")
            return 0
        _print(f"{r.run_id} is not running (status: {r.status})")
        return 1


def cmd_validate(args: argparse.Namespace) -> int:
    failures = 0
    for path in args.files:
        try:
            doc = load_document(path)
        except ContractError as exc:
            failures += 1
            _print(f"FAIL {_safe(exc)}")
            continue
        kind = {
            TaskContract: "task contract",
            AgentGenome: "agent genome",
            HarnessPolicy: "harness policy",
            Suite: "suite",
        }[type(doc)]
        _print(f"ok   {path}: valid {kind}")
    return 2 if failures else 0


def cmd_skill(args: argparse.Namespace) -> int:
    """Everything a person needs to read before they let an agent use a skill."""
    try:
        text = skills.read(args.folder)
    except skills.SkillError as exc:
        raise ContractError(str(exc)) from None
    skill = skills.parse(text)
    _print(text.rstrip("\n"))
    _print("\n---- end of the skill ----")
    if "allowed-tools" in skill.head:
        _print(
            "It asks for tools (allowed-tools). ORBIS ignores that: only the agent, the task and the policy"
        )
        _print("allow a tool.")
    if others := skills.left_out(args.folder):
        _print(f"Not used by ORBIS: {_safe(', '.join(others))}. If the skill needs them, it won't work here.")
    if skills.sha256(text) == args.sha256:
        _print("It is the text you accepted.")
        return 0
    if args.sha256:
        _print("CAREFUL: this is NOT the text you accepted.")
    _print("If you trust these instructions, add this to the agent file, with the path from there:")
    _print(f"skills:\n  - path: {_safe(args.folder.as_posix())}\n    sha256: {skills.sha256(text)}")
    return 1 if args.sha256 else 0


def cmd_schema(args: argparse.Namespace) -> int:
    _print(json.dumps(json_schema(args.kind), indent=2))
    return 0


def _policy_path(args: argparse.Namespace) -> Path:
    given: Path | None = getattr(args, "policy", None)
    return given or Path(args.state_dir or default_state_dir()) / "policy.yaml"


def _load_policy(args: argparse.Namespace) -> HarnessPolicy:
    """--policy, else <state-dir>/policy.yaml if it exists, else the defaults; then any --project-root."""
    path = _policy_path(args)
    given = getattr(args, "policy", None) is not None
    policy = load_policy(path) if given or path.exists() else HarnessPolicy()
    roots = getattr(args, "project_root", None) or []
    return with_project_roots(policy, roots) if roots else policy


def with_project_roots(policy: HarnessPolicy, entries: Sequence[str]) -> HarnessPolicy:
    """Add (or replace) ``project_roots`` entries given as NAME=FOLDER on the command line.

    Whoever runs the command is the operator, so this is the same as editing the policy file. FOLDER is
    stored as a full path, so the run's recorded policy shows exactly which folder was used."""
    roots = dict(policy.project_roots)
    for entry in entries:
        name, sep, folder = entry.partition("=")
        if not sep or not name.strip() or not folder.strip():
            raise ContractError(f"--project-root must look like NAME=FOLDER, got {entry!r}")
        roots[name.strip()] = str(Path(folder.strip()).expanduser().resolve())
    data = policy.model_dump(mode="json")
    data["project_roots"] = roots
    try:
        return HarnessPolicy.model_validate(data)
    except ValueError as exc:
        raise ContractError(f"--project-root: {exc}") from None


def cmd_mcp_tools(args: argparse.Namespace) -> int:
    """Start one MCP server from the policy and show its tools, their pins and their approval state."""
    policy = _load_policy(args)
    spec = policy.mcp_servers.get(args.server)
    if spec is None:
        names = ", ".join(sorted(policy.mcp_servers)) or "none"
        raise ContractError(f"the policy has no MCP server named {args.server!r} (servers: {names})")
    _print(f"starting MCP server {args.server!r}: {safe(' '.join(spec.command), 200)}")
    conn, tools = inspect_server(args.server, spec)
    try:
        info = conn.server_info if isinstance(conn.server_info, dict) else {}
        _print(
            f"protocol {conn.protocol}; the server calls itself "
            f"{safe(info.get('name', '?'), 40)} {safe(info.get('version', ''), 20)} (unverified)"
        )
        problems = 0
        offered = set()
        for tool in tools:
            name = str(tool["name"])
            offered.add(name)
            pin = tool_pin(tool)
            approval = spec.tools.get(name)
            if approval is None:
                state = "not approved"
            elif approval.pin == pin:
                state = f"APPROVED (risk: {approval.risk})"
            else:
                problems += 1
                state = f"CHANGED since approval: refused until re-approved (approved {approval.pin})"
            _print()
            _print(f"{safe(name, 64)}   {state}")
            _print(f"  pin: {pin}")
            _print(f"  description (from the server, untrusted): {safe(tool.get('description') or '', 300)}")
            annotations = tool.get("annotations")
            if isinstance(annotations, dict) and annotations:
                _print(f"  the server claims: {safe(annotations, 200)} (ignored by ORBIS)")
        for name in sorted(set(spec.tools) - offered):
            problems += 1
            _print()
            _print(f"{name}   MISSING: approved in the policy, but the server no longer offers it")
        _print()
        example = next((t for t in tools if str(t["name"]) not in spec.tools), None)
        if example is None:
            _print("Every tool this server offers is approved in the policy.")
        else:
            _print(f"To approve a tool, add it under mcp_servers.{args.server}.tools in your policy, e.g.:")
            _print(f'    {example["name"]}: {{pin: "{tool_pin(example)}", risk: sensitive}}')
            _print("Use 'risk: low' only for a tool you have checked cannot change anything (it only reads).")
        return 1 if problems else 0
    finally:
        conn.close()


def cmd_mcp_serve(args: argparse.Namespace) -> int:
    """Run ORBIS as an MCP server over stdio, offering run_task_contract (M2.5)."""
    state_dir = Path(args.state_dir or default_state_dir())
    path = args.policy or state_dir / "policy.yaml"
    if not path.is_file():
        raise ContractError(
            f"no harness policy at {path}; `orbis mcp serve` needs one with an mcp_server section (--policy)"
        )
    config = load_serve_config(load_policy(path), path.resolve().parent, state_dir.resolve(), args.script)
    if args.script:
        ScriptedAdapter.from_file(args.script)  # a broken script is an error now, not at the first call
    service = TaskService(config)
    protocol = _protocol_output()
    settings = config.settings
    print(
        f"orbis mcp serve {__version__}: agents {', '.join(sorted(config.agents))}; per session at most "
        f"{settings.max_runs} runs and ${settings.max_total_cost_usd:.2f}; runs stored in {config.state_dir}"
        + ("; scripted model (offline)" if args.script else ""),
        file=sys.stderr,
        flush=True,
    )
    McpServerSession(service, protocol).serve(sys.stdin.buffer)
    return 0


def cmd_a2a_serve(args: argparse.Namespace) -> int:
    """Answer A2A callers on this computer (M6)."""
    state_dir = Path(args.state_dir or default_state_dir())
    path = args.policy or state_dir / "policy.yaml"
    if not path.is_file():
        raise ContractError(
            f"no harness policy at {path}; `orbis a2a serve` needs one with an a2a_server section (--policy)"
        )
    if args.script:
        ScriptedAdapter.from_file(args.script)  # a broken script is an error now, not at the first call
    server, service = build_server(
        load_policy(path), path.resolve().parent, state_dir.resolve(), args.script, args.port
    )
    _print(
        f"orbis a2a serve {__version__}: http://{ADDRESS}:{server.port}{CARD_PATH}\n"
        f"Only programs on this computer with a token can call it. Callers: {', '.join(service.callers)}.\n"
        + ("Scripted model (offline).\n" if args.script else "")
        + "Ctrl+C stops it."
    )
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _print("stopping")
    finally:
        server.server_close()
        service.close()
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    """The page (M10). Without a terminal to press Enter in, it runs until it is stopped."""
    state_dir = Path(args.state_dir or default_state_dir()).resolve()
    folder = args.task if args.task is not None and args.task.is_dir() else None
    task_file = args.task if folder is None else None
    if (task_file is None) != (args.agent is None):
        raise ContractError("to start a task, give both: orbis open <task file> --agent <agent file>")
    # Mistakes in the files are told here, before the page opens.
    policy, script = _load_policy(args), args.script
    agents = AgentRegistry.load(policy, _policy_path(args).parent)
    job = None
    if task_file is not None:
        if script is not None:
            ScriptedAdapter.from_file(script)
        adapter = (lambda: ScriptedAdapter.from_file(script)) if script is not None else None
        job = Job(load_task(task_file), load_genome(args.agent), policy, agents, adapter)
    kit = Kit((folder or Path.cwd()).resolve(), policy, agents, state_dir)
    with Store(state_dir) as store:
        store.mark_interrupted_runs()
    with PageServer(state_dir, args.port, kit) as page:
        _print("Your tasks and agents, in the browser. Only this computer can open the page.")
        if job is not None:
            _print(f"Started task {page.start(job)}. It asks its questions on the page.")
        link, seen = page.link(), args.no_browser or not webbrowser.open(page.link())
        try:
            while True:
                if seen:
                    _print(f"Open this address. It works once:\n  {link}")
                _print("Enter opens it again, Ctrl+C stops it.")
                sys.stdout.flush()
                _wait_for_enter()
                link = page.link(fresh=True)
                seen = args.no_browser or not webbrowser.open(link)
        except KeyboardInterrupt:
            _stop_tasks(page.service.desk)
            _print("stopped")
    return 0


def _stop_tasks(desk: Desk) -> None:
    """The tasks run inside this command, so they end with it. A task notices before its next step."""
    if not desk.running():
        return
    _print("Stopping the task. Ctrl+C again leaves at once.")
    sys.stdout.flush()
    desk.stop_all()
    with contextlib.suppress(KeyboardInterrupt):
        while desk.running():
            time.sleep(0.1)


def _wait_for_enter() -> None:
    """Without a keyboard, waits for Ctrl+C. Windows calls an empty input a terminal, hence EOFError."""
    with contextlib.suppress(EOFError):
        if sys.stdin.isatty():
            input()
            return
    while True:
        time.sleep(1)


def _protocol_output() -> Any:
    """Keep stdout for protocol messages only (T37): take a private copy of it, then point file
    descriptor 1 and ``sys.stdout`` at stderr, so a stray print (ours, a library's or a child
    process's) can never corrupt the protocol."""
    sys.stdout.flush()
    private = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return os.fdopen(private, "wb")


def cmd_version(_args: argparse.Namespace) -> int:
    _print(f"orbis {__version__}")
    return 0


# --------------------------------------------------------------------------------------- memory


def _memory(args: argparse.Namespace) -> tuple[MemoryStore, HarnessPolicy]:
    """The memory store in <state-dir>/memory.db, with the policy's memory limits (or the defaults)."""
    policy = _load_policy(args)
    state_dir = Path(args.state_dir or default_state_dir())
    return MemoryStore(state_dir / "memory.db", policy.memory or MemorySettings()), policy


def _size(n: int) -> str:
    return f"{n:,} bytes"


def cmd_memory_add(args: argparse.Namespace) -> int:
    from_stdin = args.file in (None, "-")
    data = sys.stdin.buffer.read() if from_stdin else Path(args.file).read_bytes()
    source: dict[str, Any] = {"by": "owner", "via": "orbis memory add"}
    if not from_stdin:
        source["file"] = Path(args.file).name
    store, policy = _memory(args)
    named = {name: os.environ.get(name, "") for name in policy.secret_names()}
    with store:
        result = store.add(args.scope, args.name, data, source=source, named_secrets=named)
    item = result.item
    if result.already_stored:
        _print(f"already stored: {item.scope} {item.name} version {item.version} has exactly this content")
    else:
        _print(
            f"stored {item.scope} {item.name} version {item.version}: {_size(item.size)} in {item.pieces} "
            f"piece(s), {result.new_pieces} new ({_size(result.new_stored_bytes)} added after dedup and "
            "compression)"
        )
    return 0


def cmd_memory_copy(args: argparse.Namespace) -> int:
    """Copy one version of an item into another scope: the only way content moves between scopes. The
    copy records where it came from, and the secret check runs again as for any store."""
    store, policy = _memory(args)
    named = {name: os.environ.get(name, "") for name in policy.secret_names()}
    with store:
        info = store.info(args.scope, args.name, args.version)
        data = store.read(args.scope, args.name, info.version)
        source = {
            "by": "owner",
            "via": "orbis memory copy",
            "from": f"{info.scope} {info.name} version {info.version}",
            "from_sha256": info.sha256,
        }
        name = args.as_name or args.name
        result = store.add(args.to_scope, name, data, source=source, named_secrets=named)
    item = result.item
    if result.already_stored:
        _print(f"already stored: {item.scope} {item.name} version {item.version} has exactly this content")
    else:
        _print(
            f"copied {info.scope} {info.name} version {info.version} to {item.scope} {item.name} version "
            f"{item.version} ({_size(item.size)}, {_size(result.new_stored_bytes)} added)"
        )
    return 0


def cmd_memory_get(args: argparse.Namespace) -> int:
    store, _policy = _memory(args)
    with store:
        data = store.read(args.scope, args.name, args.version)
    if args.output is None:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        return 0
    if args.output.exists() and not args.force:
        print(f"error: {args.output} already exists; add --force to overwrite it", file=sys.stderr)
        return 2
    args.output.write_bytes(data)
    print(f"wrote {_size(len(data))} to {args.output} (checked against its SHA-256)", file=sys.stderr)
    return 0


def cmd_memory_list(args: argparse.Namespace) -> int:
    store, _policy = _memory(args)
    with store:
        if args.scope is None:
            rows: list[dict[str, Any]] = [
                {"scope": s.scope, "items": s.names, "versions": s.versions, "bytes": s.logical_bytes}
                for s in store.stats().scopes
            ]
        else:
            rows = [
                {
                    "name": i.name,
                    "version": i.version,
                    "versions": i.versions,
                    "bytes": i.size,
                    "stored_at": i.created_at,
                    "by": i.source.get("by", "?"),
                    "sha256": i.sha256,
                }
                for i in store.list_items(args.scope)
            ]
    if args.json:
        _print(json.dumps(rows, indent=2))
    elif not rows:
        _print("memory is empty" if args.scope is None else f"nothing stored in {args.scope}")
    elif args.scope is None:
        for r in rows:
            _print(
                f"{r['scope']:<40} {r['items']:>6} item(s) {r['versions']:>6} version(s) "
                f"{r['bytes']:>14,} bytes"
            )
    else:
        for r in rows:
            _print(
                f"{r['name']:<50} v{r['version']:<4} ({r['versions']} version(s)) {r['bytes']:>12,} bytes  "
                f"{r['stored_at']}  by {safe(str(r['by']))}"
            )
    return 0


def cmd_memory_search(args: argparse.Namespace) -> int:
    store, _policy = _memory(args)
    with store:
        hits = store.search(args.scope, args.query, limit=args.limit)
        rows = []
        for h in hits:
            text = store.read_range(h.scope, h.name, h.start, h.end - h.start, h.version)
            first = next((ln for ln in text.decode("utf-8").splitlines() if ln.strip()), "")
            rows.append({**vars(h), "first_line": first})
    if args.json:
        _print(json.dumps(rows, indent=2, ensure_ascii=False))
    elif not rows:
        _print("no matches")
    else:
        for i, r in enumerate(rows, 1):
            _print(
                f"{i:>2}. {r['scope']} {r['name']} v{r['version']} bytes {r['start']}-{r['end']} "
                f"(score {r['score']:.2f})\n    {safe(r['first_line'][:100])}"
            )
    return 0


def cmd_memory_forget(args: argparse.Namespace) -> int:
    store, _policy = _memory(args)
    state_dir = Path(args.state_dir or default_state_dir())
    copies = f"{state_dir / 'runs'} (recordings, workspace files) and {state_dir / 'orbis.db'} (run history)"
    with store:
        store.info(args.scope, args.name, args.version)  # fails clearly if there is nothing to forget
        if args.version is None:
            count = next(i.versions for i in store.list_items(args.scope) if i.name == args.name)
            which = f"all {count} version(s)"
            versions = store.versions(args.scope, args.name)
        else:
            which = f"version {args.version}"
            versions = [args.version]
        uses: list[RunUse] | None
        try:
            uses = runs_that_used(state_dir, args.scope, args.name, versions)
        except (sqlite3.Error, ValueError):
            uses = None  # forgetting must not depend on a readable run history
        if not args.yes:
            if not (sys.stdin.isatty() and sys.stderr.isatty()):
                print("cannot forget: no one to confirm; run in a terminal, or add --yes", file=sys.stderr)
                return 2
            known = "" if uses is None else f" {len(uses)} run(s) are known to have stored or read it."
            sys.stderr.write(
                f"This deletes it from memory.db only. Copies can remain in {copies}.{known}\n"
                f"Forget {which} of {args.scope} {args.name}? This can't be undone. Type y: "
            )
            sys.stderr.flush()
            if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                _print("cancelled; nothing was deleted")
                return 1
        result = store.forget(args.scope, args.name, args.version)
    what = f"{_size(result.size)} of content"
    if result.pieces_kept:
        what += (
            f" forgotten, {result.pieces_deleted} piece(s) deleted; {result.pieces_kept} piece(s) stay in "
            "memory.db because other items still use them"
        )
    else:
        what += " removed from memory.db"
    _print(
        f"forgot {args.scope} {args.name} version(s) {', '.join(map(str, result.versions))}: {what}. "
        "The file was compacted."
    )
    _print(f"This does not reach copies in {copies}, exported bundles, backups or snapshots.")
    if uses is None:
        _print("The run history could not be read, so the runs that used it can't be listed.")
    elif uses:
        _print("Runs that stored or read it, whose files and history may hold copies (nothing was deleted):")
        for use in uses:
            did = " and ".join(w for w, yes in (("stored", use.stored), ("read", use.read)) if yes)
            folder = state_dir / "runs" / use.run_id
            _print(f"  {use.run_id} {did} it  {folder if folder.is_dir() else '(its folder is gone)'}")
    return 0


def cmd_memory_verify(args: argparse.Namespace) -> int:
    store, _policy = _memory(args)
    with store:
        report = store.verify()
    for problem in report.problems:
        _print(f"PROBLEM {problem}")
    verdict = "ok" if report.ok else f"{len(report.problems)} problem(s)"
    _print(f"checked {report.pieces_checked} piece(s) and {report.items_checked} item version(s): {verdict}")
    return 0 if report.ok else 1


def cmd_memory_stats(args: argparse.Namespace) -> int:
    store, _policy = _memory(args)
    with store:
        stats = store.stats()
    if args.json:
        data = {
            "file_bytes": stats.file_bytes,
            "logical_bytes": stats.logical_bytes,
            "savings": stats.savings,
            "scopes": [vars(s) for s in stats.scopes],
        }
        _print(json.dumps(data, indent=2))
        return 0
    for s in stats.scopes:
        _print(
            f"{s.scope}: {s.names} item(s), {s.versions} version(s), {s.logical_bytes:,} bytes stored by "
            f"callers; {s.pieces} unique piece(s), {s.unique_bytes:,} bytes before and {s.stored_bytes:,} "
            "after compression"
        )
    _print(f"database file: {stats.file_bytes:,} bytes (pieces, manifests, indexes and free space)")
    if stats.savings is None:
        _print("savings: nothing stored yet")
    elif stats.savings < 0:
        _print(
            "savings: none so far, the file is bigger than what was stored; that is normal for a small store"
        )
    else:
        _print(
            f"savings: {stats.savings:.1%} = 1 - file size / bytes stored by callers (all overhead counted)"
        )
    return 0


# --------------------------------------------------------------------------------------- parser


def _positive(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 100:
        raise argparse.ArgumentTypeError("must be from 1 to 100")
    return value


def cmd_sandbox_install(args: argparse.Namespace) -> int:
    folder = sandbox.default_folder()
    sandbox.check_wasmtime()  # before downloading anything
    if args.file is not None:
        archive = args.file.read_bytes()
    else:
        _print(f"Downloading {sandbox.SOURCE}")
        archive = sandbox.download()
    _print("Checking it and preparing it for this computer (up to a minute) ...")
    about = sandbox.install(archive, folder).about()
    _print(f"The box is ready in {_safe(folder)}: Python {about['python']}, wasmtime {about['wasmtime']}.")
    _print("Try it: orbis sandbox test")
    _print("Agents can use it only if the policy has a sandbox section: see docs/sandbox.md")
    return 0


def cmd_sandbox_test(args: argparse.Namespace) -> int:
    box = sandbox.Box.open()
    _print(f"Running {len(sandbox_check.ATTACKS)} hostile programs in the box (about half a minute).")
    broken = 0
    for attack in sandbox_check.try_all(box):
        broken += bool(attack.problems)
        verdict = "NOT HELD" if attack.problems else "held"
        why = "; ".join(attack.problems) or attack.how
        _print(f"  {verdict:<8}  {attack.name}" + (f": {safe(why, 300)}" if why else ""))
    if broken:
        _print("\nThe box did NOT hold. Let no agent run programs here, and please report it (SECURITY.md).")
        return 1
    _print("\nThe box held. This shows that known attacks fail, not that no attack can work.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orbis",
        description="ORBIS: run AI agents under enforced permissions, budgets and independent verification.",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="where runs are stored (default: $ORBIS_STATE_DIR or ./.orbis)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("demo", help="watch a small team do a job: offline, free, pre-written agents")
    p.add_argument("--fast", action="store_true", help="no pauses between the steps")
    p.add_argument("--plain", action="store_true", help="print lines instead of the live view")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("new", help="create a folder with a small working agent, to change into your own")
    p.add_argument("folder", type=Path, help="the new folder, for example my-agent")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("run", help="run a task with an agent")
    p.add_argument("task", type=Path, help="task contract (YAML)")
    p.add_argument("--agent", type=Path, required=True, help="agent genome (YAML)")
    p.add_argument(
        "--script", type=Path, help="replay a script instead of calling a real model (free, offline)"
    )
    p.add_argument(
        "--replay", type=Path, help="replay a recording made with --record (free, offline, deterministic)"
    )
    p.add_argument(
        "--lenient",
        action="store_true",
        help="with --replay: report request differences in the trace instead of stopping",
    )
    p.add_argument("--record", action="store_true", help="save every model call to the run's recording.jsonl")
    p.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    p.add_argument(
        "--live", action="store_true", help="one view that changes in place (plain lines if it can't)"
    )
    p.add_argument("--quiet", action="store_true", help="only print the final summary")
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    p.add_argument(
        "--project-root",
        action="append",
        metavar="NAME=FOLDER",
        help="add a project_roots entry to the policy for this command (repeatable)",
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("compare", help="is a new version of an agent better? the same tasks, many runs each")
    p.add_argument("suite", type=Path, help="suite file (YAML): the tasks, the runs and the rule")
    p.add_argument("--old", type=Path, required=True, help="agent file you use now")
    p.add_argument("--new", type=Path, required=True, help="agent file that may replace it")
    p.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    p.add_argument("--old-scripts", type=Path, metavar="FOLDER", help="one script per task: free, offline")
    p.add_argument("--new-scripts", type=Path, metavar="FOLDER", help="the same for the new version")
    p.add_argument("--yes", action="store_true", help="really start the runs, which can cost money")
    p.add_argument("--out", type=Path, help="also write the full report, with every run, to a new JSON file")
    p.add_argument("--json", action="store_true", help="print the full report as JSON")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("propose", help="let an agent propose better instructions for another agent")
    p.add_argument("suite", type=Path, help="suite file (YAML) with practice tasks")
    p.add_argument("--agent", type=Path, required=True, help="agent file to improve; it is never changed")
    p.add_argument("--by", type=Path, required=True, help="agent file of the one that proposes")
    p.add_argument("--out", type=Path, required=True, help="new file for the proposed version")
    p.add_argument("--runs", type=_positive, default=2, help="runs of each practice task (default: 2)")
    p.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    p.add_argument(
        "--scripts", type=Path, metavar="FOLDER", help="one script per practice task: free, offline"
    )
    p.add_argument("--yes", action="store_true", help="really start the runs, which can cost money")
    p.set_defaults(func=cmd_propose)

    p = sub.add_parser("comparisons", help="the record of comparisons, and of which versions you accepted")
    comparisons = p.add_subparsers(dest="comparisons_command", required=True)
    q = comparisons.add_parser("list", help="every comparison, its verdict, and whether the record is intact")
    q.set_defaults(func=cmd_comparisons_list)
    q = comparisons.add_parser("accept", help="write down that you chose the new version (changes no file)")
    q.add_argument("comparison", help="the comparison's id")
    q.add_argument("--by", required=True, help="who decided")
    q.add_argument("--note", default="", help="why")
    q.set_defaults(func=cmd_comparisons_accept)

    p = sub.add_parser("resume", help="continue an interrupted run from its last checkpoint")
    p.add_argument("run", help="run id (or a unique part of it)")
    p.add_argument("--script", type=Path, help="continue with a script instead of the real model (offline)")
    p.add_argument("--policy", type=Path, help="harness policy: must be the one the run started with")
    p.add_argument(
        "--project-root",
        action="append",
        metavar="NAME=FOLDER",
        help="add a project_roots entry to the policy for this command (repeatable)",
    )
    p.add_argument(
        "--live", action="store_true", help="one view that changes in place (plain lines if it can't)"
    )
    p.add_argument("--quiet", action="store_true", help="only print the final summary")
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser("diff", help="show what a run changed in its workspace")
    p.add_argument("run", help="run id (or a unique part of it)")
    p.add_argument("--stat", action="store_true", help="only list the changed files")
    p.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    p.add_argument(
        "--project-root",
        action="append",
        metavar="NAME=FOLDER",
        help="add a project_roots entry to the policy for this command (repeatable)",
    )
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser(
        "apply", help="copy a succeeded project run's changes into the real folder (asks first)"
    )
    p.add_argument("run", help="run id (or a unique part of it)")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    p.add_argument(
        "--project-root",
        action="append",
        metavar="NAME=FOLDER",
        help="add a project_roots entry to the policy for this command (repeatable)",
    )
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("export", help="write an evidence bundle for a finished run")
    p.add_argument("run", help="run id (or a unique part of it)")
    p.add_argument(
        "--out", type=Path, help="new folder (or .zip) to write (default: ./orbis-bundle-<run-id>)"
    )
    p.add_argument("--zip", action="store_true", help="write a single .zip file")
    p.add_argument("--include-files", action="store_true", help="include the run's final workspace files")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("verify-bundle", help="check an evidence bundle offline")
    p.add_argument("path", type=Path, help="bundle folder or .zip")
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    p.set_defaults(func=cmd_verify_bundle)

    p = sub.add_parser("status", help="list recent runs, or show one run")
    p.add_argument("run", nargs="?", help="run id (or a unique part of it)")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("open", help="watch your tasks and agents in the browser, on this computer only")
    p.add_argument(
        "task",
        type=Path,
        nargs="?",
        help="a task to start at once, or the folder whose tasks the page offers (default: this folder)",
    )
    p.add_argument("--agent", type=Path, help="the task's agent (YAML)")
    p.add_argument(
        "--script", type=Path, help="the task's scripted model, instead of a real one (free, offline)"
    )
    p.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    p.add_argument(
        "--project-root",
        action="append",
        metavar="NAME=FOLDER",
        help="add a project_roots entry to the policy for this command (repeatable)",
    )
    p.add_argument("--port", type=int, default=0, help="a fixed port instead of any free one")
    p.add_argument("--no-browser", action="store_true", help="only print the address")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("trace", help="show what happened during a run")
    p.add_argument("run", help="run id (or a unique part of it)")
    p.add_argument("--json", action="store_true", help="export events as JSON Lines")
    p.add_argument("--verify", action="store_true", help="check the trace's hash chain for tampering")
    p.add_argument("--tree", action="store_true", help="show the run and its child runs: who, why, what used")
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser("agents", help="the agents that planners created, and keeping a good one")
    p.add_argument("--limit", type=_positive, default=20)
    p.set_defaults(func=cmd_agents_list)
    agents = p.add_subparsers(dest="agents_command")
    q = agents.add_parser("keep", help="read a created agent's whole text, and save it as an agent file")
    q.add_argument("run", help="the run that created it (or a unique part of its id)")
    q.add_argument("name", help="its name, with or without 'new:'")
    q.add_argument(
        "--as", dest="as_name", metavar="NAME", help="a new name (default: its own, without 'new:')"
    )
    q.add_argument("--out", type=Path, help="the file to write (default: <name>.yaml in this folder)")
    q.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    q.add_argument("--yes", action="store_true", help="don't ask")
    q.set_defaults(func=cmd_agents_keep)

    p = sub.add_parser("cancel", help="ask a running run to stop")
    p.add_argument("run")
    p.set_defaults(func=cmd_cancel)

    p = sub.add_parser("validate", help="check task, agent, policy and suite files")
    p.add_argument("files", nargs="+", type=Path)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("skill", help="read a skill (SKILL.md) before an agent may use it")
    p.add_argument("folder", type=Path, help="the skill's folder")
    p.add_argument("--sha256", help="check that it is still this text")
    p.set_defaults(func=cmd_skill)

    p = sub.add_parser("schema", help="print the JSON Schema for a file type")
    p.add_argument("kind", choices=["task", "genome", "policy", "suite"])
    p.set_defaults(func=cmd_schema)

    p = sub.add_parser("mcp", help="MCP: inspect the policy's servers, or serve ORBIS itself")
    mcp_sub = p.add_subparsers(dest="mcp_command", required=True)
    q = mcp_sub.add_parser("tools", help="start a server and list its tools, pins and approval state")
    q.add_argument("server", help="server name from the policy's mcp_servers")
    q.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml if present)")
    q.set_defaults(func=cmd_mcp_tools)
    q = mcp_sub.add_parser(
        "serve", help="run ORBIS as an MCP server (stdio) offering one tool, run_task_contract"
    )
    q.add_argument("--policy", type=Path, help="harness policy with an mcp_server section")
    q.add_argument("--script", type=Path, help="use this scripted model for every run (offline, free)")
    q.set_defaults(func=cmd_mcp_serve)

    p = sub.add_parser(
        "memory", help="the memory store: add, get, list, search, copy, forget, verify, stats (owner)"
    )
    p.add_argument(
        "--policy", type=Path, help="harness policy for memory limits (default: <state-dir>/policy.yaml)"
    )
    mem = p.add_subparsers(dest="memory_command", required=True)
    q = mem.add_parser("add", help="store a file (or stdin) as the next version of an item")
    q.add_argument("scope", help="private:<agent> or project:<name>")
    q.add_argument("name", help="item name, e.g. notes/plan.md")
    q.add_argument("file", nargs="?", help="file to store (default, or '-': standard input)")
    q.set_defaults(func=cmd_memory_add)
    q = mem.add_parser("get", help="write an item's exact bytes to stdout or a file")
    q.add_argument("scope")
    q.add_argument("name")
    q.add_argument("--version", type=int, help="a specific version (default: the latest)")
    q.add_argument("-o", "--output", type=Path, help="write to this file instead of stdout")
    q.add_argument("--force", action="store_true", help="overwrite --output if it exists")
    q.set_defaults(func=cmd_memory_get)
    q = mem.add_parser("list", help="list scopes, or the items in one scope")
    q.add_argument("scope", nargs="?")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_memory_list)
    q = mem.add_parser("search", help="keyword search (BM25) in the latest versions of text items")
    q.add_argument("query", help="words to look for")
    q.add_argument("--scope", action="append", required=True, help="a scope to search (repeat for more)")
    q.add_argument("--limit", type=int, default=10, help="how many results (default 10)")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_memory_search)
    q = mem.add_parser("copy", help="copy one version of an item into another scope (records where from)")
    q.add_argument("scope", help="the scope to copy from")
    q.add_argument("name")
    q.add_argument("to_scope", help="the scope to copy into")
    q.add_argument("--as", dest="as_name", help="a new name in the target scope (default: the same name)")
    q.add_argument("--version", type=int, help="a specific version (default: the latest)")
    q.set_defaults(func=cmd_memory_copy)
    q = mem.add_parser("forget", help="delete an item (one version or all) and compact the file")
    q.add_argument("scope")
    q.add_argument("name")
    q.add_argument("--version", type=int, help="only this version (default: every version)")
    q.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    q.set_defaults(func=cmd_memory_forget)
    q = mem.add_parser("verify", help="re-check every piece and item against its SHA-256")
    q.set_defaults(func=cmd_memory_verify)
    q = mem.add_parser("stats", help="sizes and savings per scope, with all overhead counted")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_memory_stats)

    p = sub.add_parser("a2a", help="A2A: let programs on this computer hand ORBIS tasks")
    a2a_sub = p.add_subparsers(dest="a2a_command", required=True)
    q = a2a_sub.add_parser("serve", help="answer the callers listed in the policy, on 127.0.0.1 only")
    q.add_argument("--policy", type=Path, help="harness policy (default: <state-dir>/policy.yaml)")
    q.add_argument("--port", type=int, help="instead of the policy's port (0: any free one)")
    q.add_argument("--script", type=Path, help="scripted model for every run (offline, free)")
    q.set_defaults(func=cmd_a2a_serve)

    p = sub.add_parser("sandbox", help="the closed box in which agents may run Python programs")
    box = p.add_subparsers(dest="sandbox_command", required=True)
    q = box.add_parser("install", help="download the box's Python (6 MB), check it and prepare it")
    q.add_argument("--file", type=Path, help="use this file instead of downloading it")
    q.set_defaults(func=cmd_sandbox_install)
    q = box.add_parser("test", help="run hostile programs in the box, and say whether it holds")
    q.set_defaults(func=cmd_sandbox_test)

    p = sub.add_parser("version", help="print the ORBIS version")
    p.set_defaults(func=cmd_version)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure: Any = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        code: int = args.func(args)
        return code
    except (ContractError, RunNotFound) as exc:
        print(f"error: {_safe(exc)}", file=sys.stderr)
        return 2
    except OrbisError as exc:
        print(f"error: {_safe(exc)}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        # Whoever read the output stopped, as in `orbis status | head`. Python would complain once more
        # when it empties its own buffers at the end, so those go nowhere.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1
    except OSError as exc:
        where = f": {exc.filename}" if exc.filename is not None else ""
        print(f"error: {_safe(exc.strerror or exc)}{_safe(where)}", file=sys.stderr)
        return 1
    except sqlite3.DatabaseError as exc:
        print(f"error: ORBIS's own database can't be used: {_safe(exc)}", file=sys.stderr)
        return 1
    except UnicodeDecodeError:  # also from sqlite3, when a damaged database's own message isn't text
        print(
            "error: a file or ORBIS's own database holds bytes that aren't text; is it damaged?",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
