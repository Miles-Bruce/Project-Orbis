"""Does a team do better if its agents may ask each other? With a real model.

The method, and what was expected, are in README.md.

    python evaluations/questions/run.py <results.json> --model ollama/<name>        # only shows the plan
    python evaluations/questions/run.py <results.json> --model ollama/<name> --yes  # does it

Writes after every run. Start it again with the same command after an interruption: finished runs are kept.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from statistics import median
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tasks import KINDS, TOOLS, make

from orbis import Harness
from orbis.contracts import AgentGenome, HarnessPolicy, load_policy
from orbis.models import ModelAdapter, ScriptedAdapter

HERE = Path(__file__).resolve().parent
SIDES = {"may ask": 2, "may not ask": 0}  # genesis.max_questions
PRACTICE = ("complete", "may not ask")
PRACTICE_RUNS = 3
PLANNER = AgentGenome.model_validate(
    {
        "orbis_genome": "1",
        "name": "planner",
        "version": "1.0.0",
        "purpose": "Starts the same team every time.",
        "model": {"provider": "scripted", "model": "scripted"},
        "tools": TOOLS,
    }
)
Children = Callable[[str, str], list[dict[str, Any]] | None]


class Planner(ScriptedAdapter):
    """The planner's two turns are written in advance, so that every run has the same team. Its agents are
    real, unless a test gives their turns too."""

    def __init__(self, team: dict[str, Any], children: list[dict[str, Any]] | None) -> None:
        call = {"name": "create_team", "arguments": team}
        super().__init__([{"tool_calls": [call]}, {"text": "Done."}], children=children or [])
        self.real = children is None

    def for_child(self, agent: str, piece: str | None = None) -> ScriptedAdapter | None:  # type: ignore[override]
        return None if self.real else super().for_child(agent, piece)


@contextlib.contextmanager
def state_folder(keep: Path | None) -> Iterator[Path]:
    """A run's own state folder, so that no run can be affected by another. Deleted afterwards, unless there
    is a folder to keep it in."""
    if keep is None:
        with tempfile.TemporaryDirectory(prefix="orbis-questions-eval-", ignore_cleanup_errors=True) as tmp:
            yield Path(tmp)
    else:
        keep.mkdir(parents=True, exist_ok=True)
        yield Path(tempfile.mkdtemp(prefix="run-", dir=keep))


def load(model: str, max_tokens: int, questions: int) -> HarnessPolicy:
    provider, _, name = model.partition("/")
    if not name:
        raise SystemExit("--model needs a provider and a name, for example ollama/qwen3.5:4b")
    data = load_policy(HERE / "policy.yaml").model_dump(mode="json", exclude_unset=True)
    data["genesis"]["template"]["model"] = {
        "provider": provider,
        "model": name,
        "max_output_tokens": max_tokens,
    }
    data["genesis"]["max_questions"] = questions
    return HarnessPolicy.model_validate(data)


def years_in(text: str, name: str) -> str:
    """What the list says about a supplier's warranty: a number, "unknown", or "nothing"."""
    line = next((ln for ln in text.splitlines() if ln.strip().startswith(f"{name}:")), "")
    if (found := re.search(r"(\d+) years?\b", line)) is not None:
        return found[1]
    return "unknown" if "unknown" in line.lower() else "nothing"


def one_run(harness: Harness, kind: str, seed: str, limits: dict[str, Any], children: Any) -> dict[str, Any]:
    task, team, right = make(kind, seed, limits)
    adapter: ModelAdapter = Planner(team, children)
    start = time.perf_counter()
    result = harness.run(task, PLANNER, adapter=adapter, record=True)
    seconds = time.perf_counter() - start
    file = result.workspace / "list.txt"
    text = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
    said = {name: years_in(text, name) for name in right}
    started = [e.payload for e in result.events() if e.type == "delegation.started"]
    runs = [(e["child_run"], str(e["piece"])) for e in started]
    talk = [e for run, _ in runs for e in harness.store.events(run) if e.type.startswith("question.")]
    asked = [e.payload["question"] for e in talk if e.type == "question.asked"]
    answers = [e.payload["text"] for e in talk if e.type == "question.answered"]
    events = [(role, e) for run, role in runs for e in harness.store.events(run)]
    return {
        "status": result.status,
        "reason": result.reason[:300],
        "right": sum(said[n] == str(y) for n, y in right.items()),
        "open": sum(s in ("unknown", "nothing") for s in said.values()),
        "wrong": sum(s not in ("unknown", "nothing", str(right[n])) for n, s in said.items()),
        "asked": len(asked),
        "talk": [[q[:500], a[:500]] for q, a in zip(asked, answers, strict=False)],
        "problems": [
            {
                "agent": role,
                "tool": str(e.payload.get("name")),
                "why": str(e.payload.get("reason") or e.payload.get("error"))[:500],
            }
            for role, e in events
            if e.type in ("tool.denied", "tool.failed")
        ],
        "run": result.run_id,
        "tokens": result.total_tokens,
        "cost_usd": round(result.cost_usd, 6),
        "seconds": round(seconds, 1),
    }


