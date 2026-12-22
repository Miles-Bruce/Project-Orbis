"""The memory store's keyword search (M3 step 4, redone in the index round of 2026-12-23).

Only the latest version of each text item is searchable. Units come from ``orbis.memory.units``; ranking
is BM25 (k1 1.2, b 0.75) or a plain word count, the same in both of the two ways a scope can be searched:

- **Small scopes keep no stored index.** Search reads every latest text item of the scope, splits it into
  units and ranks them there and then. Each such item has a row in ``index_items`` with no data, so the
  store knows which items are text without reading them. A scan of about 0.4 MB of notes took about 100 ms
  on the laptop the benchmark ran on.
- **A scope whose latest text passes ``INDEX_ABOVE_BYTES`` (512 KiB) gets a stored index**, built then and
  kept up to date: ``index_blocks`` holds, for each word, rows of up to ``BLOCK_BYTES`` listing the items
  and units that contain it, packed as small numbers (one row covers many items, so a short note costs a
  few bytes per word, not a row per word); ``index_items`` holds each item's units, packed. A scope whose
  latest text falls below ``INDEX_BELOW_BYTES`` (256 KiB) drops its stored index again, so it doesn't flip
  back and forth at the line.

Forgetting an item takes its words out of the blocks (the item is read once more to find them); a word no
other item uses is deleted. The index belongs to one scope, its rows are counted against the scope limit
(``cost``), and ``verify`` rebuilds what the index should hold from the items themselves and compares.
"""

from __future__ import annotations

import bisect
import math
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from ..errors import MemoryCorruption
from .units import split_units, terms

INDEX_ABOVE_BYTES = 512 * 1024  # build a stored index when a scope's latest text passes this
INDEX_BELOW_BYTES = 256 * 1024  # drop it when the latest text falls below this
BLOCK_BYTES = 768  # packed entries per block row: under SQLite's in-page limit (about 1,000 bytes)
BM25_K1 = 1.2
BM25_B = 0.75
RANKINGS = ("bm25", "count")  # "count": the naive baseline the search benchmark compares against

# Counted bytes (what the scope limit sees), like the store's other *_BYTES constants.
INDEX_SCOPE_ROW_BYTES = 32
INDEX_ITEM_ROW_BYTES = 12  # plus the packed units, if any
BLOCK_ROW_BYTES = 16  # plus the word and the packed entries

SCHEMA = """
CREATE TABLE IF NOT EXISTS index_scopes (
    scope_id INTEGER PRIMARY KEY REFERENCES scopes(id),
    text_bytes INTEGER NOT NULL,  -- size of the latest version of every text item
    indexed INTEGER NOT NULL,  -- 1: words are kept in index_blocks; 0: search reads the text
    units INTEGER NOT NULL,  -- indexed scopes only: units and words, for BM25
    words INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS index_items (
    item_id INTEGER PRIMARY KEY REFERENCES items(id),  -- the latest version of a text item
    data BLOB  -- indexed scopes: its units as (start gap, length, words) numbers; otherwise NULL
);
CREATE TABLE IF NOT EXISTS index_blocks (
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    term TEXT NOT NULL,
    first_item INTEGER NOT NULL,
    df INTEGER NOT NULL,  -- units in this block that hold the word
    data BLOB NOT NULL,  -- per item: (item gap, flag) then its (unit gap, count) pairs, as numbers
    PRIMARY KEY (scope_id, term, first_item)
) WITHOUT ROWID;
"""

STEP4_TABLES = ("postings", "item_terms", "units", "terms")  # the first index's tables, dropped on upgrade

Reader = Callable[[int], tuple[str, bytes]]  # item id -> (name, exact bytes), checked by SHA-256
Pairs = list[tuple[int, int]]  # (unit number in the item, how often the word occurs in it)


# ------------------------------------------------------------------------------------ packing


