"""Why does ORBIS refuse the teams a model plans? It shows every plan of a few practice runs, and the answer.

    python evaluations/genesis/plans.py <folder> --model ollama/<name>        # only shows the plan
    python evaluations/genesis/plans.py <folder> --model ollama/<name> --yes  # does it

This is a look at the cause, not part of the test: other diaries, nothing is counted, and the results of the
test stay as they are. It writes ``plans.md`` into the folder after every run and keeps all records there.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import load, state_folder
from tasks import make

from orbis import Harness, RunResult
from orbis.models import ModelAdapter

ENTRIES = 60  # as in the test
MAX_TOKENS = 4000


def turns(recording: Path) -> Iterator[dict[str, Any]]:
    """The planner's own model calls, in order."""
    for line in recording.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if "turn" in entry:
            yield entry


def report(title: str, result: RunResult) -> str:
    """One run: every turn with its size, and every plan in full with what became of it."""
    outcome: dict[str, str] = {}
    for e in result.events():
        call = str(e.payload.get("call_id"))
        if e.type in ("tool.denied", "tool.failed"):
            word = "Refused" if e.type == "tool.denied" else "Failed"
            outcome[call] = f"{word}: {e.payload.get('reason') or e.payload.get('error')}"
        elif e.type == "team.planned":
            outcome[call] = "Accepted."
    lines = [f"## {title}: {result.status}", ""]
    assert result.recording is not None
    for entry in turns(result.recording):
        if (response := entry.get("response")) is None:
            lines.append(f"- Turn {entry['turn']}: no answer; {entry['error']['message']}")
            continue
        used = sum(u["output_tokens"] for u in response["usage"])
        names = ", ".join(c["name"] for c in response["tool_calls"]) or "no tool"
        lines.append(f"- Turn {entry['turn']}: {names}; {used} tokens written; {response['stop_reason']}")
        for call in response["tool_calls"]:
            if call["name"] != "create_team":
                continue
            plan = json.dumps(call["arguments"], indent=1, ensure_ascii=False)
            answer = outcome.get(call["id"], "No answer: the run ended.")
            lines += [
                "",
                f"  **{answer}**",
                "",
                "  ```json",
                *(f"  {x}" for x in plan.splitlines()),
                "  ```",
                "",
            ]
    return "\n".join(lines) + "\n"


def look(
    folder: Path,
    model: str,
    *,
    runs: int,
    minutes: float,
    adapter: Callable[[int], ModelAdapter | None] = lambda _n: None,
    say: Callable[[str], None] = print,
) -> Path:
    policy, agents, registry = load(model, MAX_TOKENS)
    limits = {"max_tokens": 400_000, "max_cost_usd": 0.30, "timeout_seconds": minutes * 60}
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "plans.md"
    text = f"# Plans of {model}\n\n"
    for n in range(1, runs + 1):
        task, _ = make("many", ENTRIES, f"plans-{n}", limits)
        with (
            state_folder(folder / "records") as state,
            Harness(state_dir=state, policy=policy, agents=registry) as harness,
        ):
            result = harness.run(task, agents["created team"], adapter=adapter(n), record=True)
            text += report(f"Run {n}", result) + "\n"
        file.write_text(text, encoding="utf-8")
        say(f"run {n}: {result.status}")
    return file


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--model", required=True, help="<provider>/<name>, the same for every agent")
    parser.add_argument("--runs", type=int, default=4)
    parser.add_argument("--minutes", type=float, default=10, help="most one run may take")
    parser.add_argument("--yes", action="store_true", help="really start the runs, which can cost money")
    args = parser.parse_args(argv)
    load(args.model, MAX_TOKENS)  # finds a wrong name before anything starts
    print(
        f"{args.runs} runs with {args.model}: at most {args.runs * args.minutes:g} minutes and "
        f"${args.runs * 0.30:.2f} (estimated from the price table) together."
    )
    if not args.yes:
        print("Nothing was run. Add --yes to do it.")
        return 2
    print(look(args.folder, args.model, runs=args.runs, minutes=args.minutes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
