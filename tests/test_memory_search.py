"""M3 step 4: keyword search in the memory store (orbis.memory.index, MemoryStore.search) and
`orbis memory search`. Most tests run twice: a small scope searched by reading its text, and the same scope
with a stored index (index_above=0)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from orbis.cli import main
from orbis.errors import MemoryCorruption, MemoryStoreError
from orbis.memory import index
from orbis.memory.store import MemoryStore, SearchHit

SOURCE = {"by": "owner", "via": "test"}

GUIDE = b"""# Guide

## Install

Download the installer and run it. The installer asks where to put the files.

## Resume

If a run stops, resume it from the last finished step. Nothing is done twice.

## Budget

Each run has a spending budget. The harness stops the run when the budget is used up.
"""

MODES = {"reading": index.INDEX_ABOVE_BYTES, "stored index": 0}


@pytest.fixture(params=list(MODES))
def store(request: pytest.FixtureRequest, tmp_path: Path) -> MemoryStore:
    with MemoryStore(tmp_path / "memory.db", index_above=MODES[request.param]) as s:
        yield s  # type: ignore[misc]


def unit_text(store: MemoryStore, hit: SearchHit) -> bytes:
    return store.read_range(hit.scope, hit.name, hit.start, hit.end - hit.start, hit.version)


def test_search_finds_the_unit_and_points_at_its_exact_bytes(store: MemoryStore) -> None:
    store.add("project:docs", "guide.md", GUIDE, source=SOURCE)
    [first, *_] = store.search(["project:docs"], "how do I resume a stopped run?")
    assert (first.scope, first.name, first.version) == ("project:docs", "guide.md", 1)
    assert unit_text(store, first).startswith(b"## Resume")
    assert GUIDE[first.start : first.end] == unit_text(store, first)
    assert store.search(["project:docs"], "the of and") == []  # only common words: nothing to look for
    assert store.search(["project:docs"], "kangaroo") == []
    assert store.verify().ok


def test_rare_words_count_more_than_common_ones(store: MemoryStore) -> None:
    store.add("project:docs", "guide.md", GUIDE, source=SOURCE)
    [best, *_] = store.search(["project:docs"], "run installer")
    assert unit_text(store, best).startswith(b"## Install")
    counted = store.search(["project:docs"], "run installer", ranking="count")
    assert best.start in {h.start for h in counted}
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
    assert store.verify().ok


def test_binary_items_are_stored_but_not_searched(store: MemoryStore) -> None:
    store.add("project:docs", "blob.bin", bytes(range(256)) * 10, source=SOURCE)
    assert store.stats().scopes[0].index_bytes == 0
    assert store.search(["project:docs"], "anything") == []
    assert store.verify().ok


def test_search_rows_count_against_the_scope_limit(store: MemoryStore, tmp_path: Path) -> None:
    store.add("project:docs", "guide.md", GUIDE, source=SOURCE)
    with_index = store.stats().scopes[0]
    with MemoryStore(tmp_path / "without.db", index_text=False) as s:
        s.add("project:docs", "guide.md", GUIDE, source=SOURCE)
        without = s.stats().scopes[0]
    assert with_index.index_bytes > 0 and without.index_bytes == 0
    assert with_index.counted_bytes == without.counted_bytes + with_index.index_bytes
    assert store.verify().ok  # verify recounts, including the search rows


def notes(count: int, label: str = "n") -> list[bytes]:
    words = [
        "agent",
        "policy",
        "verifier",
        "budget",
        "trace",
        "scope",
        "memory",
        "piece",
        "manifest",
        "harness",
        "approval",
    ]
    out = []
    for i in range(count):
        body = " ".join(words[(i * 7 + k * 3) % len(words)] for k in range(12))
        out.append(f"{body} {label}{i} unique{label}{i}\n".encode())
    return out


def test_reading_and_the_stored_index_rank_exactly_the_same(tmp_path: Path) -> None:
    queries = ["agent budget", "verifier policy trace", "unique n17 scope", "harness approval memory piece"]
    results = []
    for above in MODES.values():
        with MemoryStore(tmp_path / f"m{above}.db", index_above=above) as s:
            for i, note in enumerate(notes(60)):
                s.add("project:docs", f"n{i}.txt", note, source=SOURCE)
            s.add("project:docs", "guide.md", GUIDE, source=SOURCE)
            assert s.stats().scopes[0].search_indexed == (above == 0)
            results.append(
                [
                    [(h.name, h.start, h.end, round(h.score, 9)) for h in s.search(["project:docs"], q, 20)]
                    for q in queries
                ]
            )
    assert results[0] == results[1]


def test_a_scope_gets_a_stored_index_above_the_line_and_drops_it_below(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", index_above=3000) as s:  # drops it again below 1,500 bytes of text
        for i, note in enumerate(notes(40)):
            s.add("project:docs", f"n{i}.txt", note, source=SOURCE)
        scope = s.stats().scopes[0]
        assert scope.search_indexed and scope.units == 40
        assert b"uniquen7" in s.path.read_bytes()
        assert s.verify().ok
        for i in range(39, 2, -1):
            s.forget("project:docs", f"n{i}.txt")
        assert s.verify().ok
        scope = s.stats().scopes[0]
        assert not scope.search_indexed and scope.units == 0
        with sqlite3.connect(s.path) as db:
            assert db.execute("SELECT COUNT(*) FROM index_blocks").fetchone()[0] == 0
        assert [h.name for h in s.search(["project:docs"], "uniquen1")] == ["n1.txt"]


def test_a_forgotten_items_words_are_gone_from_the_file(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", index_above=0) as s:
        s.add("project:docs", "keep.md", b"common words stay here\n", source=SOURCE)
        s.add("project:docs", "gone.md", b"common words and quixotically\n", source=SOURCE)
        with sqlite3.connect(s.path) as db:
            assert (
                db.execute("SELECT COUNT(*) FROM index_blocks WHERE term = 'quixotically'").fetchone()[0] == 1
            )
        s.forget("project:docs", "gone.md")
        assert b"quixotically" not in s.path.read_bytes()
        assert s.search(["project:docs"], "quixotically") == []
        assert [h.name for h in s.search(["project:docs"], "common")] == ["keep.md"]
        assert s.verify().ok


def test_a_common_word_grows_into_several_blocks_one_note_at_a_time(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", index_above=0) as s:
        for i in range(150):  # "shared" in two paragraphs of every note: six bytes an entry
            s.add("project:docs", f"n{i}.md", f"shared word {i}\n\nshared again\n".encode(), source=SOURCE)
        with sqlite3.connect(s.path) as db:
            blocks = db.execute("SELECT df FROM index_blocks WHERE term = 'shared'").fetchall()
        assert len(blocks) > 1 and sum(df for (df,) in blocks) == 300
        assert s.verify().ok
        s.forget("project:docs", "n70.md")
        s.add("project:docs", "n3.md", b"no longer about that\n", source=SOURCE)
        assert s.verify().ok
        names = {h.name for h in s.search(["project:docs"], "shared", limit=1000)}
        assert len(names) == 148 and "n70.md" not in names and "n3.md" not in names


def test_verify_reports_a_damaged_index(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", index_above=0) as s:
        s.add("project:docs", "guide.md", GUIDE, source=SOURCE)
        s.add("project:docs", "other.md", b"installer notes\n", source=SOURCE)
        assert s.verify().ok
        with sqlite3.connect(s.path) as db:
            db.execute("UPDATE index_blocks SET df = df + 1 WHERE term = 'installer'")
        assert any("damaged" in p for p in s.verify().problems)
        with sqlite3.connect(s.path) as db:
            db.execute("UPDATE index_blocks SET df = df - 1, data = X'81' WHERE term = 'installer'")
        assert any("damaged" in p for p in s.verify().problems)
        with sqlite3.connect(s.path) as db:
            db.execute("DELETE FROM index_blocks WHERE term = 'installer'")
        assert any("wrong for 1 words" in p for p in s.verify().problems)
    with MemoryStore(tmp_path / "r.db") as s:  # searched by reading: the item list must still be right
        s.add("project:docs", "guide.md", GUIDE, source=SOURCE)
        with sqlite3.connect(s.path) as db:
            db.execute("DELETE FROM index_items")
        assert any("latest text items" in p for p in s.verify().problems)


def test_packed_lists_round_trip_and_long_lists_split_into_blocks() -> None:
    assert index.unpack(index.pack([0, 1, 127, 128, 300, 70_000])) == [0, 1, 127, 128, 300, 70_000]
    with pytest.raises(MemoryCorruption):
        index.unpack(b"\x81")
    entries = [(item, [(0, 1)] if item % 2 else [(0, 2), (4, 1)]) for item in range(1, 4000, 3)]
    rows = index.encode_blocks(entries)
    assert len(rows) > 1 and all(len(d) <= index.BLOCK_BYTES for _, _, d in rows)
    decoded = [e for first, _df, data in rows for e in index.decode_block(first, data)]
    assert decoded == entries
    assert sum(df for _, df, _ in rows) == sum(len(p) for _, p in entries)


# ------------------------------------------------------------------- files made before this index


def make_step4_file(path: Path) -> None:
    """A store as step 4's first index left it: the old tables, and no 'search_index' mark."""
    with MemoryStore(path) as s:
        s.add("project:docs", "guide.md", GUIDE, source=SOURCE)
        s.add("project:docs", "note.md", b"first version about kangaroos\n", source=SOURCE)
        s.add("project:docs", "note.md", b"second version about wombats\n", source=SOURCE)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM meta WHERE key = 'search_index'")
        db.execute("DELETE FROM index_items")
        db.execute("DELETE FROM index_scopes")
        db.execute("CREATE TABLE terms (id INTEGER PRIMARY KEY, scope_id INTEGER, term TEXT, df INTEGER)")
        db.execute("INSERT INTO terms (scope_id, term, df) VALUES (1, 'wombats', 1)")
        db.execute("CREATE TABLE item_terms (item_id INTEGER PRIMARY KEY, data BLOB)")
        db.execute("CREATE TABLE units (item_id INTEGER, seq INTEGER, PRIMARY KEY (item_id, seq))")
        db.execute("CREATE TABLE postings (term_id INTEGER, item_id INTEGER, data BLOB)")


def test_a_file_with_the_first_index_is_upgraded_without_touching_items(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    make_step4_file(path)
    with MemoryStore(path) as s:
        tables = {r[0] for r in s._conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert not tables & {"terms", "item_terms", "units", "postings"}
        assert s.read("project:docs", "note.md", 1) == b"first version about kangaroos\n"
        assert [h.name for h in s.search(["project:docs"], "wombats")] == ["note.md"]
        assert s.search(["project:docs"], "kangaroos") == []  # only latest versions are searchable
        assert s.verify().ok  # including the recounted scope limit
    with MemoryStore(path) as s:  # once upgraded, opening again changes nothing
        assert s.verify().ok


def test_an_upgrade_that_meets_a_damaged_item_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    make_step4_file(path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE items SET inline_data = zeroblob(LENGTH(inline_data)) WHERE name = 'guide.md'")
    with pytest.raises(MemoryStoreError, match="Nothing was changed"):
        MemoryStore(path)
    with sqlite3.connect(path) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"terms", "item_terms"} <= tables  # still the old layout
        assert db.execute("SELECT value FROM meta WHERE key = 'search_index'").fetchone() is None
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 3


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