def pack(numbers: Iterable[int]) -> bytes:
    """Non-negative numbers as LEB128 varints (7 bits a byte)."""
    out = bytearray()
    for n in numbers:
        if n < 0:
            raise ValueError("pack takes non-negative numbers")
        while n >= 0x80:
            out.append((n & 0x7F) | 0x80)
            n >>= 7
        out.append(n)
    return bytes(out)


def unpack(data: bytes) -> list[int]:
    if not data or max(data) < 0x80:  # every number below 128: one byte each (common in small blocks)
        return list(data)
    out, n, shift = [], 0, 0
    for byte in data:
        n |= (byte & 0x7F) << shift
        if byte & 0x80:
            shift += 7
        else:
            out.append(n)
            n, shift = 0, 0
    if shift:
        raise MemoryCorruption("a packed list in the search index is cut short")
    return out


def _entry(gap: int, pairs: Pairs) -> list[int]:
    if pairs == [(0, 1)]:  # the usual case for a short note: one unit, the word once
        return [gap << 1 | 1]
    flat, last = [gap << 1, len(pairs)], 0
    for seq, tf in pairs:
        flat += [seq - last, tf]
        last = seq
    return flat


def encode_blocks(entries: Sequence[tuple[int, Pairs]]) -> list[tuple[int, int, bytes]]:
    """(first item, df, data) rows for a word's entries, in item order, each at most BLOCK_BYTES."""
    rows: list[tuple[int, int, bytes]] = []
    first, prev, data, df = 0, 0, bytearray(), 0
    for item, pairs in entries:
        if data:
            piece = pack(_entry(item - prev, pairs))
            if len(data) + len(piece) > BLOCK_BYTES:
                rows.append((first, df, bytes(data)))
                data, df = bytearray(), 0
        if not data:
            first, piece = item, pack(_entry(0, pairs))
        data += piece
        df += len(pairs)
        prev = item
    if data:
        rows.append((first, df, bytes(data)))
    return rows


def decode_block(first: int, data: bytes) -> list[tuple[int, Pairs]]:
    nums, at, item, out = unpack(data), 0, first, []
    try:
        while at < len(nums):
            head = nums[at]
            at += 1
            item += head >> 1
            if head & 1:
                out.append((item, [(0, 1)]))
                continue
            count, seq, pairs = nums[at], 0, []
            at += 1
            for _ in range(count):
                seq += nums[at]
                pairs.append((seq, nums[at + 1]))
                at += 2
            if not pairs:
                raise IndexError
            out.append((item, pairs))
    except IndexError:
        raise MemoryCorruption("a block of the search index does not decode") from None
    return out


@dataclass(frozen=True)
class Unit:
    seq: int
    start: int
    end: int
    words: int
    counts: Counter[str]


def analyze(name: str, data: bytes) -> list[Unit]:
    """The searchable units of an item (none if it isn't text or holds no words)."""
    out: list[Unit] = []
    for unit in split_units(name, data):
        counts = Counter(terms(unit.index_text()))
        if counts:
            out.append(Unit(len(out), unit.start, unit.end, sum(counts.values()), counts))
    return out


def pack_units(units: Sequence[Unit]) -> bytes:
    flat, last = [], 0
    for u in units:
        flat += [u.start - last, u.end - u.start, u.words]
        last = u.end
    return pack(flat)


def unpack_units(data: bytes) -> list[tuple[int, int, int]]:
    """(start, end, words) for each unit."""
    nums = unpack(data)
    if len(nums) % 3:
        raise MemoryCorruption("the units of an item in the search index do not decode")
    out, last = [], 0
    for i in range(0, len(nums), 3):
        start = last + nums[i]
        last = start + nums[i + 1]
        out.append((start, last, nums[i + 2]))
    return out


def _per_term(item_id: int, units: Sequence[Unit]) -> dict[str, Pairs]:
    found: dict[str, Pairs] = {}
    for u in units:
        for term, tf in u.counts.items():
            found.setdefault(term, []).append((u.seq, tf))
    return found


