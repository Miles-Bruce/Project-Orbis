"""M3 step 2: the `orbis memory` commands."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from orbis.cli import main


def run(state: Path, *args: str) -> int:
    return main(["--state-dir", str(state), "memory", *args])


def test_add_get_list_stats_verify_forget(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = tmp_path / ".orbis"
    note = tmp_path / "plan.md"
    note.write_text("# Plan\n\nShip the memory store.\n" * 40, encoding="utf-8")

    assert run(state, "add", "project:docs", "notes/plan.md", str(note)) == 0
    assert "stored project:docs notes/plan.md version 1" in capsys.readouterr().out
    assert run(state, "add", "project:docs", "notes/plan.md", str(note)) == 0
    assert "already stored" in capsys.readouterr().out

    out_file = tmp_path / "back.md"
    assert run(state, "get", "project:docs", "notes/plan.md", "-o", str(out_file)) == 0
    assert out_file.read_bytes() == note.read_bytes()
    assert run(state, "get", "project:docs", "notes/plan.md", "-o", str(out_file)) == 2  # won't overwrite
    assert "already exists" in capsys.readouterr().err

    assert run(state, "list") == 0
    assert "project:docs" in capsys.readouterr().out
    assert run(state, "list", "project:docs", "--json") == 0
    [row] = json.loads(capsys.readouterr().out)
    assert (row["name"], row["version"], row["by"]) == ("notes/plan.md", 1, "owner")

    assert run(state, "stats") == 0
    out = capsys.readouterr().out
    assert "database file:" in out and "all overhead counted" in out
    assert run(state, "stats", "--json") == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["logical_bytes"] == note.stat().st_size and stats["scopes"][0]["scope"] == "project:docs"

    assert run(state, "verify") == 0
    assert ": ok" in capsys.readouterr().out

    assert run(state, "forget", "project:docs", "notes/plan.md") == 2  # nobody to confirm in a test
    assert "add --yes" in capsys.readouterr().err
    assert run(state, "forget", "project:docs", "notes/plan.md", "--yes") == 0
    assert "forgot project:docs notes/plan.md version(s) 1" in capsys.readouterr().out
    assert run(state, "list") == 0
    assert "memory is empty" in capsys.readouterr().out


def test_get_writes_exact_bytes_to_stdout(tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    state = tmp_path / ".orbis"
    data = bytes(range(256)) * 50
    blob = tmp_path / "blob.bin"
    blob.write_bytes(data)
    assert run(state, "add", "private:writer", "blob", str(blob)) == 0
    capsysbinary.readouterr()
    assert run(state, "get", "private:writer", "blob") == 0
    assert capsysbinary.readouterr().out == data


def test_add_reads_standard_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / ".orbis"
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"from stdin\n")))
    assert run(state, "add", "project:docs", "piped") == 0
    capsys.readouterr()
    assert run(state, "list", "project:docs", "--json") == 0
    assert json.loads(capsys.readouterr().out)[0]["bytes"] == len(b"from stdin\n")


def test_a_key_is_refused_with_a_clear_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = tmp_path / ".orbis"
    leaky = tmp_path / "leaky.txt"
    key = "sk-" + "ant-" + "api03-" + "Q" * 40  # assembled at runtime; not a real key
    leaky.write_text(f"ANTHROPIC_API_KEY={key}\n", encoding="utf-8")
    assert run(state, "add", "project:docs", "leaky", str(leaky)) == 1
    err = capsys.readouterr().err
    assert "an Anthropic API key" in err and key not in err
    assert run(state, "list") == 0
    assert "memory is empty" in capsys.readouterr().out


def test_named_secret_from_the_environment_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / ".orbis"
    monkeypatch.setenv("OPENAI_API_KEY", "plain-looking-secret-value")  # named in the default policy
    leaky = tmp_path / "leaky.txt"
    leaky.write_text("the value is plain-looking-secret-value\n", encoding="utf-8")
    assert run(state, "add", "project:docs", "leaky", str(leaky)) == 1
    assert "the value of OPENAI_API_KEY" in capsys.readouterr().err


def test_policy_limits_apply(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = tmp_path / ".orbis"
    state.mkdir()
    (state / "policy.yaml").write_text(
        "orbis_policy: '1'\nmemory:\n  max_item_bytes: 100\n  max_scope_bytes: 1000\n", encoding="utf-8"
    )
    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * 101)
    assert run(state, "add", "project:docs", "big", str(big)) == 1
    assert "limit per item is 100" in capsys.readouterr().err


def test_missing_items_and_bad_names_give_clear_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / ".orbis"
    assert run(state, "get", "project:docs", "nothing") == 1
    assert "no item 'nothing' in project:docs" in capsys.readouterr().err
    assert run(state, "get", "Project:docs", "x") == 1
    assert "invalid memory scope" in capsys.readouterr().err
    assert run(state, "forget", "project:docs", "nothing", "--yes") == 1
    assert "no item" in capsys.readouterr().err


def test_verify_reports_damage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import sqlite3

    state = tmp_path / ".orbis"
    blob = tmp_path / "blob.bin"
    blob.write_bytes(bytes(range(256)) * 20)
    assert run(state, "add", "project:docs", "blob", str(blob)) == 0
    with sqlite3.connect(state / "memory.db") as db:
        db.execute("UPDATE packs SET data = zeroblob(LENGTH(data))")
    assert run(state, "verify") == 1
    assert "PROBLEM" in capsys.readouterr().out


def test_a_file_whose_name_holds_a_key_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from .fake_keys import FAKE_KEYS

    state = tmp_path / ".orbis"
    key = FAKE_KEYS["a GitHub token"]
    f = tmp_path / f"{key}.txt"
    f.write_text("harmless\n", encoding="utf-8")
    assert run(state, "add", "project:docs", "note", str(f)) == 1  # the file name goes into the source
    err = capsys.readouterr().err
    assert "the source information contains a GitHub token" in err and key not in err


def test_copy_moves_one_version_to_another_scope_and_records_where_from(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from orbis.memory.store import MemoryStore

    state = tmp_path / ".orbis"
    note = tmp_path / "plan.md"
    note.write_bytes(b"first\n")
    assert run(state, "add", "private:helper", "plan.md", str(note)) == 0
    note.write_bytes(b"second\n")
    assert run(state, "add", "private:helper", "plan.md", str(note)) == 0
    capsys.readouterr()

    assert (
        run(state, "copy", "private:helper", "plan.md", "project:docs", "--version", "1", "--as", "old.md")
        == 0
    )
    assert (
        "copied private:helper plan.md version 1 to project:docs old.md version 1" in capsys.readouterr().out
    )
    assert (
        run(state, "copy", "private:helper", "plan.md", "project:docs", "--version", "1", "--as", "old.md")
        == 0
    )
    assert "already stored" in capsys.readouterr().out
    with MemoryStore(state / "memory.db") as s:
        assert s.read("project:docs", "old.md") == b"first\n"
        info = s.info("project:docs", "old.md")
        assert info.source["via"] == "orbis memory copy"
        assert info.source["from"] == "private:helper plan.md version 1"
        assert info.source["from_sha256"] == s.info("private:helper", "plan.md", 1).sha256
        assert [i.name for i in s.list_items("private:helper")] == ["plan.md"]  # the original stays

    assert run(state, "copy", "private:helper", "missing.md", "project:docs") == 1
    assert "no item" in capsys.readouterr().err
    assert run(state, "copy", "private:helper", "plan.md", "Project:docs") == 1
    assert "invalid memory scope" in capsys.readouterr().err
