"""M3 step 2: the memory store (orbis.memory.store) and the secret check (orbis.memory.guard)."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from orbis.contracts import MemorySettings
from orbis.errors import (
    MemoryCorruption,
    MemoryNotFound,
    MemoryQuotaExceeded,
    MemoryStoreError,
    SecretRefused,
)
from orbis.memory import codec
from orbis.memory import store as store_module
from orbis.memory.chunker import ChunkerParams
from orbis.memory.guard import find_secrets
from orbis.memory.store import (
    ITEM_ROW_BYTES,
    ITEM_TERMS_ROW_BYTES,
    PACK_ROW_BYTES,
    PIECE_REF_BYTES,
    PIECE_ROW_BYTES,
    POSTING_ROW_BYTES,
    SOURCE_ROW_BYTES,
    TERM_ROW_BYTES,
    UNIT_ROW_BYTES,
    MemoryStore,
)

from .fake_keys import FAKE_KEYS

SOURCE = {"by": "owner", "via": "test"}
SMALL = ChunkerParams(min_size=256, avg_size=1024, max_size=4096)


def pseudo_random(size: int, label: bytes = b"store") -> bytes:
    blocks = (hashlib.sha256(label + i.to_bytes(8, "big")).digest() for i in range((size + 31) // 32))
    return b"".join(blocks)[:size]


def text(size: int, label: str = "t") -> bytes:
    line = f"{label}: the agent read the policy, wrote the report and the verifier checked it.\n".encode()
    return (line * (size // len(line) + 1))[:size]


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    with MemoryStore(tmp_path / "memory.db", chunker=SMALL) as s:
        yield s  # type: ignore[misc]


def raw_db(store: MemoryStore) -> sqlite3.Connection:
    return sqlite3.connect(store.path, isolation_level=None)


# ------------------------------------------------------------------------------- exact rebuild


@pytest.mark.parametrize("size", [0, 1, 255, 256, 4096, 50_000, 300_001])
def test_items_rebuild_exactly(store: MemoryStore, size: int) -> None:
    for i, data in enumerate((pseudo_random(size), text(size))):
        result = store.add("project:docs", f"item-{i}", data, source=SOURCE)
        assert not result.already_stored
        assert result.item.size == size and result.item.sha256 == hashlib.sha256(data).hexdigest()
        assert store.read("project:docs", f"item-{i}") == data


def test_compressible_pieces_are_compressed_and_random_ones_kept_raw(store: MemoryStore) -> None:
    store.add("project:docs", "text", text(100_000), source=SOURCE)
    store.add("project:docs", "random", pseudo_random(100_000), source=SOURCE)
    with raw_db(store) as db:
        codecs = {row[0]: row[1] for row in db.execute("SELECT codec, COUNT(*) FROM chunks GROUP BY codec")}
        assert set(codecs) == {0, 1}  # raw and zstd
        assert db.execute("SELECT COUNT(*) FROM chunks WHERE stored_len > raw_len").fetchone()[0] == 0


def test_data_survives_closing_and_reopening(tmp_path: Path) -> None:
    data = text(20_000)
    with MemoryStore(tmp_path / "m.db") as s:
        s.add("private:writer", "notes/plan.md", data, source=SOURCE)
    with MemoryStore(tmp_path / "m.db") as s:
        assert s.read("private:writer", "notes/plan.md") == data


def test_byte_ranges_read_exactly(store: MemoryStore) -> None:
    data = pseudo_random(60_000)
    store.add("project:docs", "big", data, source=SOURCE)
    for start, length in [(0, 10), (0, 60_000), (1000, 5000), (59_990, 100), (60_000, 5), (12_345, 0)]:
        assert store.read_range("project:docs", "big", start, length) == data[start : start + length]
    with pytest.raises(MemoryStoreError, match="negative"):
        store.read_range("project:docs", "big", -1, 5)


# ------------------------------------------------------------------------------ versions, dedup


def test_same_content_twice_is_one_version_and_changes_make_new_versions(store: MemoryStore) -> None:
    first = store.add("project:docs", "note", b"version one\n" * 50, source=SOURCE)
    again = store.add("project:docs", "note", b"version one\n" * 50, source={"by": "someone else"})
    assert again.already_stored and again.item.version == first.item.version == 1
    assert again.item.source == SOURCE  # the stored version is unchanged
    second = store.add("project:docs", "note", b"version two\n" * 50, source=SOURCE)
    assert second.item.version == 2
    assert store.read("project:docs", "note") == b"version two\n" * 50
    assert store.read("project:docs", "note", version=1) == b"version one\n" * 50
    [listed] = store.list_items("project:docs")
    assert (listed.name, listed.version, listed.versions) == ("note", 2, 2)


def test_repeated_content_is_stored_once_within_a_scope(store: MemoryStore) -> None:
    data = pseudo_random(40_000)
    first = store.add("project:docs", "a", data, source=SOURCE)
    second = store.add("project:docs", "b", data, source=SOURCE)
    assert first.new_pieces > 0 and second.new_pieces == 0 and second.new_stored_bytes == 0
    edited = data[:20_000] + b"a small insertion" + data[20_000:]
    third = store.add("project:docs", "c", edited, source=SOURCE)
    assert 0 < third.new_pieces <= 3
    assert store.read("project:docs", "c") == edited


def test_a_piece_repeated_inside_one_item_is_counted_each_time(store: MemoryStore) -> None:
    data = bytes(20_000)  # all zeros: the same maximum-size piece several times
    store.add("project:docs", "zeros", data, source=SOURCE)
    assert store.verify().ok
    store.forget("project:docs", "zeros")
    with raw_db(store) as db:
        assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0


# ------------------------------------------------------------------------------ scope isolation


def test_scopes_are_separate_including_dedup(store: MemoryStore) -> None:
    data = pseudo_random(30_000)
    a = store.add("project:alpha", "shared", data, source=SOURCE)
    b = store.add("project:beta", "shared", data, source=SOURCE)
    assert a.new_pieces == b.new_pieces > 0  # stored twice: no dedup across scopes (T41)
    assert [i.name for i in store.list_items("project:alpha")] == ["shared"]
    store.add("project:alpha", "only-alpha", b"alpha", source=SOURCE)
    assert [i.name for i in store.list_items("project:beta")] == ["shared"]
    stats = {s.scope: s for s in store.stats().scopes}
    assert stats["project:alpha"].pieces > stats["project:beta"].pieces - 1


def test_a_missing_item_looks_the_same_whether_or_not_its_scope_exists(store: MemoryStore) -> None:
    store.add("project:alpha", "secret-plan", b"hello", source=SOURCE)
    with pytest.raises(MemoryNotFound) as in_existing:
        store.read("project:alpha", "nothing-here")
    with pytest.raises(MemoryNotFound) as in_missing:
        store.read("project:never-used", "nothing-here")
    assert str(in_existing.value).replace("alpha", "X") == str(in_missing.value).replace("never-used", "X")
    with pytest.raises(MemoryNotFound):
        store.read("project:beta", "secret-plan")
    assert store.list_items("project:never-used") == []


@pytest.mark.parametrize("scope", ["private", "project", "collective:x", "project:Docs", "project:", "x:y"])
def test_bad_scope_names_are_refused(store: MemoryStore, scope: str) -> None:
    with pytest.raises(MemoryStoreError, match="invalid memory scope"):
        store.add(scope, "a", b"x", source=SOURCE)


@pytest.mark.parametrize("name", ["", "/abs", "a//b", "dir/", "../up", "with space", "a" * 201, ".hidden"])
def test_bad_item_names_are_refused(store: MemoryStore, name: str) -> None:
    with pytest.raises(MemoryStoreError, match="invalid item name"):
        store.add("project:docs", name, b"x", source=SOURCE)


# ------------------------------------------------------------------------------ damage is caught


def test_a_flipped_byte_in_a_stored_piece_fails_the_read(store: MemoryStore) -> None:
    store.add("project:docs", "random", pseudo_random(10_000), source=SOURCE)  # pieces stored raw
    store.add("project:docs", "text", text(10_000), source=SOURCE)  # pieces stored compressed
    store.add("project:docs", "small", pseudo_random(300, b"s"), source=SOURCE)  # kept inside its record
    store.add("project:docs", "small-text", text(300, "s"), source=SOURCE)  # inside its record, compressed
    with raw_db(store) as db:
        for pack_id, data in db.execute("SELECT id, data FROM packs").fetchall():
            damaged = bytearray(data)
            damaged[len(damaged) // 2] ^= 0x01
            db.execute("UPDATE packs SET data = ? WHERE id = ?", (bytes(damaged), pack_id))
        for item_id, data in db.execute(
            "SELECT id, inline_data FROM items WHERE inline_codec IS NOT NULL"
        ).fetchall():
            damaged = bytearray(data)
            damaged[len(damaged) // 2] ^= 0x01
            db.execute("UPDATE items SET inline_data = ? WHERE id = ?", (bytes(damaged), item_id))
        assert db.execute("SELECT COUNT(*) FROM items WHERE inline_codec IS NOT NULL").fetchone()[0] == 2
    for name in ("random", "text", "small", "small-text"):
        with pytest.raises(MemoryCorruption):
            store.read("project:docs", name)
    report = store.verify()
    assert not report.ok and report.items_checked == 4
    assert len([p for p in report.problems if "piece" in p]) >= 2


def test_a_decompression_bomb_is_refused(store: MemoryStore) -> None:
    store.add("project:docs", "note", text(2000), source=SOURCE)  # kept inside its record
    store.add("project:docs", "long", text(20_000), source=SOURCE)  # in pieces, in a pack
    bomb = codec.compress(bytes(50_000_000))
    with raw_db(store) as db:
        db.execute("UPDATE items SET inline_data = ?, inline_codec = 1 WHERE name = 'note'", (bomb,))
        pack_id = db.execute("SELECT pack_id FROM chunks ORDER BY id LIMIT 1").fetchone()[0]
        db.execute("UPDATE packs SET data = ? WHERE id = ?", (bomb, pack_id))
        db.execute(
            "UPDATE chunks SET pack_offset = 0, stored_len = ?, codec = 1 WHERE pack_id = ?",
            (len(bomb), pack_id),
        )
    for name in ("note", "long"):
        with pytest.raises(MemoryCorruption, match="more than its recorded"):
            store.read("project:docs", name)


def test_wrong_lengths_unknown_codecs_and_bad_reference_counts_are_reported(store: MemoryStore) -> None:
    store.add("project:docs", "a", pseudo_random(6000, b"a"), source=SOURCE)  # over INLINE_MAX: in pieces
    store.add("project:docs", "b", text(6000, "b"), source=SOURCE)
    store.add("project:docs", "c", pseudo_random(6000, b"c"), source=SOURCE)

    def pieces_of(name: str) -> str:
        return (
            f"SELECT chunk_id FROM item_chunks WHERE item_id = (SELECT id FROM items WHERE name = '{name}')"
        )

    with raw_db(store) as db:
        db.execute(f"UPDATE chunks SET raw_len = raw_len + 1 WHERE id IN ({pieces_of('a')})")
        db.execute(f"UPDATE chunks SET codec = 7 WHERE id IN ({pieces_of('b')})")
        db.execute(f"UPDATE chunks SET refcount = refcount + 5 WHERE id IN ({pieces_of('c')})")
        db.execute("UPDATE items SET sha256 = zeroblob(32) WHERE name = 'c'")
    report = store.verify()
    problems = "\n".join(report.problems)
    assert "not its recorded" in problems  # a
    assert "unknown codec" in problems  # b
    assert "reference count" in problems  # c's pieces
    assert "'c' version 1: " in problems and "SHA-256" in problems  # c as a whole
    assert report.items_checked == 3


def test_an_item_pointing_at_another_scopes_piece_is_caught(store: MemoryStore) -> None:
    store.add("project:alpha", "a", pseudo_random(6000, b"a"), source=SOURCE)
    store.add("project:beta", "b", pseudo_random(6000, b"b"), source=SOURCE)
    with raw_db(store) as db:
        beta_chunk = db.execute(
            "SELECT c.id FROM chunks c JOIN scopes s ON s.id = c.scope_id WHERE s.name = 'project:beta'"
        ).fetchone()[0]
        db.execute(
            "UPDATE item_chunks SET chunk_id = ? WHERE item_id = (SELECT id FROM items WHERE name = 'a')",
            (beta_chunk,),
        )
    with pytest.raises(MemoryCorruption):
        store.read("project:alpha", "a")


# ------------------------------------------------------------------------------ forget


def test_forget_removes_the_bytes_from_the_database_file(store: MemoryStore) -> None:
    unique = pseudo_random(20_000, b"forget-me")  # random, so stored raw: its bytes are findable in the file
    keep = pseudo_random(20_000, b"keep-me")
    store.add("project:docs", "forget-me", unique, source=SOURCE)
    store.add("project:docs", "keep-me", keep, source=SOURCE)
    file_bytes = store.path.read_bytes()
    assert unique[5000:5064] in file_bytes and keep[5000:5064] in file_bytes
    result = store.forget("project:docs", "forget-me")
    assert result.versions == [1] and result.pieces_deleted > 0 and result.bytes_freed >= 20_000
    file_bytes = store.path.read_bytes()
    assert unique[5000:5064] not in file_bytes  # gone from the file, not just unlinked
    assert keep[5000:5064] in file_bytes
    assert store.read("project:docs", "keep-me") == keep
    assert not list(store.path.parent.glob("memory.db-*"))  # no journal or write-ahead log left behind
    with pytest.raises(MemoryNotFound):
        store.read("project:docs", "forget-me")


def test_forget_keeps_pieces_another_item_still_uses(store: MemoryStore) -> None:
    data = pseudo_random(30_000)
    store.add("project:docs", "a", data, source=SOURCE)
    store.add("project:docs", "b", data + b"tail", source=SOURCE)
    store.forget("project:docs", "a")
    assert store.read("project:docs", "b") == data + b"tail"
    assert store.verify().ok


def test_forget_one_version_or_all(store: MemoryStore) -> None:
    for i in range(3):
        store.add("project:docs", "note", f"version {i}\n".encode() * 100, source=SOURCE)
    assert store.forget("project:docs", "note", version=2).versions == [2]
    assert [v for v in (1, 3) if store.info("project:docs", "note", v)] == [1, 3]
    assert store.forget("project:docs", "note").versions == [1, 3]
    assert store.scopes() == []  # an emptied scope leaves nothing behind, not even its name
    with pytest.raises(MemoryNotFound):
        store.forget("project:docs", "note")


# ------------------------------------------------------------------------------ limits


def test_an_item_over_the_size_limit_is_refused(tmp_path: Path) -> None:
    settings = MemorySettings(max_item_bytes=1000, max_scope_bytes=10_000)
    with MemoryStore(tmp_path / "m.db", settings) as s:
        with pytest.raises(MemoryQuotaExceeded, match="limit per item"):
            s.add("project:docs", "big", b"x" * 1001, source=SOURCE)
        assert s.scopes() == []


def test_the_scope_limit_holds_and_a_refused_store_leaves_nothing(tmp_path: Path) -> None:
    settings = MemorySettings(max_item_bytes=30_000, max_scope_bytes=50_000)
    with MemoryStore(tmp_path / "m.db", settings, chunker=SMALL) as s:
        s.add("project:docs", "one", pseudo_random(30_000, b"1"), source=SOURCE)
        before = s.stats()
        with pytest.raises(MemoryQuotaExceeded, match="limit per scope"):
            s.add("project:docs", "two", pseudo_random(30_000, b"2"), source=SOURCE)
        after = s.stats()
        assert after.scopes == before.scopes  # rolled back completely
        s.add("project:other", "two", pseudo_random(30_000, b"2"), source=SOURCE)  # other scopes unaffected
        assert s.verify().ok


# ------------------------------------------------------------------------------ secrets (T44)


@pytest.mark.parametrize("kind", sorted(FAKE_KEYS))
def test_common_key_shapes_are_refused_without_repeating_the_key(store: MemoryStore, kind: str) -> None:
    key = FAKE_KEYS[kind]
    data = f"notes from the run\nconfig: token = {key}\nmore notes\n".encode()
    assert kind in find_secrets(data)
    with pytest.raises(SecretRefused) as refused:
        store.add("project:docs", "leaky", data, source=SOURCE)
    assert kind in str(refused.value) and key not in str(refused.value)
    assert store.scopes() == []  # nothing was written


def test_named_secret_values_are_refused(store: MemoryStore) -> None:
    named = {"MY_SERVICE_TOKEN": "correct-horse-battery-staple"}
    with pytest.raises(SecretRefused, match="the value of MY_SERVICE_TOKEN") as refused:
        store.add(
            "project:docs",
            "leaky",
            b"password is correct-horse-battery-staple",
            source=SOURCE,
            named_secrets=named,
        )
    assert "correct-horse" not in str(refused.value)
    store.add(
        "project:docs", "fine", b"short values are ignored: abc", source=SOURCE, named_secrets={"X": "abc"}
    )


@pytest.mark.parametrize(
    "harmless",
    [
        b"use sk-learn for this",  # too short after the prefix
        b"the ghp_ prefix marks GitHub tokens",
        b"AKIA is how AWS key IDs start",
        b"-----BEGIN PUBLIC KEY-----",
        b"skeleton key, ask the task-runner",
    ],
)
def test_ordinary_text_about_keys_is_not_refused(store: MemoryStore, harmless: bytes) -> None:
    assert find_secrets(harmless) == []
    store.add("project:docs", "fine", harmless, source=SOURCE)


# ------------------------------------------------------------------------------ format and stats


def test_a_newer_store_format_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    MemoryStore(path).close()
    with sqlite3.connect(path) as db:
        db.execute("UPDATE meta SET value = '99' WHERE key = 'format'")
    with pytest.raises(MemoryStoreError, match="format 99"):
        MemoryStore(path)


def test_stats_add_up(store: MemoryStore) -> None:
    store.add("project:docs", "a", text(50_000), source=SOURCE)
    store.add("project:docs", "a", text(50_000) + b"!", source=SOURCE)
    store.add("private:writer", "b", pseudo_random(10_000), source=SOURCE)
    stats = store.stats()
    docs = next(s for s in stats.scopes if s.scope == "project:docs")
    assert (docs.names, docs.versions, docs.logical_bytes) == (1, 2, 100_001)
    assert docs.stored_bytes < docs.unique_bytes < docs.logical_bytes
    assert stats.file_bytes == store.path.stat().st_size
    assert stats.logical_bytes == 110_001 and stats.savings is not None


def test_item_info_carries_provenance(store: MemoryStore) -> None:
    source = {"by": "agent:writer", "run_id": "20261222-000000-abcdef", "via": "memory_store"}
    store.add("private:writer", "notes/today.md", b"hello", source=source)
    info = store.info("private:writer", "notes/today.md")
    assert info.source == source and info.created_at.endswith("+00:00") and info.pieces == 1


# --------------------------------------------- the scope limit counts everything that grows (fix 2)


def test_many_names_with_the_same_content_still_hit_the_scope_limit(tmp_path: Path) -> None:
    """Identical content deduplicates to one piece, but every name, its provenance and its manifest rows
    still take space, so they count against max_scope_bytes."""
    settings = MemorySettings(max_item_bytes=1000, max_scope_bytes=20_000)
    with MemoryStore(tmp_path / "m.db", settings) as s:
        stored = 0
        with pytest.raises(MemoryQuotaExceeded, match="limit per scope"):
            for i in range(10_000):
                s.add("project:docs", f"copies/copy-{i:05d}", b"the same short note", source=SOURCE)
                stored += 1
        assert 0 < stored < 200  # stopped long before 10,000 names
        assert s.path.stat().st_size < 200_000  # the file stays in proportion to the limit
        assert s.verify().ok


def test_alternating_versions_of_one_name_still_hit_the_scope_limit(tmp_path: Path) -> None:
    settings = MemorySettings(max_item_bytes=1000, max_scope_bytes=20_000)
    with MemoryStore(tmp_path / "m.db", settings) as s:
        with pytest.raises(MemoryQuotaExceeded, match="limit per scope"):
            for i in range(10_000):
                s.add("project:docs", "flip", b"A" if i % 2 else b"B", source=SOURCE)
        assert s.info("project:docs", "flip").version < 200


def test_the_number_of_versions_per_scope_is_capped(tmp_path: Path) -> None:
    settings = MemorySettings(max_scope_items=5)
    with MemoryStore(tmp_path / "m.db", settings) as s:
        for i in range(5):
            s.add("project:docs", f"n{i}", f"note {i}".encode(), source=SOURCE)
        with pytest.raises(MemoryQuotaExceeded, match="5 stored versions"):
            s.add("project:docs", "n5", b"note 5", source=SOURCE)
        assert s.add("project:docs", "n0", b"note 0", source=SOURCE).already_stored  # no new version: fine
        s.add("project:other", "n5", b"note 5", source=SOURCE)  # other scopes have their own count
        s.forget("project:docs", "n0")
        s.add("project:docs", "n5", b"note 5", source=SOURCE)  # forgetting frees room


def test_counted_bytes_go_down_on_forget_and_verify_checks_them(store: MemoryStore) -> None:
    store.add("project:docs", "a", text(5000), source=SOURCE)
    counted_one = next(s for s in store.stats().scopes).counted_bytes
    store.add("project:docs", "b", text(5000), source=SOURCE)
    counted_two = next(s for s in store.stats().scopes).counted_bytes
    assert counted_two > counted_one  # the second name counts although its pieces were already there
    store.forget("project:docs", "b")
    assert next(s for s in store.stats().scopes).counted_bytes == counted_one
    with raw_db(store) as db:
        db.execute("UPDATE scopes SET used_bytes = used_bytes + 7")
    assert any("counted" in p for p in store.verify().problems)


# ------------------------------------------------- names and provenance are checked too (fix 3)


@pytest.mark.parametrize("kind", ["a GitHub token", "an AWS access key ID", "a Hugging Face token"])
def test_a_key_in_the_item_name_is_refused(store: MemoryStore, kind: str) -> None:
    key = FAKE_KEYS[kind]
    with pytest.raises(SecretRefused, match="the item name contains") as refused:
        store.add("project:docs", f"notes/{key}", b"harmless content", source=SOURCE)
    assert kind in str(refused.value) and key not in str(refused.value)
    assert store.scopes() == []


@pytest.mark.parametrize("kind", ["a GitHub token", "a Slack token", "an Anthropic API key"])
def test_a_key_in_the_source_is_refused(store: MemoryStore, kind: str) -> None:
    key = FAKE_KEYS[kind]
    with pytest.raises(SecretRefused, match="the source information contains") as refused:
        store.add("project:docs", "note", b"harmless content", source={"by": "owner", "file": f"cfg {key}"})
    assert key not in str(refused.value)
    assert store.scopes() == []


def test_a_named_secret_in_the_name_or_source_is_refused(store: MemoryStore) -> None:
    named = {"MY_TOKEN": "plainsecretvalue42"}
    with pytest.raises(SecretRefused, match="item name"):
        store.add("project:docs", "plainsecretvalue42", b"x", source=SOURCE, named_secrets=named)
    with pytest.raises(SecretRefused, match="source"):
        store.add("project:docs", "n", b"x", source={"note": "plainsecretvalue42"}, named_secrets=named)
    assert store.scopes() == []


# ------------------------------------- benchmark variants: fixed pieces, no compression, dictionaries


def notes(count: int, label: str = "n") -> list[bytes]:
    """Short notes that share vocabulary, the case a dictionary is meant for."""
    words = b"agent policy verifier budget trace scope memory piece manifest harness approval".split()
    out = []
    for i in range(count):
        digest = hashlib.sha256(f"{label}{i}".encode()).digest()
        out.append(b" ".join(words[b % len(words)] for b in digest * 6) + f" note {i}\n".encode())
    return out


def test_fixed_size_pieces_rebuild_exactly_and_shift_after_an_insertion(tmp_path: Path) -> None:
    from orbis.memory.chunker import FixedParams

    with MemoryStore(tmp_path / "m.db", chunker=FixedParams(1024)) as s:
        data = text(10_000)
        assert s.add("project:docs", "a", data, source=SOURCE).item.pieces == 10
        assert s.read("project:docs", "a") == data
        inserted = s.add("project:docs", "a", b"!" + data, source=SOURCE)
        assert inserted.new_pieces == 10  # every piece moved by one byte, so nothing deduplicates
        with raw_db(s) as db:
            chunker = db.execute(
                "SELECT s.text FROM items i JOIN settings s ON s.id = i.settings_id LIMIT 1"
            ).fetchone()[0]
        assert '"algorithm":"fixed-v1"' in chunker and s.verify().ok


def test_without_compression_pieces_are_stored_raw(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", chunker=SMALL, level=None) as s:
        data = text(20_000)
        s.add("project:docs", "a", data, source=SOURCE)
        assert s.read("project:docs", "a") == data
        scope = s.stats().scopes[0]
        assert scope.stored_bytes == scope.unique_bytes  # deduplicated, not compressed
        with raw_db(s) as db:
            assert {r[0] for r in db.execute("SELECT codec FROM chunks")} == {0}


@pytest.mark.parametrize("level", [0, 23, -1, True, 2.5])
def test_bad_zstd_levels_are_refused(tmp_path: Path, level: object) -> None:
    with pytest.raises(MemoryStoreError, match="zstd level"):
        MemoryStore(tmp_path / "m.db", level=level)  # type: ignore[arg-type]


def test_a_trained_dictionary_compresses_later_pieces_and_counts(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    with MemoryStore(path, chunker=SMALL, use_dictionary=True) as s:
        for i, note in enumerate(notes(200)):
            s.add("project:docs", f"early-{i}", note, source=SOURCE)
        counted_before = s.stats().scopes[0].counted_bytes
        dict_row = s.train_dictionary("project:docs", 4096)
        scope = s.stats().scopes[0]
        assert 0 < scope.dictionary_bytes <= 4096
        # The dictionary and its list of sources (every piece and small item it learned from) both count.
        assert (
            scope.counted_bytes == counted_before + scope.dictionary_bytes + SOURCE_ROW_BYTES * scope.pieces
        )
        later = notes(50, "later")
        for i, note in enumerate(later):
            s.add("project:docs", f"later-{i}", note, source=SOURCE)
        with raw_db(s) as db:
            used = {r[0] for r in db.execute("SELECT dict_id FROM chunks WHERE dict_id IS NOT NULL")}
            used |= {r[0] for r in db.execute("SELECT inline_dict FROM items WHERE inline_dict IS NOT NULL")}
        assert used == {dict_row}
        assert all(s.read("project:docs", f"later-{i}") == n for i, n in enumerate(later))
        assert s.verify().ok
    # The same notes without the dictionary take more room.
    with MemoryStore(tmp_path / "plain.db", chunker=SMALL) as plain:
        for i, note in enumerate(later):
            plain.add("project:docs", f"later-{i}", note, source=SOURCE)
        plain_bytes = plain.stats().scopes[0].stored_bytes
    with MemoryStore(path) as s, raw_db(s) as db:
        with_dict = db.execute(
            "SELECT (SELECT COALESCE(SUM(stored_len), 0) FROM chunks WHERE dict_id IS NOT NULL) + "
            "(SELECT COALESCE(SUM(LENGTH(inline_data)), 0) FROM items WHERE inline_dict IS NOT NULL)"
        ).fetchone()[0]
    assert with_dict < plain_bytes


def test_a_dictionary_belongs_to_one_scope(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", chunker=SMALL, use_dictionary=True) as s:
        for i, note in enumerate(notes(200)):
            s.add("project:docs", f"n-{i}", note, source=SOURCE)
        s.train_dictionary("project:docs", 4096)
        s.add("private:writer", "n", notes(1, "other")[0], source=SOURCE)
        with raw_db(s) as db:
            other = db.execute(
                "SELECT c.dict_id FROM chunks c JOIN scopes sc ON sc.id = c.scope_id "
                "WHERE sc.name = 'private:writer'"
            ).fetchall()
        assert other and all(row == (None,) for row in other)


def test_dictionary_training_is_refused_without_enough_data_or_room(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", chunker=SMALL) as s:
        with pytest.raises(MemoryStoreError, match="holds nothing"):
            s.train_dictionary("project:docs", 4096)
        s.add("project:docs", "one", b"tiny", source=SOURCE)
        with pytest.raises(MemoryStoreError, match="enough data"):
            s.train_dictionary("project:docs", 4096)
        with pytest.raises(MemoryStoreError, match="dictionary size"):
            s.train_dictionary("project:docs", 10)
    with MemoryStore(tmp_path / "q.db", chunker=SMALL) as s:
        for i, note in enumerate(notes(100)):
            s.add("project:docs", f"n-{i}", note, source=SOURCE)
        counted = s.stats().scopes[0].counted_bytes
    tight = MemorySettings(max_scope_bytes=counted + 2_000, max_item_bytes=10_000)
    with MemoryStore(tmp_path / "q.db", tight, chunker=SMALL) as s:
        with pytest.raises(MemoryQuotaExceeded, match="dictionary"):
            s.train_dictionary("project:docs", 16_384)
        assert s.stats().scopes[0].dictionary_bytes == 0


def test_a_damaged_dictionary_makes_reads_fail_and_forget_removes_it(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", chunker=SMALL, use_dictionary=True) as s:
        for i, note in enumerate(notes(200)):
            s.add("project:docs", f"n-{i}", note, source=SOURCE)
        s.train_dictionary("project:docs", 4096)
        s.add("project:docs", "late", notes(1, "late")[0], source=SOURCE)
        with raw_db(s) as db:
            db.execute("UPDATE dictionaries SET data = CAST(zeroblob(LENGTH(data)) AS BLOB)")
        with pytest.raises(MemoryCorruption, match="dictionary"):
            s.read("project:docs", "late")
        assert not s.verify().ok
        for name in [i.name for i in s.list_items("project:docs")]:
            s.forget("project:docs", name)
        with raw_db(s) as db:
            assert db.execute("SELECT COUNT(*) FROM dictionaries").fetchone()[0] == 0


# ------------------------------------------------------- format 2: packs, small items in their record


def packs_and_inline(store: MemoryStore) -> tuple[int, int]:
    with raw_db(store) as db:
        packs = db.execute("SELECT COUNT(*) FROM packs").fetchone()[0]
        inline = db.execute("SELECT COUNT(*) FROM items WHERE inline_data IS NOT NULL").fetchone()[0]
    return packs, inline


def test_a_small_item_is_kept_in_its_record_and_a_large_one_in_one_pack(store: MemoryStore) -> None:
    store.add("project:docs", "small", text(300), source=SOURCE)
    assert packs_and_inline(store) == (0, 1)
    store.add("project:docs", "large", pseudo_random(30_000), source=SOURCE)  # many pieces, one pack
    assert packs_and_inline(store) == (1, 1)
    assert store.read("project:docs", "small") == text(300)
    assert store.read_range("project:docs", "small", 10, 20) == text(300)[10:30]
    assert store.verify().ok


def test_a_format_1_file_is_refused_and_left_untouched(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO meta VALUES ('format', '1')")
        db.execute("CREATE TABLE chunks (id INTEGER PRIMARY KEY, data BLOB)")
    before = path.read_bytes()
    with pytest.raises(MemoryStoreError, match=r"format 1.*not converted"):
        MemoryStore(path)
    assert path.read_bytes() == before


def test_pieces_whose_fingerprints_share_the_first_8_bytes_stay_separate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The piece index holds only the first 8 bytes of each SHA-256; the full hash decides a match.
    Two real SHA-256s that share 8 bytes cannot be found on demand, so every piece is given the same
    8 bytes here: the worst case, where every lookup finds every other piece of the scope."""
    first, second = pseudo_random(40_000, b"first"), pseudo_random(40_000, b"second")
    items = {"first": first, "second": second, "first-again": first + b"one more line\n"}

    def stored(path: Path) -> tuple[int, int]:
        with MemoryStore(path, chunker=SMALL) as s:
            for name, data in items.items():
                s.add("project:docs", name, data, source=SOURCE)
            assert all(s.read("project:docs", name) == data for name, data in items.items())
            assert s.verify().ok
            scope = s.stats().scopes[0]
            with raw_db(s) as db:
                prefixes = {r[0] for r in db.execute("SELECT prefix FROM chunks")}
            return scope.pieces, len(prefixes)

    normal_pieces, normal_prefixes = stored(tmp_path / "normal.db")
    monkeypatch.setattr(store_module, "_prefix", lambda digest: 0)
    clash_pieces, clash_prefixes = stored(tmp_path / "clash.db")
    assert normal_prefixes == normal_pieces > 1 and clash_prefixes == 1
    # The same pieces are stored: nothing wrongly merged, and the repeated content still deduplicated.
    assert clash_pieces == normal_pieces