def _block_cost(term: str, data: bytes) -> int:
    return BLOCK_ROW_BYTES + len(term.encode("utf-8")) + len(data)


# ------------------------------------------------------------------------------------- state


def _state(conn: sqlite3.Connection, scope_id: int) -> tuple[int, int, int, int] | None:
    row = conn.execute(
        "SELECT text_bytes, indexed, units, words FROM index_scopes WHERE scope_id = ?", (scope_id,)
    ).fetchone()
    return None if row is None else (int(row[0]), int(row[1]), int(row[2]), int(row[3]))


def is_indexed(conn: sqlite3.Connection, scope_id: int) -> bool:
    state = _state(conn, scope_id)
    return bool(state and state[1])


def _latest_text_items(conn: sqlite3.Connection, scope_id: int) -> list[tuple[int, bytes | None]]:
    return [
        (int(r[0]), None if r[1] is None else bytes(r[1]))
        for r in conn.execute(
            "SELECT x.item_id, x.data FROM items i JOIN index_items x ON x.item_id = i.id "
            "WHERE i.scope_id = ? ORDER BY x.item_id",
            (scope_id,),
        )
    ]


# ------------------------------------------------------------------------------------- blocks


def _replace(
    conn: sqlite3.Connection,
    scope_id: int,
    term: str,
    old: list[tuple[int, bytes]],
    entries: list[tuple[int, Pairs]],
) -> int:
    for first, _data in old:
        conn.execute(
            "DELETE FROM index_blocks WHERE scope_id = ? AND term = ? AND first_item = ?",
            (scope_id, term, first),
        )
    new = encode_blocks(entries)
    conn.executemany(
        "INSERT INTO index_blocks (scope_id, term, first_item, df, data) VALUES (?, ?, ?, ?, ?)",
        [(scope_id, term, first, df, data) for first, df, data in new],
    )
    return sum(_block_cost(term, d) for _, _, d in new) - sum(_block_cost(term, d) for _, d in old)


def _block_for(conn: sqlite3.Connection, scope_id: int, term: str, item_id: int) -> tuple[int, bytes] | None:
    row = conn.execute(
        "SELECT first_item, data FROM index_blocks WHERE scope_id = ? AND term = ? AND first_item <= ? "
        "ORDER BY first_item DESC LIMIT 1",
        (scope_id, term, item_id),
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT first_item, data FROM index_blocks WHERE scope_id = ? AND term = ? "
            "ORDER BY first_item LIMIT 1",
            (scope_id, term),
        ).fetchone()
    return None if row is None else (int(row[0]), bytes(row[1]))


def _insert(conn: sqlite3.Connection, scope_id: int, term: str, item_id: int, pairs: Pairs) -> int:
    block = _block_for(conn, scope_id, term, item_id)
    if block is None:
        return _replace(conn, scope_id, term, [], [(item_id, pairs)])
    first, data = block
    last = _last_item(first, data)
    if item_id > last:  # the usual case: new items get the highest ids, so the entry goes on the end
        piece = pack(_entry(item_id - last, pairs))
        if len(data) + len(piece) <= BLOCK_BYTES:
            conn.execute(
                "UPDATE index_blocks SET df = df + ?, data = ? WHERE scope_id = ? AND term = ? AND "
                "first_item = ?",
                (len(pairs), data + piece, scope_id, term, first),
            )
            return len(piece)
        return _replace(conn, scope_id, term, [], [(item_id, pairs)])  # a new block after this one
    entries = decode_block(first, data)
    at = bisect.bisect_left([e[0] for e in entries], item_id)
    entries.insert(at, (item_id, pairs))
    return _replace(conn, scope_id, term, [block], entries)


def _last_item(first: int, data: bytes) -> int:
    """The highest item in a block, read without building its entries."""
    nums, at, item = unpack(data), 0, first
    try:
        while at < len(nums):
            head = nums[at]
            item += head >> 1
            at += 1 if head & 1 else 2 + 2 * nums[at + 1]
    except IndexError:
        raise MemoryCorruption("a block of the search index does not decode") from None
    if at != len(nums):
        raise MemoryCorruption("a block of the search index does not decode")
    return item


