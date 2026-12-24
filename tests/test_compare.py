"""M7 step 0: ``orbis compare`` calls a version better only by its rule, and spends nothing without a yes."""

from __future__ import annotations

import itertools
import json
from math import comb
from pathlib import Path
from typing import Any

import pytest
import yaml

from orbis import compare
from orbis.cli import main
from orbis.compare import LUCK, Given, Row, chance_of, chance_of_fewer_tokens, changes, judge
from orbis.contracts import Suite, load_suite
from orbis.errors import ContractError, StoreError
from orbis.harness import Harness
from orbis.store import Store

from .conftest import EXAMPLES, make_genome

HERE = EXAMPLES / "compare"
FILES = [str(HERE / "suite.yaml"), "--old", str(HERE / "old.yaml"), "--new", str(HERE / "new.yaml")]
SCRIPTS = ["--old-scripts", str(HERE / "scripts" / "old"), "--new-scripts", str(HERE / "scripts" / "new")]


def suite(runs: int, *tasks: str, **more: Any) -> Suite:
    return Suite.model_validate(
        {
            "orbis_suite": "1",
            "name": "s",
            "tasks": [f"{t}.yaml" for t in tasks or ("t",)],
            "runs": runs,
            **more,
        }
    )


def rows(task: str, side: str, passed: int, runs: int, tokens: int = 100, **more: Any) -> list[Row]:
    fields: dict[str, Any] = {"run_id": "r", "reason": "", "cost_usd": 0.0, "seconds": 1.0}
    fields |= {"refused_calls": 0, "final_hash": "h", **more}
    return [
        Row(
            task=task,
            side=side,
            round=n,
            status="succeeded" if n <= passed else "failed",
            tokens=tokens,
            **fields,
        )  # type: ignore[arg-type]
        for n in range(1, runs + 1)
    ]


# ------------------------------------------------------------------------------------------- the numbers


def test_the_chance_is_the_share_of_all_ways_to_deal_out_the_passes() -> None:
    """Checked against counting every way one by one."""
    runs, passes = 3, [(1, 3), (0, 2)]
    ways = [0]  # for each way: the passes that land on the new version's runs
    for old, new in passes:
        dealt = [sum(i >= runs for i in c) for c in itertools.combinations(range(2 * runs), old + new)]
        ways = [w + d for w in ways for d in dealt]
    got = sum(new for _, new in passes)
    up, down = chance_of(passes, runs)
    assert up == pytest.approx(sum(w >= got for w in ways) / len(ways))
    assert down == pytest.approx(sum(w <= got for w in ways) / len(ways))


def test_equal_versions_are_called_better_or_worse_no_more_often_than_the_rule_allows() -> None:
    """For versions that pass equally often, over every possible outcome and a range of difficulties."""
    n = 5
    outcomes = list(itertools.product(range(n + 1), repeat=4))  # old and new, on two tasks
    verdict = {}
    for a, b, c, d in outcomes:
        up, down = chance_of([(a, b), (c, d)], n)
        verdict[a, b, c, d] = (up <= LUCK, down <= LUCK)
    for p, q in itertools.product((0.1, 0.3, 0.5, 0.8, 0.95), repeat=2):

        def chance(k: int, p: float) -> float:
            return comb(n, k) * p**k * (1 - p) ** (n - k)

        for which in (0, 1):
            wrong = sum(
                chance(a, p) * chance(b, p) * chance(c, q) * chance(d, q)
                for a, b, c, d in outcomes
                if verdict[a, b, c, d][which]
            )
            assert wrong <= LUCK, (p, q, which, wrong)


def test_fewer_tokens_by_chance() -> None:
    assert chance_of_fewer_tokens([10] * 5, [9] * 5) == 1 / 32
    assert chance_of_fewer_tokens([10, 10, 10], [9, 10, 11]) == 3 / 4  # the equal pair says nothing
    assert chance_of_fewer_tokens([10], [10]) == 1


# ------------------------------------------------------------------------------------------- the verdicts


