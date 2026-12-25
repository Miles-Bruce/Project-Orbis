"""One agent, a fixed team, or a team the planner creates? With a real model.

The method, and what was expected, are in README.md.

    python evaluations/genesis/run.py <results.json> --model ollama/<name>        # only shows the plan
    python evaluations/genesis/run.py <results.json> --model ollama/<name> --yes  # does it

Writes after every run. Start it again with the same command after an interruption: finished runs are kept.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from statistics import median
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tasks import KINDS, make

from orbis import AgentRegistry, Harness
from orbis.contracts import AgentGenome, HarnessPolicy, load_genome, load_policy
from orbis.models import ModelAdapter

HERE = Path(__file__).resolve().parent
SIDES = {"one agent": "solo", "fixed team": "lead", "created team": "planner"}
SIZES = (15, 30, 60)  # entries of a diary
PILOT_RUNS = 3
Adapters = Callable[[str, str, int], ModelAdapter | None]


def load(model: str, max_tokens: int) -> tuple[HarnessPolicy, dict[str, AgentGenome], AgentRegistry]:
    """The policy and the agents, every one of them with the chosen model."""
    provider, _, name = model.partition("/")
    if not name:
        raise SystemExit("--model needs a provider and a name, for example ollama/qwen3.5:4b")
    spec = {"provider": provider, "model": name, "max_output_tokens": max_tokens}
    data = load_policy(HERE / "policy.yaml").model_dump(mode="json", exclude_unset=True)
    data["genesis"]["template"]["model"] = spec
    policy = HarnessPolicy.model_validate(data)

    def with_model(agent: str) -> AgentGenome:
        genome = load_genome(HERE / "agents" / f"{agent}.yaml")
        return AgentGenome.model_validate({**genome.model_dump(mode="json"), "model": spec})

    agents = {side: with_model(agent) for side, agent in SIDES.items()}
    return policy, agents, AgentRegistry({"helper": with_model("helper")})


@contextlib.contextmanager
def state_folder(keep: Path | None) -> Iterator[Path]:
    """A run's own state folder, so that no run can be affected by another. Deleted afterwards, unless there
    is a folder to keep it in."""
    if keep is None:
        with tempfile.TemporaryDirectory(prefix="orbis-genesis-eval-", ignore_cleanup_errors=True) as tmp:
            yield Path(tmp)
    else:
        keep.mkdir(parents=True, exist_ok=True)
        yield Path(tempfile.mkdtemp(prefix="run-", dir=keep))


def refusals(events: list[Any]) -> list[dict[str, str]]:
    """Every tool call that ORBIS refused or that failed, with the reason the model was told."""
    return [
        {
            "tool": str(e.payload.get("name")),
            "how": "refused" if e.type == "tool.denied" else "failed",
            "why": str(e.payload.get("reason") or e.payload.get("error"))[:1000],
        }
        for e in events
        if e.type in ("tool.denied", "tool.failed")
    ]


def one_run(
    harness: Harness,
    agent: AgentGenome,
    kind: str,
    entries: int,
    seed: str,
    limits: dict[str, Any],
    adapter: ModelAdapter | None,
) -> dict[str, Any]:
    task, right = make(kind, entries, seed, limits)
    start = time.perf_counter()
    result = harness.run(task, agent, adapter=adapter, record=True)
    seconds = time.perf_counter() - start
    found = 0
    for path, lines in right.items():
        file = result.workspace / path
        text = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
        found += sum(line in text for line in lines)
    events = result.events()
    problems = refusals(events)
    return {
        "status": result.status,
        "reason": result.reason[:300],
        "right": found,
        "of": sum(len(lines) for lines in right.values()),
        "turns": result.steps,
        "tokens": result.total_tokens,
        "cost_usd": round(result.cost_usd, 6),
        "seconds": round(seconds, 1),
        "agents_created": sum(e.type == "agent.created" for e in events),
        "helpers_used": len(result.children),
        "rounds": sum(e.type == "team.planned" for e in events),
        "plans_refused": sum(p["tool"] in ("create_team", "delegate") for p in problems),
        "problems": problems,
        "run": result.run_id,
    }


def closest_to_half(pilot: list[dict[str, Any]]) -> int:
    """The size at which one agent passes closest to half of its practice runs; the larger one if equal."""

    def distance(size: int) -> float:
        runs = [r for r in pilot if r["entries"] == size]
        return abs(sum(r["status"] == "succeeded" for r in runs) / len(runs) - 0.5)

    return min(sorted({r["entries"] for r in pilot}, reverse=True), key=distance)


def table(runs: list[dict[str, Any]]) -> str:
    lines = [
        "| Task | Who | Passed | Right lines | Turns | Tokens | Est. cost | Seconds | Agents created |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for kind in KINDS:
        for side in SIDES:
            if not (mine := [r for r in runs if (r["task"], r["side"]) == (kind, side)]):
                continue

            def mid(key: str, mine: list[dict[str, Any]] = mine) -> float:
                return float(median(r[key] for r in mine))

            passed = sum(r["status"] == "succeeded" for r in mine)
            right, of = sum(r["right"] for r in mine), sum(r["of"] for r in mine)
            lines.append(
                f"| {kind} | {side} | {passed} of {len(mine)} | {right} of {of} | {mid('turns'):g} | "
                f"{mid('tokens'):,.0f} | ${mid('cost_usd'):.4f} | {mid('seconds'):.0f} | "
                f"{mid('agents_created'):g} |"
            )
    return "\n".join(lines)


def test(
    output: Path,
    model: str,
    *,
    repeats: int,
    limits: dict[str, Any],
    budget: float,
    max_tokens: int = 4000,
    adapters: Adapters = lambda _agent, _kind, _entries: None,
    say: Callable[[str], None] = print,
    keep: Path | None = None,
) -> dict[str, Any]:
    policy, agents, registry = load(model, max_tokens)
    setup = {
        "model": model,
        "repeats": repeats,
        "limits": limits,
        "budget_usd": budget,
        "max_output": max_tokens,
    }
    out: dict[str, Any] = {"setup": setup, "pilot": [], "runs": []}
    if output.exists():
        out = json.loads(output.read_text(encoding="utf-8"))
        if out["setup"] != setup:
            raise SystemExit(f"{output} is from a test with other settings; choose a new file")

    def go(where: str, side: str, kind: str, entries: int, repeat: int) -> bool:
        """One run, unless it is there already. False: there is not enough budget for it."""
        key = {"task": kind, "side": side, "entries": entries, "repeat": repeat}
        if any(all(r[k] == v for k, v in key.items()) for r in out[where]):
            return True
        spent = sum(r["cost_usd"] for part in ("pilot", "runs") for r in out[part])
        if spent + limits["max_cost_usd"] > budget:
            say(f"stopped: ${spent:.2f} is spent, and another run could go over the budget of ${budget:.2f}")
            return False
        seed = "practice" if where == "pilot" else f"test-{repeat}"
        with (
            state_folder(keep) as folder,
            Harness(state_dir=folder, policy=policy, agents=registry) as harness,
        ):
            adapter = adapters(SIDES[side], kind, entries)
            found = one_run(harness, agents[side], kind, entries, seed, limits, adapter)
        out[where].append({**key, **found})
        output.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        say(f"{where} {kind} {side} {repeat}: {found['status']}, {found['right']} of {found['of']} right")
        return True

    for size in SIZES:
        for n in range(1, PILOT_RUNS + 1):
            if not go("pilot", "one agent", "many", size, n):
                return out
    if not any(r["status"] == "succeeded" for r in out["pilot"]):
        say("stopped: one agent passed no practice run, so the test would be too hard to show a difference")
        return out
    size = closest_to_half(out["pilot"])
    say(f"size for the test: {size} entries")
    names = list(SIDES)
    for n in range(1, repeats + 1):
        for kind in KINDS:
            for k in range(len(names)):  # another one goes first each time, so a warm machine favours nobody
                if not go("runs", names[(k + n) % len(names)], kind, size, n):
                    return out
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", required=True, help="<provider>/<name>, the same for every agent")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--budget", type=float, default=5.0, help="most the whole test may cost, in USD")
    parser.add_argument("--max-cost", type=float, default=0.30, help="most one run may cost, in USD")
    parser.add_argument("--minutes", type=float, default=15, help="most one run may take")
    parser.add_argument("--yes", action="store_true", help="really start the runs, which can cost money")
    parser.add_argument("--keep", type=Path, help="keep every run's full record in this folder")
    args = parser.parse_args(argv)
    limits = {
        "max_tokens": 400_000,
        "max_cost_usd": args.max_cost,
        "timeout_seconds": args.minutes * 60,
    }
    load(args.model, 4000)  # finds a wrong name before anything starts
    runs = len(SIZES) * PILOT_RUNS + args.repeats * len(KINDS) * len(SIDES)
    print(f"{runs} runs with {args.model}, each at most {args.minutes:g} minutes and ${args.max_cost:.2f}.")
    print(
        f"All together at most ${args.budget:.2f} (estimated from the price table) and "
        f"{runs * args.minutes / 60:.0f} hours."
    )
    if not args.yes:
        print("Nothing was run. Add --yes to do it.")
        return 2
    out = test(
        args.output, args.model, repeats=args.repeats, limits=limits, budget=args.budget, keep=args.keep
    )
    print(table(out["runs"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
