"""Can a small real model lead a team that it created itself? Every try is recorded, so anyone can replay it.

What is counted, and what was expected, is in README.md.

    python evaluations/tea-shop/run.py <folder for the results> --model ollama/<name>
"""

from __future__ import annotations

import argparse
import json
import shutil
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from orbis import Harness
from orbis.contracts import AgentGenome, HarnessPolicy, TaskContract, load_genome, load_policy, load_task
from orbis.harness import RunResult
from orbis.models import ModelAdapter

HERE = Path(__file__).resolve().parent
TRIES = 5


def load(model: str, max_tokens: int = 3000) -> tuple[TaskContract, AgentGenome, HarnessPolicy]:
    provider, _, name = model.partition("/")
    if provider != "ollama" or not name:
        raise SystemExit("--model needs a local model, for example ollama/qwen3.5:4b")
    spec = {"provider": provider, "model": name, "max_output_tokens": max_tokens}
    genome = load_genome(HERE / "planner.yaml").model_dump(mode="json", exclude_unset=True)
    policy = load_policy(HERE / "policy.yaml").model_dump(mode="json", exclude_unset=True)
    policy["genesis"]["template"]["model"] = spec
    return (
        load_task(HERE / "task.yaml"),
        AgentGenome.model_validate({**genome, "model": spec}),
        HarnessPolicy.model_validate(policy),
    )


def describe(harness: Harness, result: RunResult, seconds: float) -> dict[str, Any]:
    own = result.events()
    made = [str(e.payload["agent"]) for e in own if e.type == "agent.created"]
    pieces = [e.payload for e in own if e.type == "delegation.finished"]
    everyone = [own, *(harness.store.events(str(p["child_run"])) for p in pieces)]
    refused = [e.payload for events in everyone for e in events if e.type in ("tool.denied", "tool.failed")]
    return {
        "status": result.status,
        "reason": result.reason[:500],
        "note": result.note,
        "agents_created": made,
        "pieces": [{"piece": p.get("piece"), "status": p.get("status")} for p in pieces],
        "checks": [{"check": c.check, "passed": c.passed, "detail": c.detail} for c in result.checks],
        "refused": [
            {"tool": p.get("name"), "why": str(p.get("reason") or p.get("error"))[:500]} for p in refused
        ],
        "turns": result.steps,
        "tokens": result.total_tokens,
        "seconds": round(seconds, 1),
    }


def good(found: dict[str, Any]) -> bool:
    """The rule: the checks passed, and a team that the model created did the work."""
    return found["status"] == "succeeded" and len(found["agents_created"]) >= 2


def test(
    folder: Path,
    model: str,
    *,
    tries: int = TRIES,
    adapter: Callable[[int], ModelAdapter | None] = lambda _: None,
    say: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    task, genome, policy = load(model)
    folder.mkdir(parents=True, exist_ok=True)
    listing = folder / "results.json"
    found: list[dict[str, Any]] = json.loads(listing.read_text("utf-8")) if listing.exists() else []
    for n in range(len(found) + 1, tries + 1):
        with Harness(state_dir=folder / "state" / f"try-{n}", policy=policy) as harness:
            start = time.perf_counter()
            result = harness.run(task, genome, adapter=adapter(n), record=True)
            entry = {"try": n, "model": model, **describe(harness, result, time.perf_counter() - start)}
            if result.recording is not None:
                shutil.copyfile(result.recording, folder / f"try-{n}.jsonl")
            texts = folder / f"try-{n}"
            texts.mkdir(exist_ok=True)
            for name in task.deliverables:
                if (result.workspace / name).is_file():
                    shutil.copyfile(result.workspace / name, texts / name)
        found.append(entry)
        listing.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        team = ", ".join(entry["agents_created"]) or "nobody"
        say(f"try {n}: {entry['status']}, created {team}, {entry['seconds']:.0f} s. {entry['reason'][:150]}")
    say(f"{sum(map(good, found))} of {len(found)} tries: a team that the model created did the work")
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--model", required=True, help="ollama/<name>")
    parser.add_argument("--tries", type=int, default=TRIES)
    args = parser.parse_args(argv)
    test(args.folder, args.model, tries=args.tries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
