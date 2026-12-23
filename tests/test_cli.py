from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from orbis.cli import main

from .conftest import EXAMPLES, REPO_ROOT

HELLO = EXAMPLES / "hello-file"


def _run_hello(state: Path, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str]:
    code = main(
        [
            "--state-dir",
            str(state),
            "run",
            str(HELLO / "task.yaml"),
            "--agent",
            str(HELLO / "agent.yaml"),
            "--script",
            str(HELLO / "script.yaml"),
            *extra,
        ]
    )
    return code, capsys.readouterr().out


def test_validate(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    scripts = ("script.yaml", "scripts")  # a script file, or a folder of them
    files = [str(p) for p in EXAMPLES.rglob("*.yaml") if not set(scripts) & set(p.parts)]
    assert main(["validate", *files]) == 0
    assert capsys.readouterr().out.count("ok ") == len(files)
    bad = tmp_path / "bad.yaml"
    bad.write_text("orbis_task: '1'\nobjective: x\nverification: []\n", encoding="utf-8")
    assert main(["validate", str(bad)]) == 2
    assert "verification" in capsys.readouterr().out


def test_schema(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schema", "genome"]) == 0
    assert "orbis_genome" in json.loads(capsys.readouterr().out)["properties"]


def test_run_status_trace_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = tmp_path / "state"
    code, out = _run_hello(state, capsys)
    assert code == 0
    assert "status: succeeded" in out and "verifiers: 1/1 passed" in out
    assert "tool.completed" in out  # live event lines
    run_id = next(line.split()[-1] for line in out.splitlines() if line.startswith("run id:"))

    assert main(["--state-dir", str(state), "status"]) == 0
    assert run_id in capsys.readouterr().out
    assert main(["--state-dir", str(state), "status", run_id[-6:], "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "succeeded"

    assert main(["--state-dir", str(state), "trace", run_id]) == 0
    trace = capsys.readouterr().out
    assert "verification.result" in trace and "PASSED" in trace

    assert main(["--state-dir", str(state), "trace", run_id, "--json"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert json.loads(lines[-1])["type"] == "run.finished"

    assert main(["--state-dir", str(state), "trace", run_id, "--verify"]) == 0
    assert "trace intact" in capsys.readouterr().out

    with sqlite3.connect(state / "orbis.db", isolation_level=None) as raw:
        raw.execute("UPDATE events SET payload='{}' WHERE run_id=? AND seq=2", (run_id,))
    assert main(["--state-dir", str(state), "trace", run_id, "--verify"]) == 1
    assert "TRACE TAMPERED" in capsys.readouterr().out

    assert main(["--state-dir", str(state), "cancel", run_id]) == 1  # already finished
    assert "not running" in capsys.readouterr().out


def test_run_json_and_failure_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = tmp_path / "wrong.yaml"
    script.write_text(
        "orbis_script: 1\nturns:\n"
        "  - tool_calls: [{name: write_file, arguments: {path: fizzbuzz.txt, content: nope}}]\n"
        "  - text: done\n"
        "  - text: still done\n",
        encoding="utf-8",
    )
    code = main(
        [
            "--state-dir",
            str(tmp_path / "s"),
            "run",
            str(HELLO / "task.yaml"),
            "--agent",
            str(HELLO / "agent.yaml"),
            "--script",
            str(script),
            "--json",
        ]
    )
    result = json.loads(capsys.readouterr().out)
    assert code == 1 and result["status"] == "failed"
    assert result["checks"][0]["passed"] is False


def test_errors_have_clear_messages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--state-dir", str(tmp_path), "trace", "nope"]) == 2
    assert "no run matches" in capsys.readouterr().err
    assert (
        main(
            [
                "--state-dir",
                str(tmp_path),
                "run",
                str(HELLO / "agent.yaml"),
                "--agent",
                str(HELLO / "agent.yaml"),
            ]
        )
        == 2
    )
    assert "not a task contract" in capsys.readouterr().err
    assert main(["--state-dir", str(tmp_path), "status"]) == 0
    assert main(["version"]) == 0


def test_console_script_entry_point(tmp_path: Path) -> None:
    out = subprocess.run(
        [sys.executable, "-m", "orbis.cli", "version"], capture_output=True, text=True, check=True
    )
    assert out.stdout.startswith("orbis ")


# ----------------------------------------------------------------------- mistakes get a message, no traceback


UNUSABLE = [b"", b"- 1", b"\xff\xfe\x00", b"[" * 3000, b"a: \x00", b"a: " + b"9" * 5000, b"a: &a [*a]"]


@pytest.mark.parametrize("content", UNUSABLE)
@pytest.mark.parametrize("option", ["task", "--agent", "--script", "--policy", "--replay"])
def test_an_unusable_file_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes, option: str
) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_bytes(content)
    hello = REPO_ROOT / "examples" / "hello-file"
    given = {"task": hello / "task.yaml", "--agent": hello / "agent.yaml", "--script": hello / "script.yaml"}
    if option == "--replay":
        del given["--script"]
    given[option] = bad
    options = [str(part) for name, file in given.items() if name != "task" for part in (name, file)]
    assert main(["--state-dir", str(tmp_path / "state"), "run", str(given["task"]), *options]) == 2
    assert "bad.yaml" in capsys.readouterr().err


def test_a_folder_in_place_of_a_file_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", str(tmp_path)]) == 2
    assert "cannot read" in capsys.readouterr().out
    state = ["--state-dir", str(tmp_path / "state")]
    assert main([*state, "memory", "add", "project:x", "note", str(tmp_path)]) == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_a_state_folder_that_can_not_be_used(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "file").write_text("x", encoding="utf-8")
    assert main(["--state-dir", str(tmp_path / "file"), "status"]) == 1
    assert "file" in capsys.readouterr().err
    (tmp_path / "orbis.db").write_text("not a database " * 100, encoding="utf-8")
    assert main(["--state-dir", str(tmp_path), "status"]) == 1
    assert "ORBIS's own database can't be used" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such pipes")
def test_a_reader_that_stops_early_gets_no_traceback() -> None:
    command = f'"{sys.executable}" -m orbis schema task | head -n 1'
    done = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=60)
    assert done.stdout == "{\n" and done.stderr == ""