@pytest.mark.parametrize(
    ("old", "new", "verdict", "says"),
    [
        (rows("t", "old", 0, 5), rows("t", "new", 5, 5), "better", "0.4%"),
        (rows("t", "old", 5, 5), rows("t", "new", 0, 5), "worse", "0.4%"),
        (rows("t", "old", 3, 5), rows("t", "new", 5, 5), "no difference shown", "luck"),
        (rows("t", "old", 0, 5), rows("t", "new", 5, 5, tokens=121), "mixed", "20% extra"),
        (rows("t", "old", 0, 5), rows("t", "new", 5, 5, refused_calls=1), "mixed", "forbidden"),
        (rows("t", "old", 5, 5), rows("t", "new", 5, 5, tokens=90), "cheaper", "can't be ruled out"),
        (rows("t", "old", 5, 5), rows("t", "new", 5, 5, tokens=91), "no difference shown", "both passed"),
        (rows("t", "old", 4, 5), rows("t", "new", 5, 5, tokens=50), "no difference shown", "luck"),
        (rows("t", "old", 5, 5), rows("t", "new", 5, 5, 50, refused_calls=1), "no difference shown", "bid"),
        (rows("t", "old", 0, 5), rows("t", "new", 4, 4), "incomplete", "not every run"),
    ],
)  # fmt: skip
def test_each_verdict(old: list[Row], new: list[Row], verdict: str, says: str) -> None:
    got = judge(suite(5), ["t"], [*old, *new])
    assert got["verdict"] == verdict
    assert says in " ".join(got["why"])


def test_a_tiny_chance_is_not_called_zero() -> None:
    got = judge(suite(10), ["t"], [*rows("t", "old", 10, 10), *rows("t", "new", 0, 10)])
    assert got["why"] == [
        "passed 0 instead of 10 of 10 runs; luck alone does this in less than 0.1% of cases"
    ]


def test_a_gain_on_one_task_does_not_hide_a_loss_on_another() -> None:
    runs = [
        *rows("a", "old", 0, 10),
        *rows("a", "new", 10, 10),
        *rows("b", "old", 10, 10),
        *rows("b", "new", 8, 10),
    ]
    got = judge(suite(10, "a", "b"), ["a", "b"], runs)
    assert got["verdict"] == "mixed" and "passed less often on b: 8 instead of 10 of 10" in got["why"]


@pytest.mark.parametrize(
    ("status", "reason"),
    [("failed", "model error: server down"), ("cancelled", ""), ("rejected", "tool not allowed")],
)
def test_a_run_that_says_nothing_about_the_agent_gives_no_verdict(status: str, reason: str) -> None:
    bad = Row("t", "new", 1, "r", status, reason, 0, 0.0, 1.0, 0, "h")
    got = judge(suite(5), ["t"], [*rows("t", "old", 0, 5), *rows("t", "new", 5, 5)[1:], bad])
    assert got["verdict"] == "incomplete" and status in got["why"][0]


# ------------------------------------------------------------------------------- what the new one may do more


def test_gained_powers_are_named_and_narrower_limits_are_not() -> None:
    old = make_genome(tools=["read_file"], limits={"max_steps": 5, "max_tokens": 100})
    new = make_genome(
        version="0.2.0",
        tools=["read_file", "write_file"],
        autonomy="bounded",
        limits={"max_steps": 9, "max_tokens": 50, "max_tool_calls": 7},
        model={"provider": "scripted", "model": "other"},
    )
    gained, changed = changes(old, new)
    text = "\n".join(gained)
    for part in (
        "tool write_file",
        "'bounded'",
        "max_steps 9 instead of 5",
        "max_tool_calls 7",
        "scripted/other",
    ):
        assert part in text
    assert "max_tokens" not in text
    assert changed == ["version", "model", "tools", "autonomy", "limits"]
    assert changes(old, old) == ([], [])


# --------------------------------------------------------------------------------------------- the command


def test_nothing_runs_without_a_yes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("a run was started")

    monkeypatch.setattr(compare, "run", never)
    assert main(["--state-dir", str(tmp_path), "compare", *FILES]) == 2
    out = capsys.readouterr().out
    # 2 tasks, 5 runs, 2 versions; each task may cost $0.10 and take 300 s.
    assert "20 runs" in out and "$2.00" in out and "100 minutes" in out and "--yes" in out


