"""``orbis demo`` (M5): a small team does a job in front of you. Offline, free, no API key.

The agents' words are written in advance (``demo_files/script.yaml``), and the demo says so: before, during
and after (T50). Everything else is a normal run: permission checks, budget, files, checks and traces. It uses
only the files inside this package, the same ones as ``examples/team/``, and never the user's own policy.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from importlib.resources import as_file, files
from pathlib import Path

from .contracts import load_genome, load_policy, load_task
from .harness import Harness, RunResult
from .live import LiveDisplay, LiveView, Screen, clean
from .models import ScriptedAdapter
from .store import Event
from .team import AgentRegistry

TITLE = "ORBIS demo (the agents' words are pre-written)"
INTRO = """\
ORBIS demo: three agents make a short sales report. Offline and free.
The agents' words were written in advance; no AI model is used. Everything else is real:
the permission checks, the shared budget, the files, the checks and the record of it all.
"""
# Seconds to wait after an event, so that a person can follow.
PAUSES = {"model.request": 0.5, "tool.completed": 0.4, "delegation.finished": 0.8, "verification.result": 0.6}


def run_demo(state_dir: Path, on_event: Callable[[Event], None] | None) -> tuple[RunResult, list[Event]]:
    """The run, and the coordinator's events as they were stored."""
    with as_file(files("orbis") / "demo_files") as folder:
        policy = load_policy(folder / "policy.yaml")
        with Harness(
            state_dir=state_dir, policy=policy, agents=AgentRegistry.load(policy, folder)
        ) as harness:
            result = harness.run(
                load_task(folder / "task.yaml"),
                load_genome(folder / "agents" / "coordinator.yaml"),
                adapter=ScriptedAdapter.from_file(folder / "script.yaml"),
                on_event=on_event,
            )
            return result, result.events()


def paced(show: Callable[[Event], None]) -> Callable[[Event], None]:
    def slowly(event: Event) -> None:
        show(event)
        time.sleep(PAUSES.get(event.type, 0))

    return slowly


def play(
    state_dir: Path, plain: Callable[[Event], None], *, live: bool, fast: bool
) -> tuple[RunResult, list[Event]]:
    """Run it with the live view, or with ``plain`` for every event."""
    if not live:
        return run_demo(state_dir, plain)
    with LiveDisplay(LiveView(TITLE), Screen(sys.stdout)) as display:
        return run_demo(state_dir, display if fast else paced(display))


def story(result: RunResult, events: list[Event]) -> list[str]:
    """What happened, in plain words, told from the trace."""
    out: list[str] = []
    helped: set[str] = set()
    for event in events:
        p = event.payload
        if event.type == "verification.result":
            for check in p.get("checks") or []:
                out += [f"Its reason: {clean(f, 300)}" for f in check.get("findings") or []]
        if event.type != "delegation.finished":
            continue
        agent, given = clean(p.get("agent"), 24), p.get("result")
        answer = given if isinstance(given, dict) else {}
        if p.get("kind") != "review":
            ended = clean(answer.get("status", "unknown"), 24)
            again = " again" if agent in helped else ""
            helped.add(agent)
            out.append(f"The coordinator gave the {agent} a piece of the work{again}. It ended: {ended}.")
        elif answer.get("passed") is True:
            out.append(f"The {agent}, who had not worked on it, checked the report and passed it.")
        else:
            out.append(f"The {agent} did not pass the report: {clean(answer.get('detail'), 200)}")
    passed = sum(1 for c in result.checks if c.passed)
    out.append(f"ORBIS's own final check: {passed} of {len(result.checks)} passed. The run {result.status}.")
    out.append(
        f"All {len(result.children) + 1} runs together used {result.steps} turns and {result.total_tokens:,} "
        f"tokens (counted as a real model would), within the one budget of the task."
    )
    return [f"{n}. {line}" for n, line in enumerate(out, 1)]
