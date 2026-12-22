"""Text that is legal in JSON but awkward everywhere else must not stop a run, break a recording or fake a
verdict. Found in the review of 2026-12-23: each of these failed before."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import TaskContract
from orbis.errors import ContractError
from orbis.models import ReplayAdapter
from orbis.models.scripted import ScriptedAdapter
from orbis.redaction import Redactor, valid_unicode

from .conftest import make_genome, make_task
from .test_delegation import BUILT, DONE, HELLO, Team, ask, call, turn, write
from .test_review import Reviewed, detail, reviewer

HALF = "a\ud800b"  # half of a surrogate pair: a JSON string can hold it, UTF-8 can't
BREAKS = "one\u2028two\u2029three\x85four\x0bfive\x0csix\x1cseven"  # line ends for str.splitlines(), not JSON


@pytest.mark.parametrize("field", ["objective", "reason"])
def test_broken_unicode_in_a_form_does_not_stop_the_run(tmp_path: Path, field: str) -> None:
    team = Team(tmp_path)
    result = team.run([turn(ask(**{field: HALF})), DONE], [BUILT])
    assert result.succeeded
    assert team.harness.store.verify_chain(result.run_id).ok


def test_broken_unicode_in_an_answer_does_not_stop_the_run(tmp_path: Path) -> None:
    says = {"agent": "builder", "turns": [turn(write()), turn(text=HALF)]}
    team = Team(tmp_path)
    result = team.run([turn(ask()), turn(text=HALF)], [says])
    assert result.succeeded and team.child(result).status == "succeeded"


def test_broken_unicode_in_a_finding_is_only_a_finding(tmp_path: Path) -> None:
    text = '{"verdict": "fail", "findings": [{"criterion": 1, "problem": "a\\ud800b"}]}'
    result = review(tmp_path, text)
    assert result.status == "failed" and "reported 1 problem" in detail(result)


def test_a_verdict_that_says_both_is_not_a_pass(tmp_path: Path) -> None:
    result = review(tmp_path, '{"verdict": "fail", "verdict": "pass", "findings": []}')
    assert result.status == "failed" and "a key is given twice" in detail(result)


def review(tmp_path: Path, verdict: str) -> Any:
    look = turn(call("read_file", path="out.txt"), call("write_file", path=VERDICT, content=verdict))
    return Reviewed(tmp_path).run([turn(write()), DONE], [reviewer(look, DONE)])


VERDICT = "orbis-review/verdict.json"


def test_line_separators_in_text_do_not_break_a_teams_recording(tmp_path: Path) -> None:
    team = Team(tmp_path)
    task = make_task(allowed_tools=["read_file", "write_file", "delegate"], verification=HELLO)
    coordinator = make_genome(name="coordinator", tools=["read_file", "write_file", "delegate"])
    child = {"agent": "builder", "turns": [turn(write()), turn(text=BREAKS)]}
    script = ScriptedAdapter([turn(ask(reason=BREAKS)), turn(text=BREAKS)], children=[child])
    first = team.harness.run(task, coordinator, adapter=script, record=True)
    assert first.succeeded and first.recording is not None
    again = team.harness.run(task, coordinator, adapter=ReplayAdapter.from_file(first.recording))
    assert again.succeeded and again.total_tokens == first.total_tokens


def test_a_path_must_be_valid_unicode() -> None:
    data = make_task().model_dump(mode="json", exclude_none=True)
    with pytest.raises(ValueError, match="not valid Unicode"):
        TaskContract.model_validate({**data, "deliverables": [f"{HALF}.txt"]})


def test_secrets_are_redacted_in_keys_too() -> None:
    redactor = Redactor({"TOKEN": "correct-horse-battery"})
    assert redactor.value({"correct-horse-battery": [HALF]}) == {"[REDACTED:TOKEN]": ["a\ufffdb"]}
    assert valid_unicode({HALF: (HALF, 1)}) == {"a\ufffdb": ["a\ufffdb", 1]}


def test_a_recording_without_a_provider_is_refused_clearly() -> None:
    with pytest.raises(ContractError, match="no provider or model"):
        ReplayAdapter.from_records([{"orbis_recording": "1"}])