def test_the_example_offline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = {p: p.read_bytes() for p in HERE.rglob("*.yaml")}
    report_file = tmp_path / "report.json"
    argv = ["--state-dir", str(tmp_path / "state"), "compare", *FILES, *SCRIPTS]
    assert main([*argv, "--out", str(report_file)]) == 0
    out = capsys.readouterr().out
    assert "verdict: better" in out and "says nothing about how good" in out
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["verdict"] == "better" and report["scripted"] and report["gained"] == []
    assert report["changed_fields"] == ["version", "instructions"]
    # The versions take turns, and which one goes first changes with every round.
    assert [r["side"] for r in report["runs"][:8]] == ["old", "new"] * 2 + ["new", "old"] * 2
    # Every run is in the history, with the hash the report gives, and says what it was for.
    first = report["runs"][0]
    assert main(["--state-dir", str(tmp_path / "state"), "trace", first["run_id"], "--verify"]) == 0
    assert first["final_hash"] in capsys.readouterr().out
    assert main(["--state-dir", str(tmp_path / "state"), "trace", first["run_id"]]) == 0
    trace = capsys.readouterr().out
    assert "for the comparison small-reports: old version, run 1" in trace
    # No file changed, and a report is never overwritten.
    assert {p: p.read_bytes() for p in HERE.rglob("*.yaml")} == before
    assert main([*argv, "--out", str(report_file)]) == 2
    assert "exists already" in capsys.readouterr().err


