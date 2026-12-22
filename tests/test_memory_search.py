"""M3 step 4: keyword search in the memory store (MemoryStore.search) and `orbis memory search`."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from orbis.cli import main
from orbis.errors import MemoryStoreError
from orbis.memory.store import MemoryStore

SOURCE = {"by": "owner", "via": "test"}

GUIDE = b"""# Guide

## Install

Download the installer and run it. The installer asks where to put the files.

## Resume

If a run stops, resume it from the last finished step. Nothing is done twice.

## Budget

Each run has a spending budget. The harness stops the run when the budget is used up.
"""


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    with MemoryStore(tmp_path / "memory.db") as s:
        yield s  # type: ignore[misc]


def unit_text(store: MemoryStore, hit) -> bytes:  # type: ignore[no-untyped-def]
    return store.read_range(hit.scope, hit.name, hit.start, hit.end - hit.start, hit.version)


def test_search_finds_the_unit_and_points_at_its_exact_bytes(store: MemoryStore) -> None:
    store.add("project:docs", "guide.md", GUIDE, source=SOURCE)
    [first, *_] = store.search(["project:docs"], "how do I resume a stopped run?")
    assert (first.scope, first.name, first.version) == ("project:docs", "guide.md", 1)
    assert unit_text(store, first).startswith(b"## Resume")
    assert GUIDE[first.start : first.end] == unit_text(store, first)
    assert store.search(["project:docs"], "the of and") == []  # only common words: nothing to look for
    assert store.search(["project:docs"], "kangaroo") == []


def test_rare_words_count_more_than_common_ones(store: MemoryStore) -> None:
    store.add("project:docs", "guide.md", GUIDE, source=SOURCE)
    # "run" is in three sections, "installer" in one: BM25 puts the installer section first, a plain count
    # of matching words may not.
    [best, *_] = store.search(["project:docs"], "run installer")
    assert unit_text(store, best).startswith(b"## Install")
    counted = store.search(["project:docs"], "run installer", ranking="count")
    assert {h.start for h in counted} >= {best.start}
    with pytest.raises(MemoryStoreError, match="ranking"):
        store.search(["project:docs"], "run", ranking="magic")


def test_only_the_latest_version_is_searched_and_forget_brings_back_the_previous(store: MemoryStore) -> None:
    store.add("project:docs", "note.md", b"The secret word is aardvark.\n", source=SOURCE)
    store.add("project:docs", "note.md", b"The secret word is zebra.\n", source=SOURCE)
    assert store.search(["project:docs"], "aardvark") == []
    [hit] = store.search(["project:docs"], "zebra")
    assert hit.version == 2
    store.forget("project:docs", "note.md", version=2)
    [hit] = store.search(["project:docs"], "aardvark")
    assert hit.version == 1
    assert store.search(["project:docs"], "zebra") == []
    assert store.verify().ok


def test_scopes_are_searched_separately(store: MemoryStore) -> None:
    store.add("project:docs", "a.md", b"apples and pears\n", source=SOURCE)
    store.add("private:writer", "b.md", b"apples and plums\n", source=SOURCE)
    assert {h.scope for h in store.search(["project:docs"], "apples")} == {"project:docs"}
    assert {h.scope for h in store.search(["private:writer"], "plums")} == {"private:writer"}
    assert store.search(["project:docs"], "plums") == []
    assert store.search(["project:nothing-here"], "apples") == []  # same answer as an empty scope
    both = store.search(["project:docs", "private:writer"], "apples")
    assert {h.scope for h in both} == {"project:docs", "private:writer"}


def test_a_forgotten_items_words_are_gone_from_the_file(store: MemoryStore) -> None:
    store.add("project:docs", "keep.md", b"common words stay here\n", source=SOURCE)
    store.add("project:docs", "gone.md", b"common words and quixotically\n", source=SOURCE)
    assert b"quixotically" in store.path.read_bytes()  # (also in the stored text itself, kept raw)
    store.forget("project:docs", "gone.md")
    assert b"quixotically" not in store.path.read_bytes()
    assert store.search(["project:docs"], "quixotically") == []
    assert [h.name for h in store.search(["project:docs"], "common")] == ["keep.md"]
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT COUNT(*) FROM terms WHERE term = 'quixotically'").fetchone()[0] == 0


def test_binary_items_are_stored_but_not_indexed(store: MemoryStore) -> None:
    store.add("project:docs", "blob.bin", bytes(range(256)) * 10, source=SOURCE)
    assert store.stats().scopes[0].units == 0
    assert store.verify().ok


def test_the_index_counts_against_the_scope_limit(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "with.db") as s:
        s.add("project:docs", "guide.md", GUIDE, source=SOURCE)
        with_index = s.stats().scopes[0]
    with MemoryStore(tmp_path / "without.db", index_text=False) as s:
        s.add("project:docs", "guide.md", GUIDE, source=SOURCE)
        without = s.stats().scopes[0]
        assert s.search(["project:docs"], "resume") == []
    assert with_index.index_bytes > 0 and without.index_bytes == 0
    assert with_index.counted_bytes == without.counted_bytes + with_index.index_bytes


def test_verify_reports_a_damaged_index(store: MemoryStore) -> None:
    store.add("project:docs", "guide.md", GUIDE, source=SOURCE)
    assert store.verify().ok
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE terms SET df = df + 1 WHERE term = 'installer'")
    assert any("wrong number of units" in p for p in store.verify().problems)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE terms SET df = df - 1 WHERE term = 'installer'")
        db.execute("UPDATE units SET end_offset = 999999 WHERE seq = 0")
    assert any("outside its item" in p for p in store.verify().problems)


def test_the_search_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = tmp_path / ".orbis"
    guide = tmp_path / "guide.md"
    guide.write_bytes(GUIDE)
    assert main(["--state-dir", str(state), "memory", "add", "project:docs", "guide.md", str(guide)]) == 0
    capsys.readouterr()
    args = ["--state-dir", str(state), "memory", "search", "budget", "--scope", "project:docs"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "project:docs guide.md v1" in out and "## Budget" in out
    assert main([*args, "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["first_line"] == "## Budget"
    assert main(["--state-dir", str(state), "memory", "search", "kangaroo", "--scope", "project:docs"]) == 0
    assert "no matches" in capsys.readouterr().out


def test_packed_lists_round_trip_and_damage_is_caught(store: MemoryStore) -> None:
    from orbis.errors import MemoryCorruption
    from orbis.memory.store import _pack_gaps, _pack_postings, _unpack_gaps, _unpack_postings

    pairs = [(0, 1), (3, 200), (130, 2), (100_000, 70_000)]
    assert _unpack_postings(_pack_postings(pairs)) == pairs
    assert _unpack_gaps(_pack_gaps([1, 2, 300, 70_000])) == [1, 2, 300, 70_000]
    with pytest.raises(MemoryCorruption):
        _unpack_postings(b"\x81")  # cut short
    store.add("project:docs", "guide.md", GUIDE, source=SOURCE)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE postings SET data = X'81' WHERE term_id = (SELECT MIN(term_id) FROM postings)")
    problems = store.verify().problems
    assert any("search index: 1 entries" in p for p in problems)
