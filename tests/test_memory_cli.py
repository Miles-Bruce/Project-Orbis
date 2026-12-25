"""M3 step 2: the `orbis memory` commands."""

from __future__ import annotations

import contextlib
import io
import json
import random
import sqlite3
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
    assert "database file:" in out and "none so far" in out  # one small note
    assert run(state, "stats", "--json") == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["logical_bytes"] == note.stat().st_size and stats["scopes"][0]["scope"] == "project:docs"

    note.write_text("The same line again and again.\n" * 20_000, encoding="utf-8")
    assert run(state, "add", "project:docs", "big.md", str(note)) == 0
    assert run(state, "stats") == 0 and "all overhead counted" in capsys.readouterr().out
    assert run(state, "forget", "project:docs", "big.md", "--yes") == 0
    capsys.readouterr()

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


# ---------------------------------------------------------------- what forgetting can't reach


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _store_and_recall(tmp_path: Path) -> tuple[Path, list[str]]:
    """Two recorded runs that store and read project:docs launch.md, and one that uses no memory."""
    from .test_memory_tools import NOTE, call
    from .test_memory_tools import run as agent_run

    turns: list[list[dict[str, object]]] = [
        [call("memory_store", scope="project:docs", name="launch.md", content=NOTE)],
        [
            call("memory_search", query="budget"),
            call("memory_read", scope="project:docs", name="launch.md"),
        ],
        [],
    ]
    ids = []
    for t in turns:
        result, _ = agent_run(tmp_path, t, record=True)
        assert result.status == "succeeded"
        ids.append(result.run_id)
    return tmp_path / "state", ids


def test_forget_says_what_was_removed_for_a_small_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / ".orbis"
    note = tmp_path / "n.md"
    note.write_bytes(b"The launch budget is 42 thousand.\n")  # 34 bytes: kept inside its own record
    assert run(state, "add", "project:docs", "n.md", str(note)) == 0
    note.write_bytes(b"The launch budget is 43.\n")  # 25 bytes
    assert run(state, "add", "project:docs", "n.md", str(note)) == 0
    capsys.readouterr()
    assert run(state, "forget", "project:docs", "n.md", "--yes") == 0
    out = capsys.readouterr().out
    assert "forgot project:docs n.md version(s) 1, 2: 59 bytes of content removed" in out
    assert "0 piece(s)" not in out and "(0 bytes)" not in out
    assert b"launch budget" not in (state / "memory.db").read_bytes()


def test_forget_says_when_pieces_stay_because_another_item_uses_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import random

    state = tmp_path / ".orbis"
    blob = tmp_path / "blob.bin"
    blob.write_bytes(random.Random(7).randbytes(40_000))
    assert run(state, "add", "project:docs", "a", str(blob)) == 0
    assert run(state, "add", "project:docs", "b", str(blob)) == 0
    capsys.readouterr()
    assert run(state, "forget", "project:docs", "a", "--yes") == 0
    out = capsys.readouterr().out
    assert "bytes of content removed" not in out  # b still holds every piece
    assert "40,000 bytes of content" in out and "other items still use" in out
    assert run(state, "forget", "project:docs", "b", "--yes") == 0
    assert "40,000 bytes of content removed" in capsys.readouterr().out


def test_forget_lists_the_runs_that_stored_or_read_the_item_and_keeps_their_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state, (stored, read, neither) = _store_and_recall(tmp_path)
    recordings = [state / "runs" / r / "recording.jsonl" for r in (stored, read)]
    before = [p.read_bytes() for p in recordings]
    assert all(b"42 thousand" in b for b in before)  # the copies this warning is about
    capsys.readouterr()
    assert run(state, "forget", "project:docs", "launch.md", "--yes") == 0
    out = capsys.readouterr().out
    assert "does not reach" in out and "orbis.db" in out and "backups" in out
    lines = [ln.split() for ln in out.splitlines()]
    assert [ln[1:3] for ln in lines if stored in ln] == [["stored", "it"]]
    assert [ln[1:3] for ln in lines if read in ln] == [["read", "it"]]
    assert neither not in out
    assert [p.read_bytes() for p in recordings] == before  # nothing in runs/ is deleted or changed