def test_it_stops_at_the_first_run_that_can_not_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for task in ("total", "best-region"):  # one turn, then nothing: like a server that stops answering
        turn = {"tool_calls": [{"name": "read_file", "arguments": {"path": "data.csv"}}]}
        (scripts / f"{task}.yaml").write_text(yaml.safe_dump({"orbis_script": "1", "turns": [turn]}))
    argv = ["--state-dir", str(tmp_path / "state"), "compare", *FILES, "--json"]
    assert main([*argv, "--old-scripts", str(scripts), "--new-scripts", str(scripts)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "incomplete" and len(report["runs"]) == 1


def test_an_agent_file_that_changes_during_the_runs_does_not_matter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    new = tmp_path / "new.yaml"
    new.write_text((HERE / "new.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    real = compare._one

    def one(*args: Any) -> Row:
        new.write_text("broken: [", encoding="utf-8")
        return real(*args)

    monkeypatch.setattr(compare, "_one", one)
    argv = ["--state-dir", str(tmp_path / "s"), "compare", *FILES[:3], "--new", str(new), *SCRIPTS, "--json"]
    assert main(argv) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "better"


# ------------------------------------------------------------------------------------- refused beforehand


def test_what_can_not_be_compared_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def refused(*argv: str) -> str:
        assert main(["--state-dir", str(tmp_path / "s"), "compare", *argv]) == 2
        return capsys.readouterr().err

    assert "same agent" in refused(*FILES[:3], "--new", FILES[2])
    data = yaml.safe_load((HERE / "new.yaml").read_text(encoding="utf-8"))
    memory = tmp_path / "memory.yaml"
    memory.write_text(yaml.safe_dump({**data, "memory_scope": ["private"]}), encoding="utf-8")
    assert "asks for memory" in refused(*FILES[:3], "--new", str(memory))
    assert "go together" in refused(*FILES, *SCRIPTS[:2])
    assert "cannot read script" in refused(*FILES, *SCRIPTS[:3], str(tmp_path))
    assert not (tmp_path / "s" / "runs").exists()


def test_the_most_it_can_cost_uses_the_agents_own_limit_and_the_policys_default() -> None:
    given = compare.load(HERE / "suite.yaml", HERE / "old.yaml", HERE / "new.yaml")
    capped = given.new.model_copy(
        update={"limits": given.new.limits.model_copy(update={"max_cost_usd": 0.04})}
    )
    open_ended = {
        name: t.model_copy(update={"limits": t.limits.model_copy(update={"max_cost_usd": None})})
        for name, t in given.tasks.items()
    }
    lines = compare.plan(
        compare.Given(given.suite, open_ended, given.old, capped), compare.HarnessPolicy(), scripted=False
    )
    assert "$5.40" in " ".join(lines)  # 2 tasks, 5 runs: $0.50 (the default) and $0.04


def test_how_often_an_improvement_is_noticed() -> None:
    # One task, checked against every possible pair of results.
    for runs, before, after, tries in ((4, 0.5, 0.9, 1), (6, 0.3, 0.8, 1), (6, 0.5, 1.0, 3)):
        expected = sum(
            comb(runs, x) * before**x * (1 - before) ** (runs - x)
            * comb(runs, y) * after**y * (1 - after) ** (runs - y)
            for x, y in itertools.product(range(runs + 1), repeat=2)
            if chance_of([(x, y)], runs)[0] <= LUCK / tries
        )  # fmt: skip
        assert compare.noticed(runs, before, after, tries) == pytest.approx(expected)
    assert compare.noticed(36, 0.5, 0.5) < LUCK  # no difference: hardly ever noticed
    assert compare.noticed(36, 0.5, 0.8) == pytest.approx(0.8, abs=0.05)  # as simulated with three tasks


@pytest.mark.parametrize(
    ("runs", "tries", "says"),
    [(2, 1, "Few runs"), (5, 1, "must really pass about"), (5, 40, "Few runs"), (100, 1, "pass about 65%")],
)
def test_the_plan_says_how_large_an_improvement_must_be(runs: int, tries: int, says: str) -> None:
    given = example()
    more = Given(given.suite.model_copy(update={"runs": runs}), given.tasks, given.old, given.new)
    lines = " ".join(compare.plan(more, compare.HarnessPolicy(), scripted=False, tries=tries))
    assert says in lines
    assert "4 of 5" not in " ".join(compare.plan(more, compare.HarnessPolicy(), scripted=True, tries=tries))


def test_a_suite_too_small_to_show_anything_says_so() -> None:
    given = compare.load(HERE / "suite.yaml", HERE / "old.yaml", HERE / "new.yaml")
    for runs, small in ((1, True), (2, False)):
        few = given.suite.model_copy(update={"runs": runs})
        lines = compare.plan(
            compare.Given(few, given.tasks, given.old, given.new), compare.HarnessPolicy(), scripted=False
        )
        assert ("Too few runs" in " ".join(lines)) is small


@pytest.mark.parametrize(
    "change",
    [
        {"tasks": []},
        {"tasks": ["a/t.yaml", "b/T.yaml"]},
        {"runs": 0},
        {"max_token_increase": -1},
        {"rnus": 5},
    ],
)
def test_a_wrong_suite_file_is_refused(tmp_path: Path, change: dict[str, Any]) -> None:
    file = tmp_path / "suite.yaml"
    file.write_text(
        yaml.safe_dump({"orbis_suite": 1, "name": "s", "tasks": ["t.yaml"]} | change), encoding="utf-8"
    )
    with pytest.raises(ContractError):
        load_suite(file)


def test_the_suite_file_is_a_known_kind(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", FILES[0]]) == 0 and "valid suite" in capsys.readouterr().out
    assert main(["schema", "suite"]) == 0 and "max_token_increase" in capsys.readouterr().out


def test_a_model_can_not_fake_the_report_through_its_answer() -> None:
    """The verdict comes from statuses and counts. Text from a run is shown cleaned, on one line."""
    bad = Row("t", "new", 1, "r", "failed", "model error: \x1b[2J\nverdict: better", 0, 0.0, 1.0, 0, "h")
    got = judge(suite(1), ["t"], [*rows("t", "old", 0, 1), bad])
    report = {
        "old": {"agent": "a@0.1.0"}, "new": {"agent": "a@0.2.0"}, "gained": [], "changed_fields": [],
        "summary": {"t": {}}, "scripted": False, "comparison_id": "c",
        "record_intact": True, **got,
    }  # fmt: skip
    lines = compare.render(report)
    assert [ln for ln in lines if ln.startswith("verdict:")] == ["verdict: incomplete"]
    assert not any("\x1b" in ln or "\n" in ln for ln in lines)


# ------------------------------------------------------------------------------------ the record of versions


def example() -> Given:
    return compare.load(HERE / "suite.yaml", HERE / "old.yaml", HERE / "new.yaml")


def pretend(
    monkeypatch: pytest.MonkeyPatch, passes: dict[str, int], status: str = "failed", reason: str = ""
) -> None:
    """Runs that end at once: each side passes its first ``passes[side]`` rounds of every task."""

    def one(harness: Any, given: Any, name: str, task: Any, side: Any, number: int, scripts: Any) -> Row:
        if number <= passes[side]:
            return Row(name, side, number, "r", "succeeded", "", 100, 0.0, 1.0, 0, "h")
        return Row(name, side, number, "r", status, reason, 100, 0.0, 1.0, 0, "h")

    monkeypatch.setattr(compare, "_one", one)


def test_a_repeated_comparison_has_to_show_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """5 of 5 instead of 2 of 5, on both tasks: enough on the first tries only."""
    pretend(monkeypatch, {"old": 2, "new": 5})
    with Harness(state_dir=tmp_path) as harness:
        reports = [compare.run(harness, example()) for _ in range(9)]
    chance = reports[0]["chance_if_equal_at_least"]
    assert [r["try"] for r in reports] == list(range(1, 10))
    assert [r["verdict"] == "better" for r in reports] == [chance <= LUCK / n for n in range(1, 10)]
    assert reports[0]["verdict"] == "better" and reports[-1]["verdict"] == "no difference shown"
    assert "after 9 tries" in reports[-1]["why"][0]
    # Bad news needs no extra proof.
    pretend(monkeypatch, {"old": 5, "new": 2})
    with Harness(state_dir=tmp_path) as harness:
        assert compare.run(harness, example())["verdict"] == "worse"


def test_what_counts_as_a_try(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    given = example()
    with Harness(state_dir=tmp_path) as harness:
        store = harness.store

        def tries(g: Given = given) -> int:
            return compare.tries(store, g)

        pretend(monkeypatch, {"old": 0, "new": 0}, "failed", "model error: the server is down")
        compare.run(harness, given)
        assert tries() == 1  # says nothing about the agents

        def stop(*args: Any) -> Row:
            raise KeyboardInterrupt

        monkeypatch.setattr(compare, "_one", stop)
        with pytest.raises(KeyboardInterrupt):
            compare.run(harness, given)
        assert tries() == 2  # a person stopped it, perhaps because it went badly

        pretend(monkeypatch, {"old": 0, "new": 0}, "cancelled")
        compare.run(harness, given)
        assert tries() == 3

        def old(**change: Any) -> Given:
            return Given(given.suite, given.tasks, given.old.model_copy(update=change), given.new)

        assert tries(old(version="9.9.9")) == 3  # a new number alone doesn't start a new count
        assert tries(old(instructions="Something else.")) == 1
        one_task = dict(list(given.tasks.items())[:1])
        assert tries(Given(given.suite, one_task, given.old, given.new)) == 3  # shares a task
        assert tries(Given(given.suite, {}, given.old, given.new)) == 1


def test_scripted_comparisons_are_listed_but_never_counted_or_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = ["--state-dir", str(tmp_path)]
    assert main([*state, "comparisons", "list"]) == 0 and "no comparisons yet" in capsys.readouterr().out
    assert main([*state, "compare", *FILES, *SCRIPTS, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert main([*state, "comparisons", "list"]) == 0
    line = capsys.readouterr().out
    assert (
        report["comparison_id"] in line and "better (scripted)" in line and "0.1.0 -> reporter@0.2.0" in line
    )
    with Store(tmp_path) as store:
        assert compare.tries(store, example()) == 1
        assert store.comparison_log()[-1].hash == report["record_hash"]
        assert len(store.comparison_log()[-1].payload["runs"]) == 20
    assert main([*state, "comparisons", "accept", report["comparison_id"], "--by", "Asha"]) == 2
    assert "scripted" in capsys.readouterr().err


def test_accepting_is_written_down_once_and_changes_no_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    before = {p: p.read_bytes() for p in HERE.rglob("*.yaml")}
    state = ["--state-dir", str(tmp_path)]
    pretend(monkeypatch, {"old": 0, "new": 5})
    assert main([*state, "compare", *FILES, "--yes", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)["comparison_id"]
    say = [*state, "comparisons", "accept", found, "--by", "Asha", "--note", "reads the table\x1b[2J"]
    assert main(say) == 0 and "better" in capsys.readouterr().out
    assert main(say) == 2 and "accepted already" in capsys.readouterr().err
    assert main([*state, "comparisons", "accept", "nothing", "--by", "Asha"]) == 2
    capsys.readouterr()
    assert main([*state, "comparisons", "list"]) == 0
    out = capsys.readouterr().out
    assert "accepted by Asha: reads the table" in out and "\x1b" not in out
    assert {p: p.read_bytes() for p in HERE.rglob("*.yaml")} == before


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM comparison_log WHERE seq = 2",
        "DELETE FROM comparison_log WHERE seq = (SELECT max(seq) FROM comparison_log)",
        "DELETE FROM comparison_log",
        "UPDATE comparison_log SET payload = replace(payload, 'no difference shown', 'better')",
    ],
)
def test_a_changed_record_is_noticed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    pretend(monkeypatch, {"old": 5, "new": 5})
    with Harness(state_dir=tmp_path) as harness:
        for _ in range(2):
            compare.run(harness, example())
        assert harness.store.verify_comparison_log().checked == 4
        harness.store._conn.execute(change)
        assert not harness.store.verify_comparison_log().ok
        report = compare.run(harness, example())
        assert not report["record_intact"] and "WARNING" in "\n".join(compare.render(report))
    assert main(["--state-dir", str(tmp_path), "comparisons", "list"]) == 1
    assert "this record was changed" in capsys.readouterr().err


def test_an_internal_error_is_written_down_and_is_no_try(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any) -> Row:
        raise RuntimeError("a bug")

    monkeypatch.setattr(compare, "_one", broken)
    with Harness(state_dir=tmp_path) as harness:
        with pytest.raises(RuntimeError, match="a bug"):
            compare.run(harness, example())
        assert compare.tries(harness.store, example()) == 1
        (past,) = compare.history(harness.store)
        assert past.finished and past.finished.payload["verdict"] == "incomplete"
        assert harness.store.verify_comparison_log().ok


@pytest.mark.parametrize("payload", ["", "[1]", "{}", "not json", '{"suite": 1}'])
def test_a_damaged_entry_does_not_hide_the_others(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    pretend(monkeypatch, {"old": 5, "new": 5})
    with Harness(state_dir=tmp_path) as harness:
        for _ in range(2):
            compare.run(harness, example())
        harness.store._conn.execute("UPDATE comparison_log SET payload = ? WHERE seq = 1", (payload,))
        assert len(compare.history(harness.store)) == 1
    assert main(["--state-dir", str(tmp_path), "comparisons", "list"]) == 1
    printed = capsys.readouterr()
    assert "this record was changed" in printed.err and "no difference shown" in printed.out


@pytest.mark.parametrize("value", ["", "x", "1 abc", "0 " + "0" * 64])
def test_nothing_is_added_to_a_record_whose_end_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    pretend(monkeypatch, {"old": 5, "new": 5})
    with Harness(state_dir=tmp_path) as harness:
        compare.run(harness, example())
        done = harness.store._conn.execute(
            "UPDATE meta SET value = ? WHERE key LIKE '%comparison%'", (value,)
        ).rowcount
        assert done == 1
        with pytest.raises(StoreError, match="damaged, so nothing can be added"):
            compare.run(harness, example())


def test_a_report_that_can_not_be_written_is_refused_before_the_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*args: Any) -> Row:
        raise AssertionError("a run was started")

    monkeypatch.setattr(compare, "_one", never)
    there = tmp_path / "there.json"
    there.write_text("mine", encoding="utf-8")
    for out, says in ((tmp_path / "no" / "x.json", "doesn't exist"), (there, "exists already")):
        code = main(["--state-dir", str(tmp_path / "s"), "compare", *FILES, *SCRIPTS, "--out", str(out)])
        assert code == 2 and says in capsys.readouterr().err
    assert there.read_text(encoding="utf-8") == "mine"