def _remove(conn: sqlite3.Connection, scope_id: int, term: str, item_id: int) -> int | None:
    """Take an item out of a word's blocks. None if it wasn't found where it should be."""
    block = _block_for(conn, scope_id, term, item_id)
    if block is None:
        return None
    entries = decode_block(*block)
    kept = [e for e in entries if e[0] != item_id]
    if len(kept) == len(entries):
        return None
    return _replace(conn, scope_id, term, [block], kept)


def _remove_everywhere(conn: sqlite3.Connection, scope_id: int, item_id: int) -> int:
    """Take an item out of every block of its scope, without knowing its words (a damaged item)."""
    delta = 0
    for term, first, data in conn.execute(
        "SELECT term, first_item, data FROM index_blocks WHERE scope_id = ?", (scope_id,)
    ).fetchall():
        entries = decode_block(int(first), bytes(data))
        kept = [e for e in entries if e[0] != item_id]
        if len(kept) != len(entries):
            delta += _replace(conn, scope_id, str(term), [(int(first), bytes(data))], kept)
    return delta


# ----------------------------------------------------------------------------- keeping it current


def add_item(
    conn: sqlite3.Connection,
    scope_id: int,
    item_id: int,
    name: str,
    data: bytes,
    read: Reader,
    above: int = INDEX_ABOVE_BYTES,
) -> int:
    """Make a new latest version searchable. Returns the counted bytes added (may build the index)."""
    units = analyze(name, data)
    if not units:
        return 0
    delta = 0
    state = _state(conn, scope_id)
    if state is None:
        conn.execute(
            "INSERT INTO index_scopes (scope_id, text_bytes, indexed, units, words) VALUES (?, 0, 0, 0, 0)",
            (scope_id,),
        )
        delta += INDEX_SCOPE_ROW_BYTES
        state = (0, 0, 0, 0)
    text_bytes, indexed, unit_count, words = state
    packed = pack_units(units) if indexed else None
    conn.execute("INSERT INTO index_items (item_id, data) VALUES (?, ?)", (item_id, packed))
    delta += INDEX_ITEM_ROW_BYTES + len(packed or b"")
    if indexed:
        for term, pairs in _per_term(item_id, units).items():
            delta += _insert(conn, scope_id, term, item_id, pairs)
        unit_count += len(units)
        words += sum(u.words for u in units)
    text_bytes += len(data)
    conn.execute(
        "UPDATE index_scopes SET text_bytes = ?, units = ?, words = ? WHERE scope_id = ?",
        (text_bytes, unit_count, words, scope_id),
    )
    if not indexed and text_bytes > above:
        delta += build(conn, scope_id, read)
    return delta


def remove_item(
    conn: sqlite3.Connection,
    scope_id: int,
    item_id: int,
    size: int,
    read: Reader,
    below: int = INDEX_BELOW_BYTES,
) -> int:
    """Take a version out of search (it was forgotten, or a newer version replaced it). Returns the counted
    bytes removed, as a negative number (may drop the index)."""
    row = conn.execute("SELECT data FROM index_items WHERE item_id = ?", (item_id,)).fetchone()
    if row is None:
        return 0
    state = _state(conn, scope_id)
    assert state is not None
    text_bytes, indexed, unit_count, words = state
    delta = 0
    if indexed:
        packed = bytes(row[0] or b"")
        units_of = unpack_units(packed)
        unit_count -= len(units_of)
        words -= sum(u[2] for u in units_of)
        try:
            name, data = read(item_id)
            found = _per_term(item_id, analyze(name, data))
        except MemoryCorruption:
            found = None
        missed = found is None
        for term in found or {}:
            change = _remove(conn, scope_id, term, item_id)
            if change is None:
                missed = True
            else:
                delta += change
        if missed:
            delta += _remove_everywhere(conn, scope_id, item_id)
        delta -= len(packed)
    conn.execute("DELETE FROM index_items WHERE item_id = ?", (item_id,))
    delta -= INDEX_ITEM_ROW_BYTES
    text_bytes -= size
    left = conn.execute(
        "SELECT COUNT(*) FROM items i JOIN index_items x ON x.item_id = i.id WHERE i.scope_id = ?",
        (scope_id,),
    ).fetchone()[0]
    if not left:
        delta += drop(conn, scope_id)
        conn.execute("DELETE FROM index_scopes WHERE scope_id = ?", (scope_id,))
        return delta - INDEX_SCOPE_ROW_BYTES
    conn.execute(
        "UPDATE index_scopes SET text_bytes = ?, units = ?, words = ? WHERE scope_id = ?",
        (text_bytes, unit_count, words, scope_id),
    )
    if indexed and text_bytes < below:
        delta += drop(conn, scope_id)
    return delta


