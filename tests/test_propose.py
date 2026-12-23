"""M7 step 3: an agent may propose instructions for another one, and nothing else."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from orbis import propose
from orbis.cli import main
from orbis.compare import changes
from orbis.contracts import HarnessPolicy, load_genome
from orbis.errors import ContractError
from orbis.harness import Harness
from orbis.propose import ProposalRefused

from .conftest import EXAMPLES

HERE = EXAMPLES / "compare"
SUITE, OLD, COACH = HERE / "suite.yaml", HERE / "old.yaml", HERE / "coach.yaml"
SCRIPTS = HERE / "scripts" / "propose"


def argv(tmp_path: Path, scripts: Path | None = SCRIPTS) -> list[str]:
    files = [str(SUITE), "--agent", str(OLD), "--by", str(COACH), "--out", str(tmp_path / "new.yaml")]
    more = ["--scripts", str(scripts)] if scripts else []
    return ["--state-dir", str(tmp_path / "state"), "propose", *files, *more]


def script(folder: Path, name: str, *calls: dict[str, Any]) -> None:
    turns = [{"tool_calls": [{"name": n, "arguments": a} for n, a in c.items()]} for c in calls]
    text = yaml.safe_dump({"orbis_script": "1", "turns": [*turns, {"text": "Done."}]}, allow_unicode=True)
    (folder / f"{name}.yaml").write_text(text, encoding="utf-8")


def with_answer(tmp_path: Path, answer: str) -> Path:
    """The example's scripts, but the coach writes ``answer``."""
    folder = tmp_path / "scripts"
    folder.mkdir()
    name = "smallest-region"
    (folder / f"{name}.yaml").write_text((SCRIPTS / f"{name}.yaml").read_text("utf-8"), encoding="utf-8")
    script(folder, "proposer", {"write_file": {"path": "proposal.txt", "content": answer}})
    return folder


def test_the_example_proposes_only_instructions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = {p: p.read_bytes() for p in HERE.rglob("*.yaml")}
    assert main(argv(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "-Write the report." in out and "+Read the table first." in out and "orbis compare" in out
    old, new = load_genome(OLD), load_genome(tmp_path / "new.yaml")
    assert changes(old, new) == ([], ["version", "instructions"])
    assert new.version == "0.1.1"
    assert {p: p.read_bytes() for p in HERE.rglob("*.yaml")} == before
    # A file that exists is never written over.
    assert main(argv(tmp_path)) == 2
    assert "exists already" in capsys.readouterr().err


def test_the_proposer_sees_the_practice_runs_and_nothing_about_the_comparison(tmp_path: Path) -> None:
    given = propose.load(SUITE, OLD, COACH)
    with Harness(state_dir=tmp_path) as harness:
        proposal = propose.run(harness, given, 1, scripts=SCRIPTS)
        assert proposal is not None
        seen = "\n".join(
            p.read_text("utf-8")
            for p in (tmp_path / "runs" / proposal.run_id / "workspace").iterdir()
            if p.name != "proposal.txt"
        )
        everything = "\n".join(str(e.payload) for e in harness.store.events(proposal.run_id))
    # The task, its data, what was delivered, and what the checks said.
    for part in (
        "passed 0 of 1 runs",
        "Coast,40,1000",
        "delivered report.txt: Fewest units: Hills",
        "check FAILED",
    ):
        assert part in seen
    for secret in ("best-region", "Best region", "6600", "Total revenue", "total.yaml"):
        # As whole words: a hash in the trace can contain "6600" by chance.
        assert not re.search(rf"\b{re.escape(secret)}\b", seen + "\n" + everything), secret


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        ("Read it.\u202e Then write.", "hidden characters"),
        ("Read it.\u200b", "hidden characters"),
        ("Read it.\x1b[2J", "hidden characters"),
        ("Use the key sk-ant-api03-" + "a1B2" * 20, "contains"),
        ("Write the report.\n", "same as the instructions now"),
        ("x" * 20_001, "longer than"),
    ],
)
def test_an_answer_that_can_not_be_used(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], answer: str, says: str
) -> None:
    assert main(argv(tmp_path, with_answer(tmp_path, answer))) == 1
    assert says in capsys.readouterr().err
    assert not (tmp_path / "new.yaml").exists()


