"""``orbis new``: the files work as they are, and nothing is ever replaced."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from orbis import ScriptedAdapter, starter
from orbis.cli import main
from orbis.contracts import load_genome, load_policy, load_task
from orbis.harness import Harness

PACKED = Path(starter.__file__).parent / "starter_files"


@pytest.fixture
def here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("ORBIS_STATE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_the_printed_commands_work(
    here: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(["new", "my agent"]) == 0
    cd, run = (line.strip() for line in capsys.readouterr().out.splitlines() if line.startswith("  "))
    monkeypatch.chdir(here / shlex.split(cd)[1])
    assert main(shlex.split(run)[1:]) == 0
    out = capsys.readouterr().out
    assert out.count("FAILED") == 1 and "status: succeeded" in out  # the gap is found, then corrected
    assert main(["validate", "task.yaml", "agent.yaml", "policy.yaml"]) == 0
    guide = Path("README.md").read_text(encoding="utf-8")
    assert run in guide
    assert set(re.findall(r"`(\w+\.yaml)`", guide)) == {p.name for p in PACKED.glob("*.yaml")}


def test_the_files_are_exact_copies_and_all_of_them(here: Path) -> None:
    assert main(["new", "a/b"]) == 0
    assert {p.name: p.read_bytes() for p in (here / "a" / "b").iterdir()} == {
        p.name: p.read_bytes() for p in PACKED.iterdir()
    }


@pytest.mark.parametrize("name", starter.FILES)
def test_nothing_is_replaced(here: Path, capsys: pytest.CaptureFixture[str], name: str) -> None:
    (here / name).write_text("mine", encoding="utf-8")
    assert main(["new", "."]) == 2
    assert f"already has {name}" in capsys.readouterr().err
    assert [p.name for p in here.iterdir()] == [name] and (here / name).read_text(encoding="utf-8") == "mine"


def test_a_file_in_place_of_the_folder(here: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (here / "taken").write_text("mine", encoding="utf-8")
    assert main(["new", "taken"]) == 2
    assert "cannot create taken" in capsys.readouterr().err


def test_the_checks_tell_good_lists_from_bad_ones(tmp_path: Path) -> None:
    good = "- [ ] Priya: update the website, by Friday\n- [ ] Tom: call the printer, by Tuesday\n"
    good += "- [ ] Aisha: send the invoice, by Wednesday\n"
    for text, status in (
        (good, "succeeded"),
        ("# To do\n\n" + good.replace(", by", " by"), "succeeded"),
        (good + "- [ ] All: keep the logo blue\n", "failed"),
        (good.replace("Tuesday", "Monday"), "failed"),
        (good.replace("- [ ] ", "* "), "failed"),
    ):
        assert _status(tmp_path, text) == status, text


def _status(state: Path, text: str) -> str:
    write = {"name": "write_file", "arguments": {"path": "todo.md", "content": text}}
    adapter = ScriptedAdapter([{"text": "", "tool_calls": [write]}, {"text": "Done."}, {"text": "Done."}])
    with Harness(state_dir=state, policy=load_policy(PACKED / "policy.yaml")) as harness:
        task, agent = load_task(PACKED / "task.yaml"), load_genome(PACKED / "agent.yaml")
        return harness.run(task, agent, adapter=adapter).status