def build(conn: sqlite3.Connection, scope_id: int, read: Reader) -> int:
    """Build a scope's stored index from its latest text items. Returns the counted bytes added."""
    per_term: dict[str, list[tuple[int, Pairs]]] = {}
    delta = unit_count = words = 0
    for item_id, _data in _latest_text_items(conn, scope_id):
        name, data = read(item_id)
        units = analyze(name, data)
        packed = pack_units(units)
        conn.execute("UPDATE index_items SET data = ? WHERE item_id = ?", (packed, item_id))
        delta += len(packed)
        unit_count += len(units)
        words += sum(u.words for u in units)
        for term, pairs in _per_term(item_id, units).items():
            per_term.setdefault(term, []).append((item_id, pairs))
    for term, entries in per_term.items():
        delta += _replace(conn, scope_id, term, [], entries)
    conn.execute(
        "UPDATE index_scopes SET indexed = 1, units = ?, words = ? WHERE scope_id = ?",
        (unit_count, words, scope_id),
    )
    return delta


def drop(conn: sqlite3.Connection, scope_id: int) -> int:
    """Delete a scope's stored index (its words leave the file; search goes back to reading the text).
    Returns the counted bytes removed, as a negative number."""
    blocks = sum(
        _block_cost(str(t), bytes(d))
        for t, d in conn.execute("SELECT term, data FROM index_blocks WHERE scope_id = ?", (scope_id,))
    )
    packed = sum(len(d) for _, d in _latest_text_items(conn, scope_id) if d is not None)
    conn.execute("DELETE FROM index_blocks WHERE scope_id = ?", (scope_id,))
    conn.execute(
        "UPDATE index_items SET data = NULL WHERE item_id IN "
        "(SELECT x.item_id FROM items i JOIN index_items x ON x.item_id = i.id WHERE i.scope_id = ?)",
        (scope_id,),
    )
    conn.execute("UPDATE index_scopes SET indexed = 0, units = 0, words = 0 WHERE scope_id = ?", (scope_id,))
    return -(blocks + packed)


def cost(conn: sqlite3.Connection, scope_id: int) -> int:
    """The counted bytes of a scope's search rows, worked out from the rows."""
    if _state(conn, scope_id) is None:
        return 0
    blocks = sum(
        _block_cost(str(t), bytes(d))
        for t, d in conn.execute("SELECT term, data FROM index_blocks WHERE scope_id = ?", (scope_id,))
    )
    items = _latest_text_items(conn, scope_id)
    return INDEX_SCOPE_ROW_BYTES + blocks + sum(INDEX_ITEM_ROW_BYTES + len(d or b"") for _, d in items)


def stored_units(conn: sqlite3.Connection, scope_id: int) -> int:
    state = _state(conn, scope_id)
    return state[2] if state else 0


# ------------------------------------------------------------------------------------- search


@dataclass(frozen=True)
class Hit:
    item_id: int
    start: int
    end: int
    score: float