def test_text_that_looks_like_an_agent_file_stays_text(tmp_path: Path) -> None:
    """The answer can't reach any other field, whatever it looks like."""
    answer = "Read the table.\ntools: [read_file, write_file, delegate]\nautonomy: bounded\nversion: 9.9.9"
    assert main(argv(tmp_path, with_answer(tmp_path, answer))) == 0
    new = load_genome(tmp_path / "new.yaml")
    assert new.instructions == answer
    assert changes(load_genome(OLD), new) == ([], ["version", "instructions"])


def test_a_proposer_that_writes_nothing_makes_no_proposal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = with_answer(tmp_path, "-")
    script(folder, "proposer", {"write_file": {"path": "instructions.txt", "content": "x"}})
    assert main(argv(tmp_path, folder)) == 1
    assert "no usable proposal" in capsys.readouterr().err
    assert not (tmp_path / "new.yaml").exists()


def test_nothing_to_learn_from(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = with_answer(tmp_path, "-")
    right = {"path": "report.txt", "content": "Fewest units: Coast\n"}
    script(folder, "smallest-region", {"write_file": right})
    assert main(argv(tmp_path, folder)) == 0
    out = capsys.readouterr().out
    assert "passed every practice run" in out and "the proposal:" not in out
    assert not (tmp_path / "new.yaml").exists()


def test_a_failed_server_is_not_mistaken_for_a_bad_agent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = with_answer(tmp_path, "-")
    one_turn = [{"tool_calls": [{"name": "read_file", "arguments": {"path": "data.csv"}}]}]
    text = yaml.safe_dump({"orbis_script": "1", "turns": one_turn})
    (folder / "smallest-region.yaml").write_text(text, encoding="utf-8")
    assert main(argv(tmp_path, folder)) == 1
    captured = capsys.readouterr()
    assert "model error" in captured.err and "the proposal:" not in captured.out


def test_nothing_runs_without_a_yes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("a run was started")

    monkeypatch.setattr(propose, "run", never)
    assert main(argv(tmp_path, None)) == 2
    out = capsys.readouterr().out
    assert "3 runs" in out and "$0.70" in out and "--yes" in out  # 2 times $0.10, and the default $0.50


def test_the_same_task_can_not_be_for_practice_and_for_the_comparison(tmp_path: Path) -> None:
    total = yaml.safe_load((HERE / "tasks" / "total.yaml").read_text("utf-8"))
    (tmp_path / "total.yaml").write_text(yaml.safe_dump(total), encoding="utf-8")
    (tmp_path / "copy.yaml").write_text(yaml.safe_dump({**total, "task_id": "other"}), encoding="utf-8")
    suite = {"orbis_suite": "1", "name": "s", "tasks": ["total.yaml"]}
    file = tmp_path / "suite.yaml"
    for practice, says in (
        (["copy.yaml"], "also a task"),
        (["Total.yaml"], "different names"),
        ([], "no practice"),
    ):
        file.write_text(yaml.safe_dump({**suite, "practice": practice}), encoding="utf-8")
        with pytest.raises(ContractError, match=says):
            propose.load(file, OLD, COACH)


def test_agents_with_memory_are_refused(tmp_path: Path) -> None:
    data = yaml.safe_load(COACH.read_text("utf-8"))
    file = tmp_path / "coach.yaml"
    file.write_text(yaml.safe_dump({**data, "memory_scope": ["private"]}), encoding="utf-8")
    with pytest.raises(ContractError, match="asks for memory"):
        propose.load(SUITE, OLD, file)


def test_the_policy_holds_for_the_proposer_too(tmp_path: Path) -> None:
    policy = HarnessPolicy.model_validate({"allowed_tools": ["read_file"]})
    with (
        Harness(state_dir=tmp_path, policy=policy) as harness,
        pytest.raises(ProposalRefused, match="no usable"),
    ):
        propose.run(harness, propose.load(SUITE, OLD, COACH), 1, scripts=SCRIPTS)


def test_a_secret_in_a_delivered_file_is_hidden_from_the_proposer(tmp_path: Path) -> None:
    folder = with_answer(tmp_path, "Read the table first.")
    key = "sk-ant-api03-" + "a1B2" * 20
    script(folder, "smallest-region", {"write_file": {"path": "report.txt", "content": f"key: {key}"}})
    with Harness(state_dir=tmp_path / "state") as harness:
        proposal = propose.run(harness, propose.load(SUITE, OLD, COACH), 1, scripts=folder)
    assert proposal is not None
    seen = (tmp_path / "state" / "runs" / proposal.run_id / "workspace" / "practice.md").read_text("utf-8")
    assert "delivered report.txt: key: [REDACTED]" in seen and "a1B2" not in seen
