"""The comparison of one agent with a team: fair to both, repeatable, and never spends without a yes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orbis import team_bench

from .conftest import EXAMPLES

TEAM = EXAMPLES / "team"
OWN = [
    "--task",
    str(TEAM / "task.yaml"),
    "--policy",
    str(TEAM / "policy.yaml"),
    "--one",
    str(TEAM / "agents" / "builder.yaml"),
    "--team",
    str(TEAM / "agents" / "coordinator.yaml"),
]


def test_the_scripted_comparison_has_the_published_turns_and_tokens(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert team_bench.main(["--runs", "1", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    got = [(r["one"]["turns"], r["team"]["turns"], r["tokens_team_vs_one"]) for r in rows]
    assert [g[:2] for g in got] == [(3, 5), (9, 17), (9, 17)]
    # docs/milestone-4.md. Prompt wording may move these a little; a big change needs new numbers there.
    assert [g[2] for g in got] == pytest.approx([2.17, 1.30, 0.45], rel=0.1)
    assert all(r[side]["passed"] == 1 for r in rows for side in ("one", "team"))
    assert [r["team"]["child_runs"] for r in rows] == [1, 4, 4]


def test_real_models_are_not_run_without_a_yes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("a run was started")

    monkeypatch.setattr(team_bench, "measure", never)
    assert team_bench.main([*OWN, "--runs", "3"]) == 2
    out = capsys.readouterr().out
    assert "6 runs" in out and "$6.00" in out and "--yes" in out


def test_all_four_files_are_needed(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        team_bench.main(OWN[:2])