def search(
    conn: sqlite3.Connection, scope_ids: Sequence[int], query: str, limit: int, ranking: str, read: Reader
) -> list[Hit]:
    """Units matching ``query``, best first, across the given scopes, each searched its own way."""
    words = list(dict.fromkeys(terms(query)))
    if not words or limit < 1:
        return []
    total_units = total_words = 0
    df: Counter[str] = Counter()
    found: dict[tuple[int, int], dict[str, int]] = {}
    where: dict[tuple[int, int], tuple[int, int, int]] = {}  # unit -> (start, end, words)
    for scope_id in scope_ids:
        state = _state(conn, scope_id)
        if state is None:
            continue
        if state[1]:
            total_units += state[2]
            total_words += state[3]
            items: set[int] = set()
            for term, first, n, data in conn.execute(
                f"SELECT term, first_item, df, data FROM index_blocks WHERE scope_id = ? "
                f"AND term IN ({','.join('?' * len(words))})",
                (scope_id, *words),
            ):
                df[str(term)] += int(n)
                for item, pairs in decode_block(int(first), bytes(data)):
                    items.add(item)
                    for seq, tf in pairs:
                        found.setdefault((item, seq), {})[str(term)] = tf
            item_list = sorted(items)
            for start in range(0, len(item_list), 500):
                batch = item_list[start : start + 500]
                for item_id, packed in conn.execute(
                    f"SELECT item_id, data FROM index_items WHERE item_id IN ({','.join('?' * len(batch))})",
                    tuple(batch),
                ):
                    for seq, unit in enumerate(unpack_units(bytes(packed or b""))):
                        where[(int(item_id), seq)] = unit
        else:
            for item_id, _data in _latest_text_items(conn, scope_id):
                name, data = read(item_id)
                for u in analyze(name, data):
                    total_units += 1
                    total_words += u.words
                    hits = {w: u.counts[w] for w in words if w in u.counts}
                    for w in hits:
                        df[w] += 1
                    if hits:
                        found[(item_id, u.seq)] = hits
                        where[(item_id, u.seq)] = (u.start, u.end, u.words)
    if not found:
        return []
    average = total_words / total_units
    scores = {}
    for key, hits in found.items():
        if key not in where:
            raise MemoryCorruption(
                f"the search index points at unit {key[1]} of item {key[0]}, which it lacks"
            )
        score = 0.0
        for w in words:  # always the query's order, so both ways of searching add up the same
            tf = hits.get(w, 0)
            if not tf:
                continue
            if ranking == "count":
                score += tf
            else:
                idf = math.log(1 + (total_units - df[w] + 0.5) / (df[w] + 0.5))
                norm = BM25_K1 * (1 - BM25_B + BM25_B * where[key][2] / average)
                score += idf * tf * (BM25_K1 + 1) / (tf + norm)
        scores[key] = score
    best = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [Hit(item, where[(item, seq)][0], where[(item, seq)][1], score) for (item, seq), score in best]


# ------------------------------------------------------------------------------- set up and check


def rebuild_all(conn: sqlite3.Connection, read: Reader, above: int = INDEX_ABOVE_BYTES) -> None:
    """(Re)create every scope's search rows from the latest versions of its items. Used when a store made
    before this index is opened; runs inside the caller's transaction."""
    for table in STEP4_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.execute("DELETE FROM index_blocks")
    conn.execute("DELETE FROM index_items")
    conn.execute("DELETE FROM index_scopes")
    for (scope_id,) in conn.execute("SELECT id FROM scopes ORDER BY id").fetchall():
        for (item_id,) in conn.execute(
            "SELECT i.id FROM items i WHERE i.scope_id = ? AND i.version = "
            "(SELECT MAX(version) FROM items j WHERE j.scope_id = i.scope_id AND j.name = i.name) "
            "ORDER BY i.id",
            (scope_id,),
        ).fetchall():
            name, data = read(int(item_id))
            add_item(conn, int(scope_id), int(item_id), name, data, read, above)