CRASH_SCRIPT = """
import os, sys
from orbis.memory.chunker import ChunkerParams
from orbis.memory.store import MemoryStore

def crash(self, pack_id, data):
    os._exit(3)  # the pieces' new places are written; the pack's new bytes are not

MemoryStore._write_pack_data = crash
store = MemoryStore(sys.argv[1], chunker=ChunkerParams(min_size=256, avg_size=1024, max_size=4096))
store.forget("project:docs", "a")
"""


def test_a_crash_while_forget_rewrites_a_pack_loses_nothing(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    shared, unique = pseudo_random(30_000, b"shared"), pseudo_random(30_000, b"unique")
    with MemoryStore(path, chunker=SMALL) as s:
        s.add("project:docs", "a", shared + unique, source=SOURCE)  # one pack holds every piece
        s.add("project:docs", "b", shared, source=SOURCE)  # reuses most of that pack's pieces
        assert packs_and_inline(s)[0] <= 2
        counted = s.stats().scopes[0].counted_bytes
    src = Path(store_module.__file__).parents[2]
    env = {**os.environ, "PYTHONPATH": str(src)}
    done = subprocess.run(
        [sys.executable, "-c", CRASH_SCRIPT, str(path)], env=env, capture_output=True, check=False
    )
    assert done.returncode == 3, done.stderr  # it really stopped inside the rewrite
    with MemoryStore(path, chunker=SMALL) as s:  # opening rolls the unfinished forget back
        assert s.verify().ok
        assert s.read("project:docs", "a") == shared + unique
        assert s.read("project:docs", "b") == shared
        assert s.stats().scopes[0].counted_bytes == counted
        s.forget("project:docs", "a")  # and forget can simply be run again
        assert s.read("project:docs", "b") == shared
        assert s.verify().ok
    file_bytes = path.read_bytes()
    assert unique[10_000:10_064] not in file_bytes and shared[10_000:10_064] in file_bytes


def test_forgotten_bytes_are_gone_from_a_pack_that_still_holds_live_pieces(store: MemoryStore) -> None:
    shared = pseudo_random(30_000, b"shared")
    old_tail, new_tail = pseudo_random(20_000, b"old-tail"), pseudo_random(20_000, b"new-tail")
    store.add("project:docs", "report", shared + old_tail, source=SOURCE)  # version 1: one pack
    store.add("project:docs", "report", shared + new_tail, source=SOURCE)  # version 2 reuses its pieces
    with raw_db(store) as db:
        first_pack, first_len = db.execute("SELECT id, LENGTH(data) FROM packs ORDER BY id").fetchone()
    assert old_tail[5000:5064] in store.path.read_bytes()
    store.forget("project:docs", "report", version=1)
    with raw_db(store) as db:
        rewritten = db.execute("SELECT LENGTH(data) FROM packs WHERE id = ?", (first_pack,)).fetchone()
    assert rewritten is not None and rewritten[0] < first_len  # kept, without the dead pieces
    file_bytes = store.path.read_bytes()
    for at in range(0, 19_936, 2_000):  # nothing of the forgotten tail is left anywhere in the file
        assert old_tail[at : at + 64] not in file_bytes
    assert shared[5000:5064] in file_bytes and new_tail[5000:5064] in file_bytes
    assert store.read("project:docs", "report") == shared + new_tail
    assert store.verify().ok


def test_forgotten_bytes_are_gone_from_items_kept_in_their_record(tmp_path: Path) -> None:
    # Shipped piece settings: nothing under 512 bytes is ever cut, so each of these is one piece.
    gone, kept = pseudo_random(500, b"gone"), pseudo_random(480, b"kept")
    first, second = pseudo_random(450, b"v1"), pseudo_random(450, b"v2")
    with MemoryStore(tmp_path / "memory.db") as store:
        store.add("project:docs", "gone", gone, source=SOURCE)
        store.add("project:docs", "kept", kept, source=SOURCE)
        store.add("project:docs", "versions", first, source=SOURCE)
        store.add("project:docs", "versions", second, source=SOURCE)
        assert packs_and_inline(store) == (0, 4)
        assert gone[100:164] in store.path.read_bytes()
        store.forget("project:docs", "gone")
        store.forget("project:docs", "versions", version=1)
        file_bytes = store.path.read_bytes()
        assert gone[:64] not in file_bytes and gone[-64:] not in file_bytes
        assert first[:64] not in file_bytes and first[-64:] not in file_bytes
        assert second[100:164] in file_bytes and kept[100:164] in file_bytes
        assert store.read("project:docs", "kept") == kept
        assert store.read("project:docs", "versions") == second
        assert not list(store.path.parent.glob("memory.db-*"))


def independent_count(store: MemoryStore, scope: str) -> int:
    """Count a scope's bytes from the raw tables, by the documented costs, without the store's code
    (pieces, packs, items, dictionaries and their sources, and the search index)."""
    with raw_db(store) as db:
        scope_id = db.execute("SELECT id FROM scopes WHERE name = ?", (scope,)).fetchone()[0]
        pieces, stored = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(stored_len), 0) FROM chunks WHERE scope_id = ?", (scope_id,)
        ).fetchone()
        packs, pack_bytes = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM packs WHERE scope_id = ?", (scope_id,)
        ).fetchone()
        assert pack_bytes == stored  # every byte of every pack belongs to a counted piece
        items = 0
        for name, source, refs, inline in db.execute(
            "SELECT name, source, (SELECT COUNT(*) FROM item_chunks WHERE item_id = items.id), "
            "COALESCE(LENGTH(inline_data), 0) FROM items WHERE scope_id = ?",
            (scope_id,),
        ):
            items += ITEM_ROW_BYTES + 2 * len(name.encode()) + len(source.encode())
            items += PIECE_REF_BYTES * refs + inline
        dictionaries = db.execute(
            "SELECT COALESCE(SUM(LENGTH(data)), 0) FROM dictionaries WHERE scope_id = ?", (scope_id,)
        ).fetchone()[0]
        sources = db.execute(
            "SELECT COUNT(*) FROM dictionary_sources s JOIN dictionaries d ON d.id = s.dict_id "
            "WHERE d.scope_id = ?",
            (scope_id,),
        ).fetchone()[0]
        index = sum(
            TERM_ROW_BYTES + 2 * len(t.encode())
            for (t,) in db.execute("SELECT term FROM terms WHERE scope_id = ?", (scope_id,))
        )
        units = db.execute(
            "SELECT COUNT(*) FROM units u JOIN items i ON i.id = u.item_id WHERE i.scope_id = ?", (scope_id,)
        ).fetchone()[0]
        for table, row_bytes in (("postings", POSTING_ROW_BYTES), ("item_terms", ITEM_TERMS_ROW_BYTES)):
            rows, data = db.execute(
                f"SELECT COUNT(*), COALESCE(SUM(LENGTH(x.data)), 0) FROM {table} x "
                "JOIN items i ON i.id = x.item_id WHERE i.scope_id = ?",
                (scope_id,),
            ).fetchone()
            index += row_bytes * rows + data
        index += UNIT_ROW_BYTES * units
    return (
        index
        + stored
        + PIECE_ROW_BYTES * pieces
        + PACK_ROW_BYTES * packs
        + items
        + dictionaries
        + SOURCE_ROW_BYTES * sources
    )