def table(runs: list[dict[str, Any]]) -> str:
    lines = [
        "| Task | Agents | Passed | Years right | left open | wrong | Runs that asked | Tokens | Seconds |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for kind in KINDS:
        for side in SIDES:
            mine = [r for r in runs if (r["task"], r["side"]) == (kind, side)]
            if not mine:
                continue
            passed = sum(r["status"] == "succeeded" for r in mine)
            right, left, wrong = (sum(r[k] for r in mine) for k in ("right", "open", "wrong"))
            asked = sum(r["asked"] > 0 for r in mine)
            tokens, seconds = median(r["tokens"] for r in mine), median(r["seconds"] for r in mine)
            lines.append(
                f"| {kind} | {side} | {passed} of {len(mine)} | {right} | {left} | {wrong} | {asked} | "
                f"{tokens:,.0f} | {seconds:.0f} |"
            )
    return "\n".join(lines)


def test(
    output: Path,
    model: str,
    *,
    repeats: int,
    limits: dict[str, Any],
    budget: float,
    max_tokens: int = 2000,
    children: Children = lambda _kind, _side: None,
    say: Callable[[str], None] = print,
    keep: Path | None = None,
) -> dict[str, Any]:
    setup = {
        "model": model,
        "repeats": repeats,
        "limits": limits,
        "budget_usd": budget,
        "max_output": max_tokens,
    }
    out: dict[str, Any] = {"setup": setup, "practice": [], "runs": []}
    if output.exists():
        out = json.loads(output.read_text(encoding="utf-8"))
        if out["setup"] != setup:
            raise SystemExit(f"{output} is from a test with other settings; choose a new file")

    def go(where: str, kind: str, side: str, n: int) -> bool:
        """One run, unless it is there already. False: there is not enough budget for it."""
        key = {"task": kind, "side": side, "repeat": n}
        if any(all(r[name] == v for name, v in key.items()) for r in out[where]):
            return True
        spent = sum(r["cost_usd"] for part in ("practice", "runs") for r in out[part])
        if spent + limits["max_cost_usd"] > budget:
            say(f"stopped: ${spent:.2f} is spent, and another run could go over ${budget:.2f}")
            return False
        seed = f"practice-{n}" if where == "practice" else f"test-{n}"
        with (
            state_folder(keep) as folder,
            Harness(state_dir=folder, policy=load(model, max_tokens, SIDES[side])) as harness,
        ):
            found = one_run(harness, kind, seed, limits, children(kind, side))
        out[where].append({**key, **found})
        output.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        say(f"{where} {n} {kind}, {side}: {found['status']}, {found['right']} right, {found['asked']} asked")
        return True

    for n in range(1, PRACTICE_RUNS + 1):
        if not go("practice", *PRACTICE, n):
            return out
    if not any(r["status"] == "succeeded" for r in out["practice"]):
        say("stopped: no practice run passed, so the test would only show that this model can't do the task")
        return out
    names = list(SIDES)
    for n in range(1, repeats + 1):
        for kind in KINDS:
            for k in range(len(names)):  # the other side goes first each time
                if not go("runs", kind, names[(k + n) % len(names)], n):
                    return out
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", required=True, help="<provider>/<name>, for the reader and the writer")
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--budget", type=float, default=5.0, help="most the whole test may cost, in USD")
    parser.add_argument("--max-cost", type=float, default=0.10, help="most one run may cost, in USD")
    parser.add_argument("--minutes", type=float, default=10, help="most one run may take")
    parser.add_argument("--yes", action="store_true", help="really start the runs, which can cost money")
    parser.add_argument("--keep", type=Path, help="keep every run's full record in this folder")
    args = parser.parse_args(argv)
    limits = {"max_tokens": 200_000, "max_cost_usd": args.max_cost, "timeout_seconds": args.minutes * 60}
    load(args.model, 2000, 0)  # finds a wrong name before anything starts
    runs = PRACTICE_RUNS + args.repeats * len(KINDS) * len(SIDES)
    print(f"{runs} runs with {args.model}, each at most {args.minutes:g} minutes and ${args.max_cost:.2f}.")
    print(f"All together at most ${args.budget:.2f} and {runs * args.minutes / 60:.1f} hours.")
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
