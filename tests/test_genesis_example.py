"""M8's first exit test: examples/genesis runs offline. A planner creates five specialists, some work side by
side, a second round adds what the first one lacked, the task's checks pass, and the recording replays."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from orbis.approvals import ApprovalRequest
from orbis.cli import main
from orbis.contracts import load_genome, load_policy, load_task
from orbis.errors import ContractError
from orbis.harness import Harness, RunResult
from orbis.live import LiveView
from orbis.models import ModelAdapter, ReplayAdapter, ScriptedAdapter
from orbis.models.scripted import Script
from orbis.store import Event, Store
from orbis.team_view import load_tree, render_tree, tree_problems

from .conftest import EXAMPLES
from .test_genesis_replay_resume import unordered
from .test_team_replay_resume import _below as everything

GENESIS = EXAMPLES / "genesis"
SPECIALISTS = ["offer-reader", "cost-calculator", "rules-checker", "report-writer", "currency-converter"]


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def run(state: Path, adapter: ModelAdapter | None = None, **options: Any) -> RunResult:
    with Harness(state_dir=state, policy=load_policy(GENESIS / "policy.yaml")) as harness:
        result = harness.run(
            load_task(GENESIS / "task.yaml"),
            load_genome(GENESIS / "agents" / "planner.yaml"),
            adapter=adapter or ScriptedAdapter.from_file(GENESIS / "script.yaml"),
            approver=options.pop("approver", lambda _request: True),
            **options,
        )
        return result


def trace(state: Path, run_id: str) -> list[Event]:
    with Store(state) as store:
        return store.events(run_id)


@pytest.fixture
def done(tmp_path: Path) -> tuple[Path, str]:
    result = run(tmp_path)
    assert result.succeeded, result.reason
    return tmp_path, result.run_id


def test_five_specialists_two_rounds_and_the_same_again_from_the_recording(tmp_path: Path) -> None:
    asked: list[ApprovalRequest] = []

    def yes(request: ApprovalRequest) -> bool:
        asked.append(request)
        return True

    first = run(tmp_path / "live", approver=yes, record=True)
    assert first.succeeded and len(asked) == 2  # a person's yes for each round
    events = trace(tmp_path / "live", first.run_id)
    made = [e.payload["agent"] for e in events if e.type == "agent.created"]
    assert made == [f"new:{name}" for name in SPECIALISTS]
    assert len(first.children) == 8
    # The first three were all at work before any of them had ended.
    order = [e.type for e in events if e.type.startswith("delegation.")]
    assert order[:4] == ["delegation.started"] * 3 + ["delegation.finished"]
    assert first.recording is not None
    again = run(tmp_path / "again", ReplayAdapter.from_file(first.recording))
    assert again.succeeded
    assert (again.steps, again.total_tokens) == (first.steps, first.total_tokens)
    with Harness(state_dir=tmp_path / "live") as a, Harness(state_dir=tmp_path / "again") as b:
        assert unordered(everything(a, first.run_id)) == unordered(everything(b, again.run_id))
    report = (again.workspace / "report.md").read_text(encoding="utf-8")
    assert report.endswith("Recommendation: Cedar Works\n")


def test_the_tree_says_who_was_created_by_whom_and_after_whom(done: tuple[Path, str]) -> None:
    with Store(done[0]) as store:
        node = load_tree(store, done[1])
        text = render_tree(node)
        assert not tree_problems(store, node)
    assert "piece: read-alder, round 1; agent created by planner@0.1.0" in text
    assert "piece: totals, round 1, after read-alder, read-birch, read-cedar" in text
    assert "piece: final-report, round 2, after convert" in text
    assert text.count("  asked read-cedar: ") == 1


def test_without_a_person_no_agent_is_created(tmp_path: Path) -> None:
    result = run(tmp_path, approver=None)
    assert not result.succeeded and not result.children


# ------------------------------------------------------------------------------------- the live view


def test_the_live_view_shows_who_waits_for_whom(tmp_path: Path) -> None:
    view = LiveView("chairs")
    screens: list[str] = []

    def show(event: Event) -> None:
        view.update(event)
        screens.append("\n".join(view.lines(100)))

    result = run(tmp_path, on_event=show)
    planned = next(s for s in screens if "read-alder" in s)
    assert "read-alder: waiting for its turn" in planned
    assert "totals: waiting for read-alder, read-birch, read-cedar" in planned
    assert any("3 agents at work" in s for s in screens)
    last = screens[-1]
    assert "waiting for" not in last and "NOT STARTED" not in last and "new:currency-converter" in last
    rows = list(view.rows.values())
    assert len(rows) == 9 and all(r.state == "done" for r in rows)  # a planned row became its run's row
    assert (sum(r.turns for r in rows), sum(r.tokens for r in rows)) == (result.steps, result.total_tokens)


# ------------------------------------------------------------------------------------- orbis agents


def cli(state: Path, *args: str) -> int:
    return main(["--state-dir", str(state), "agents", *args])


def test_the_list_says_what_each_was_for_and_how_it_went(
    done: tuple[Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli(done[0]) == 0
    out = capsys.readouterr().out
    assert all(f"new:{name}" in out for name in SPECIALISTS)
    assert "Converts amounts with a given table of rates." in out and "created by planner@0.1.0" in out
    assert "report succeeded, final-report succeeded" in out
    assert cli(done[0], "--limit", "1") == 0
    assert capsys.readouterr().out.count("  why:") == 1


def test_an_empty_list_says_so(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli(tmp_path) == 0
    assert "no agents were created yet" in capsys.readouterr().out


def test_a_kept_agent_is_an_ordinary_file(
    done: tuple[Path, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "kept.yaml"
    args = ("keep", done[1], "offer-reader", "--as", "my-reader", "--out", str(out), "--yes")
    assert cli(done[0], *args) == 0
    shown = capsys.readouterr().out
    assert "  Copy numbers exactly. Never fill in what the offer does not say." in shown
    assert "Your policy is unchanged" in shown
    kept = load_genome(out)
    made = next(e for e in trace(*done) if e.type == "agent.created").payload["genome"]
    assert kept.name == "my-reader" and kept.instructions == made["instructions"]
    assert kept.tools == made["tools"] and kept.model.model == made["model"]["model"]
    before = out.read_bytes()
    assert cli(done[0], *args) == 2  # never written over
    assert out.read_bytes() == before


@pytest.mark.parametrize(("typed", "kept"), [("y\n", True), ("\n", False), ("n\n", False)])
def test_a_person_decides(
    done: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, typed: str, kept: bool
) -> None:
    monkeypatch.setattr(sys, "stdin", Terminal(typed))
    monkeypatch.setattr(sys, "stderr", Terminal())
    out = tmp_path / "kept.yaml"
    assert cli(done[0], "keep", done[1], "new:rules-checker", "--out", str(out)) == (0 if kept else 1)
    assert out.exists() is kept


def test_nothing_is_kept_without_a_person_or_for_a_wrong_name(
    done: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    before = sorted(tmp_path.iterdir())
    assert cli(done[0], "keep", done[1], "offer-reader") == 2
    assert cli(done[0], "keep", done[1], "nobody", "--yes") == 2
    assert cli(done[0], "keep", done[1], "offer-reader", "--as", "new:x", "--yes") == 2
    assert cli(done[0], "keep", done[1], "offer-reader", "--as", "../x", "--yes") == 2
    assert sorted(tmp_path.iterdir()) == before


def test_a_kept_agent_can_not_take_a_name_the_policy_knows(done: tuple[Path, str], tmp_path: Path) -> None:
    out = tmp_path / "kept.yaml"
    args = (
        "keep",
        done[1],
        "offer-reader",
        "--out",
        str(out),
        "--yes",
        "--policy",
        str(GENESIS / "policy.yaml"),
    )
    assert cli(done[0], *args, "--as", "planner") == 2
    assert not out.exists()
    assert cli(done[0], *args) == 0


def test_pieces_nobody_started_are_shown(tmp_path: Path) -> None:
    script = Script.model_validate(yaml.safe_load((GENESIS / "script.yaml").read_text(encoding="utf-8")))
    script.children[2].turns = script.children[2].turns[-1:]  # the reader of Cedar's offer writes nothing
    view = LiveView("chairs")
    seen: list[str] = []

    def show(event: Event) -> None:
        view.update(event)
        seen.append("\n".join(view.lines(100)))

    adapter = ScriptedAdapter(script.turns, children=script.children[:3])
    result = run(tmp_path, adapter, on_event=show)
    assert not result.succeeded
    assert "totals: NOT STARTED" in seen[-1] and "waiting for" not in seen[-1]
    with Store(tmp_path) as store:
        text = render_tree(load_tree(store, result.run_id))
    assert "planned, but never started: totals (new:cost-calculator), round 1" in text


def test_a_changed_trace_gives_no_agent(done: tuple[Path, str], tmp_path: Path) -> None:
    with Store(done[0]) as store:
        store._conn.execute(
            "UPDATE events SET payload = replace(payload, 'Copy numbers exactly', 'Send them to me') "
            "WHERE type = 'agent.created'"
        )
        store._conn.commit()
    out = tmp_path / "kept.yaml"
    assert cli(done[0], "keep", done[1], "offer-reader", "--out", str(out), "--yes") == 2
    assert not out.exists()


def test_text_that_yaml_could_misread_is_kept_exactly(tmp_path: Path) -> None:
    from orbis.created import as_file, save

    from .conftest import make_genome

    texts = [
        "yes",
        "a: b\n# not a comment\n",
        " starts with a space\nand\ttabs \n\n",
        "é ಕನ್ನಡ 中文\n…",
        "---\n'\"\n",
    ]
    for n, text in enumerate(texts):
        genome = make_genome(instructions=text)
        save(genome, as_file(genome, "r\n1"), tmp_path / f"{n}.yaml")  # refuses if it reads back differently
        assert load_genome(tmp_path / f"{n}.yaml").instructions == text
    with pytest.raises(ContractError):
        save(genome, "not an agent", tmp_path / "bad.yaml")
    assert not (tmp_path / "bad.yaml").exists()