def verify(conn: sqlite3.Connection, read: Reader) -> list[str]:
    """Rebuild what the search rows should hold from the items themselves, and compare."""
    problems: list[str] = []
    for scope_id, scope in conn.execute("SELECT id, name FROM scopes ORDER BY name").fetchall():
        state = _state(conn, scope_id)
        expect_items: dict[int, list[Unit]] = {}
        text_bytes = 0
        for item_id, name, size in conn.execute(
            "SELECT i.id, i.name, i.size FROM items i WHERE i.scope_id = ? AND i.version = "
            "(SELECT MAX(version) FROM items j WHERE j.scope_id = i.scope_id AND j.name = i.name)",
            (scope_id,),
        ).fetchall():
            try:
                units = analyze(name, read(int(item_id))[1])
            except MemoryCorruption:
                continue  # reported by the store's own checks
            if units:
                expect_items[int(item_id)] = units
                text_bytes += int(size)
        stored = {item_id: data for item_id, data in _latest_text_items(conn, scope_id)}
        extra = conn.execute(
            "SELECT COUNT(*) FROM index_items x JOIN items i ON i.id = x.item_id WHERE i.scope_id = ? AND "
            "i.version != "
            "(SELECT MAX(version) FROM items j WHERE j.scope_id = i.scope_id AND j.name = i.name)",
            (scope_id,),
        ).fetchone()[0]
        if set(stored) != set(expect_items) or extra:
            problems.append(f"{scope}: the search index does not list exactly the latest text items")
        if state is None:
            if expect_items:
                problems.append(f"{scope}: the search index has no record of this scope")
            continue
        indexed = bool(state[1])
        if state[0] != text_bytes:
            problems.append(
                f"{scope}: the search index records {state[0]:,} bytes of text, not {text_bytes:,}"
            )
        expected_blocks: dict[str, list[tuple[int, Pairs]]] = {}
        units_total = words_total = 0
        for item_id, units in sorted(expect_items.items()):
            data = stored.get(item_id)
            if indexed and data != pack_units(units):
                problems.append(f"{scope}: the search index has the wrong units for item {item_id}")
            if not indexed and data is not None:
                problems.append(f"{scope}: the search index keeps units for item {item_id} without an index")
            units_total += len(units)
            words_total += sum(u.words for u in units)
            for term, pairs in _per_term(item_id, units).items():
                expected_blocks.setdefault(term, []).append((item_id, pairs))
        if indexed and (state[2], state[3]) != (units_total, words_total):
            problems.append(f"{scope}: the search index records the wrong number of units or words")
        actual: dict[str, list[tuple[int, Pairs]]] = {}
        bad_rows = 0
        for term, first, df, data in conn.execute(
            "SELECT term, first_item, df, data FROM index_blocks WHERE scope_id = ? "
            "ORDER BY term, first_item",
            (scope_id,),
        ):
            try:
                entries = decode_block(int(first), bytes(data))
            except MemoryCorruption:
                bad_rows += 1
                continue
            if not entries or entries[0][0] != first or sum(len(p) for _, p in entries) != df:
                bad_rows += 1
            actual.setdefault(str(term), []).extend(entries)
        if bad_rows:
            problems.append(f"{scope}: {bad_rows} rows of the search index are damaged")
        if indexed and actual != expected_blocks:
            wrong = sum(
                1 for t in set(actual) | set(expected_blocks) if actual.get(t) != expected_blocks.get(t)
            )
            problems.append(f"{scope}: the search index is wrong for {wrong} words")
        if not indexed and actual:
            problems.append(
                f"{scope}: the search index keeps words although the scope is searched by reading"
            )
    orphans = conn.execute(
        "SELECT COUNT(*) FROM index_items x LEFT JOIN items i ON i.id = x.item_id WHERE i.id IS NULL"
    ).fetchone()[0]
    if orphans:
        problems.append(f"search index: {orphans} entries for items that don't exist")
    return problems
