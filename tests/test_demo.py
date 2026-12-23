"""M5 step 2: ``orbis demo`` works offline in an empty folder, and never pretends to be a real model."""

from __future__ import annotations

import os
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from orbis import cli, demo
from orbis.cli import main
from orbis.store import Event

from .conftest import EXAMPLES

PACKED = Path(demo.__file__).parent / "demo_files"


def test_the_demo_uses_the_same_files_as_the_team_example() -> None:
    def contents(folder: Path) -> dict[str, str]:
        return {
            p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8") for p in folder.rglob("*.yaml")
        }

    assert contents(PACKED) == contents(EXAMPLES / "team")


def test_demo_in_an_empty_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the demo used the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ORBIS_STATE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out  # not a terminal: plain lines
    assert out.index("no AI model is used") < out.index("run.created")
    told = out[out.index("What happened:") :]
    assert (
        "The reviewer did not pass the report" in told and "Its reason: (1) " in told and "passed it" in told
    )
    assert "3 of 3 passed. The run succeeded." in told and "| Total revenue: 12200" in told
    assert "the agents' words were pre-written" in told
    assert [p.name for p in tmp_path.iterdir()] == [".orbis"]

    # The commands it suggests work as printed.
    commands = [ln.split() for ln in told.splitlines() if ln.startswith("    orbis ")]
    assert len(commands) == 2 and all(main(words[1:]) == 0 for words in commands)


def test_the_live_view_says_the_words_are_pre_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("orbis.cli.can_redraw", lambda stream: True)
    waits: list[float] = []
    # Only the demo's own pauses: subprocess also calls time.sleep while it waits for a verifier to end.
    monkeypatch.setattr(demo, "time", SimpleNamespace(sleep=waits.append))
    assert main(["--state-dir", str(tmp_path), "demo"]) == 0
    out = capsys.readouterr().out
    assert demo.TITLE in out and "pre-written" in demo.TITLE and "\x1b[2K" in out
    assert 5 < sum(waits) < 30  # long enough to follow, short enough to watch
    waits.clear()
    assert main(["--state-dir", str(tmp_path), "demo", "--fast"]) == 0
    assert not waits


def test_the_users_own_policy_is_not_used(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "policy.yaml").write_text("this is not: [a policy", encoding="utf-8")
    assert main(["--state-dir", str(tmp_path), "demo", "--plain"]) == 0


def test_the_story_follows_the_trace(tmp_path: Path) -> None:
    result, events = demo.run_demo(tmp_path, None)
    assert result.succeeded and len(demo.story(result, events)) == 7
    changed = [
        Event(**{**vars(e), "payload": {**e.payload, "result": {"passed": False, "detail": "no\x1b[2J"}}})
        if e.type == "delegation.finished"
        else e
        for e in events
    ]
    told = "\n".join(demo.story(result, changed))
    assert "passed it" not in told and "\x1b" not in told


def test_text_breaks_at_spaces_in_a_narrow_terminal(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("orbis.cli.shutil.get_terminal_size", lambda: os.terminal_size((60, 24)))
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    cli._print_wrapped(demo.INTRO)
    lines = capsys.readouterr().out.splitlines()
    assert all(len(ln) < 60 for ln in lines)
    assert " ".join(" ".join(lines).split()) == " ".join(demo.INTRO.split())  # no word was cut