def test_the_forget_question_warns_about_copies_before_the_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from orbis.memory.store import MemoryStore

    state, _ids = _store_and_recall(tmp_path)
    question = _Terminal()
    monkeypatch.setattr(sys, "stdin", _Terminal("n\n"))
    monkeypatch.setattr(sys, "stderr", question)
    assert run(state, "forget", "project:docs", "launch.md") == 1
    asked = question.getvalue()
    assert "can't be undone" in asked and "2 run(s)" in asked and "runs" in asked and "orbis.db" in asked
    with MemoryStore(state / "memory.db") as s:
        assert s.info("project:docs", "launch.md").version == 1  # still there


def test_forget_still_works_when_the_run_history_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / ".orbis"
    note = tmp_path / "n.md"
    note.write_bytes(b"a note\n")
    assert run(state, "add", "project:docs", "n.md", str(note)) == 0
    assert run(state, "add", "project:docs", "m.md", str(note)) == 0
    assert run(state, "forget", "project:docs", "n.md", "--yes") == 0
    assert not (state / "orbis.db").exists()  # looking for runs never creates a run history
    (state / "orbis.db").write_bytes(b"this is not a database" * 100)
    capsys.readouterr()
    assert run(state, "forget", "project:docs", "m.md", "--yes") == 0
    out = capsys.readouterr().out
    assert "could not be read" in out and "forgot project:docs m.md" in out


def test_runs_are_matched_by_scope_name_and_version(tmp_path: Path) -> None:
    from orbis.memory.usage import runs_that_used

    from .test_memory_tools import call
    from .test_memory_tools import run as agent_run

    turns = [
        call("memory_store", scope="private", name="a.md", content="first"),
        call("memory_store", scope="project:docs", name="a.md", content="other scope"),
        call("memory_store", scope="private", name="a.md", content="second"),
        call("memory_read", scope="private", name="a.md", version=1),
        call("memory_read", scope="private", name="missing.md"),
    ]
    result, _ = agent_run(tmp_path, turns)
    state = tmp_path / "state"
    [use] = runs_that_used(state, "private:test-agent", "a.md", [1])
    assert (use.run_id, use.stored, use.read) == (result.run_id, True, True)
    [use] = runs_that_used(state, "private:test-agent", "a.md", [2])
    assert (use.stored, use.read) == (True, False)
    assert runs_that_used(state, "private:someone-else", "a.md", [1]) == []
    assert runs_that_used(state, "private:test-agent", "missing.md", [1]) == []
    assert len(runs_that_used(state, "project:docs", "a.md", [1])) == 1


def test_a_damaged_memory_file_is_never_read_wrong_and_never_ends_in_a_python_error(tmp_path: Path) -> None:
    note, out = tmp_path / "note.txt", tmp_path / "out"
    for number in range(4):
        note.write_text(f"note {number} " + "lamp clock chair " * (number * 40), encoding="utf-8")
        assert run(tmp_path, "add", "project:x", f"n{number}", str(note)) == 0
    db, rng = tmp_path / "memory.db", random.Random(1)
    good, noticed = db.read_bytes(), 0
    for _ in range(40):
        damaged = bytearray(good)
        for _ in range(30):
            damaged[rng.randrange(len(good))] = rng.randrange(256)
        db.write_bytes(damaged)
        for command in (["verify"], ["list", "project:x"], ["search", "lamp", "--scope", "project:x"]):
            noticed += run(tmp_path, *command) != 0
        out.unlink(missing_ok=True)
        if run(tmp_path, "get", "project:x", "n3", "--out", str(out)) == 0:
            assert out.read_bytes() == note.read_bytes()
    assert noticed > 20


@pytest.mark.parametrize("column", ["source", "created_at"])
def test_an_unreadable_date_or_origin_is_noticed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], column: str
) -> None:
    note = tmp_path / "note.txt"
    note.write_text("a note", encoding="utf-8")
    assert run(tmp_path, "add", "project:x", "n", str(note)) == 0
    with contextlib.closing(sqlite3.connect(tmp_path / "memory.db")) as db, db:
        db.execute(f"UPDATE items SET {column} = 'x'")
    for command in (["verify"], ["list", "project:x"]):
        assert run(tmp_path, *command) == 1
        printed = capsys.readouterr()
        assert "damaged" in printed.out + printed.err