def test_the_scope_limit_counts_packs_small_items_and_dictionaries(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", chunker=SMALL, use_dictionary=True) as s:

        def check() -> None:
            assert s.stats().scopes[0].counted_bytes == independent_count(s, "project:docs")

        for i, note in enumerate(notes(150)):
            s.add("project:docs", f"note-{i}", note, source=SOURCE)  # kept in their records
        check()
        s.add("project:docs", "big", pseudo_random(40_000) + text(20_000), source=SOURCE)  # a pack
        check()
        s.train_dictionary("project:docs", 4096)  # the dictionary and its source list
        check()
        s.add("project:docs", "big", pseudo_random(40_000) + text(25_000), source=SOURCE)
        s.add("project:docs", "late", notes(1, "late")[0], source=SOURCE)  # uses the dictionary
        check()
        s.forget("project:docs", "big", version=1)  # rewrites a pack
        check()
        s.forget("project:docs", "note-0")  # retires the dictionary
        check()
        assert s.stats().scopes[0].dictionary_bytes == 0
        assert s.verify().ok


def test_small_items_hit_the_scope_limit_by_what_they_really_take(tmp_path: Path) -> None:
    settings = MemorySettings(max_item_bytes=1000, max_scope_bytes=20_000)
    with MemoryStore(tmp_path / "m.db", settings) as s:
        stored = 0
        with pytest.raises(MemoryQuotaExceeded):
            for i in range(1000):
                s.add("project:docs", f"n-{i}", pseudo_random(300, str(i).encode()), source=SOURCE)
                stored += 1
        counted = s.stats().scopes[0].counted_bytes
        assert counted <= 20_000 and counted == independent_count(s, "project:docs")
        # Each 300-byte note counts its bytes plus its record, so fewer than 20_000 / 300 fit.
        assert 20 < stored < 20_000 // (300 + ITEM_ROW_BYTES) + 1


def test_forget_retires_a_dictionary_trained_from_the_forgotten_content(tmp_path: Path) -> None:
    with MemoryStore(tmp_path / "m.db", chunker=SMALL, use_dictionary=True) as s:
        for i, note in enumerate(notes(200)):
            s.add("project:docs", f"n-{i}", note, source=SOURCE)
        s.train_dictionary("project:docs", 4096)
        later = notes(20, "later")
        for i, note in enumerate(later):
            s.add("project:docs", f"later-{i}", note, source=SOURCE)
        with raw_db(s) as db:
            dictionary = db.execute("SELECT data FROM dictionaries").fetchone()[0]
        result = s.forget("project:docs", "n-7")
        assert result.dictionaries_retired == 1
        with raw_db(s) as db:
            assert db.execute("SELECT COUNT(*) FROM dictionaries").fetchone()[0] == 0
            assert db.execute("SELECT COUNT(*) FROM dictionary_sources").fetchone()[0] == 0
            assert db.execute("SELECT COUNT(*) FROM items WHERE inline_dict IS NOT NULL").fetchone()[0] == 0
            assert db.execute("SELECT COUNT(*) FROM chunks WHERE dict_id IS NOT NULL").fetchone()[0] == 0
        assert dictionary[-256:] not in s.path.read_bytes()
        assert all(s.read("project:docs", f"later-{i}") == n for i, n in enumerate(later))
        assert s.verify().ok
