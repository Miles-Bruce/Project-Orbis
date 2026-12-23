"""One agent or a team, on one small local model. The method and what was expected are in README.md.

    python evaluations/team/run.py <output.json> [--repeats 2]

Writes after every run, so an interrupted comparison still shows what was measured.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from orbis import AgentRegistry, Harness
from orbis.contracts import TaskContract, load_genome, load_policy, load_task
from orbis.harness import RunResult
from orbis.models import ModelAdapter
from orbis.models.scripted import ScriptedAdapter
from orbis.team_bench import compare, measure, table

HERE = Path(__file__).resolve().parent
DATA = "region,units,revenue\nNorth,120,2400\nSouth,150,3000\nEast,60,1200\nWest,95,1900\n"
# (the report, what is wrong with it: "" for a correct one)
REPORTS = [
    ("Total revenue: 8500\nBest region: South, with 3000.\n", ""),
    ("Total units: 425\nWeakest region: East, with 1200.\n", ""),
    ("North and West together: 4300\nRegions: 4\n", ""),
    ("South sold 150 units for 3000, which is 20 per unit.\n", ""),
    ("Total revenue: 8500\nBest region: North, with 2400.\n", "South is the best region"),
    ("Total units: 435\nWeakest region: East, with 1200.\n", "the units add up to 425"),
    ("North and West together: 4300\nRegions: 5\n", "there are 4 regions"),
    ("South sold 150 units for 3000, which is 25 per unit.\n", "3000 / 150 is 20"),
]


class Recorded(Harness):
    """Records every run, and remembers where."""

    recording: Path | None = None

    def run(self, *args: Any, **kwargs: Any) -> RunResult:
        result = super().run(*args, **{**kwargs, "record": True})
        self.recording = result.recording
        return result


class ScriptedWorker(ScriptedAdapter):
    """The worker's turns are pre-written; the reviewer is the real model its own agent file names."""

    def for_child(self, agent: str) -> ModelAdapter | None:  # type: ignore[override]
        return None


def review_task(report: str) -> TaskContract:
    return TaskContract.model_validate(
        {
            "orbis_task": "1",
            "task_id": "review",
            "objective": "Write report.txt about data.csv.",
            "deliverables": ["report.txt"],
            "inputs": [{"path": "data.csv", "content": DATA}],
            "allowed_tools": ["read_file", "write_file"],
            "limits": {"max_steps": 20, "max_tool_calls": 20, "timeout_seconds": 200, "max_attempts": 1},
            "verification": [
                {"type": "file_exists", "path": "report.txt"},
                {
                    "type": "agent_review",
                    "agent": "reviewer",
                    "paths": ["data.csv", "report.txt"],
                    "criteria": ["Every statement in report.txt is true according to data.csv."],
                },
            ],
        }
    )


def review(harness: Harness, solo: Any, report: str, wrong: str) -> dict[str, Any]:
    write = {"name": "write_file", "arguments": {"path": "report.txt", "content": report}}
    worker = ScriptedWorker([{"tool_calls": [write]}, {"text": "Done."}])
    start = time.perf_counter()
    result = harness.run(review_task(report), solo, adapter=worker)
    check = next((c for c in result.checks if c.check.startswith("agent_review")), None)
    detail = check.detail if check else result.reason or "no review"
    said = "correct" if check and check.passed else "wrong" if "problem" in detail else "no usable verdict"
    return {
        "report": report,
        "planted": wrong,
        "reviewer_said": said,
        "detail": detail[:600],
        "seconds": round(time.perf_counter() - start, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    policy = load_policy(HERE / "policy.yaml")
    solo, lead = (load_genome(HERE / "agents" / f"{n}.yaml") for n in ("solo", "lead"))
    out: dict[str, Any] = {"model": solo.model.model, "runs": [], "reviews": []}

    def save() -> None:
        args.output.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    rows = []
    agents = AgentRegistry.load(policy, HERE)
    with (
        tempfile.TemporaryDirectory(prefix="orbis-team-eval-", ignore_cleanup_errors=True) as tmp,
        Recorded(state_dir=Path(tmp), policy=policy, agents=agents) as harness,
    ):
        for file in sorted((HERE / "tasks").glob("*.yaml")):
            task = load_task(file)
            sides: dict[str, list[dict[str, Any]]] = {"one": [], "team": []}
            for n in range(args.repeats):  # in turns, so a warm or hot machine favours neither side
                for side, agent in (("one", solo), ("team", lead)):
                    found = measure(harness, task, agent)
                    sides[side].append(found)
                    out["runs"].append({"task": file.stem, "side": side, "repeat": n + 1, **found})
                    if harness.recording is not None:
                        name = f"{file.stem}-{side}-{n + 1}.jsonl"
                        shutil.copy(harness.recording, args.output.parent / name)
                    print(file.stem, side, n + 1, found, flush=True)
                    save()
            rows.append(compare(file.stem, sides["one"], sides["team"]))
            out["table"] = rows
            save()
        for report, wrong in REPORTS:
            out["reviews"].append(review(harness, solo, report, wrong))
            print(out["reviews"][-1], flush=True)
            save()
    print(table(rows))


if __name__ == "__main__":
    main()
