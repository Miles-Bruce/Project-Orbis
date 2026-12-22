# ruff: noqa: E501  (a measurement record; its long lines are table rows and SQL)
"""Measure three search-index designs on the same notes and docs, before choosing one (2026-12-23).

Run from the repository's top folder:  python evaluations/memory/index-designs/measure.py

- A: the step 4 index (commit ffc1960): one row per word and item, a packed list of units, a word list
     per item. Measured through the real store.
- B: a compact index: one row per word for many items (a "block", kept under SQLite's in-page limit of
     about 1,000 bytes), each item's entry packed as small numbers, units packed into one row per item,
     no word list per item (forgetting re-reads the item to find its words). Built here as a prototype,
     on a copy of the same store file, in item order (what adding them one by one also gives).
- C: no stored index: read and split every latest text item at search time.

Each data set is stored at the shipped settings, once without any index; that file is the base. Index
cost = file with the index - base file. Search time = median of the queries, one after another.
Nothing here is used by ORBIS itself; it is the record of the measurement behind the choice.
"""

from __future__ import annotations

import math
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import yaml

from orbis.memory.bench import corpora
from orbis.memory.bench.search_eval import corpus as docs_corpus
from orbis.memory.store import MemoryStore
from orbis.memory.units import split_units, terms

SCOPE = "project:m"
BLOCK = 768  # bytes of packed entries per block row
K1, B = 1.2, 0.75


def varints(numbers: list[int]) -> bytes:
    out = bytearray()
    for n in numbers:
        while n >= 0x80:
            out.append((n & 0x7F) | 0x80)
            n >>= 7
        out.append(n)
    return bytes(out)


def unvarints(data: bytes) -> list[int]:
    out, n, shift = [], 0, 0
    for byte in data:
        n |= (byte & 0x7F) << shift
        if byte & 0x80:
            shift += 7
        else:
            out.append(n)
            n, shift = 0, 0
    return out


def entry(gap: int, pairs: list[tuple[int, int]]) -> bytes:
    if pairs == [(0, 1)]:
        return varints([gap << 1 | 1])
    flat, last = [len(pairs)], 0
    for seq, tf in pairs:
        flat += [seq - last, tf]
        last = seq
    return varints([gap << 1, *flat])


def decode_block(first: int, data: bytes) -> list[tuple[int, list[tuple[int, int]]]]:
    nums, i, item, out = unvarints(data), 0, first, []
    while i < len(nums):
        head = nums[i]
        i += 1
        item += head >> 1
        if head & 1:
            out.append((item, [(0, 1)]))
            continue
        n = nums[i]
        i += 1
        pairs, seq = [], 0
        for _ in range(n):
            seq += nums[i]
            pairs.append((seq, nums[i + 1]))
            i += 2
        out.append((item, pairs))
    return out


def latest_texts(store: MemoryStore) -> list[tuple[int, str, bytes]]:
    rows = store._conn.execute(
        "SELECT i.id, i.name, i.version FROM items i JOIN scopes s ON s.id = i.scope_id WHERE s.name = ? "
        "AND i.version = (SELECT MAX(version) FROM items j WHERE j.scope_id = i.scope_id AND j.name = i.name) "
        "ORDER BY i.id",
        (SCOPE,),
    ).fetchall()
    return [(int(i), n, store.read(SCOPE, n, v)) for i, n, v in rows]


def build_b(path: Path) -> None:
    with MemoryStore(path) as store:
        texts = latest_texts(store)
        conn = store._conn
        conn.executescript(
            "CREATE TABLE b_postings (scope_id INTEGER, term TEXT, first_item INTEGER, df INTEGER, data BLOB,"
            " PRIMARY KEY (scope_id, term, first_item)) WITHOUT ROWID;"
            "CREATE TABLE b_units (item_id INTEGER PRIMARY KEY, data BLOB);"
            "CREATE TABLE b_stats (scope_id INTEGER PRIMARY KEY, units INTEGER, words INTEGER);"
        )
        per_term: dict[str, list[tuple[int, list[tuple[int, int]]]]] = {}
        units_total = words_total = 0
        for item_id, name, data in texts:
            packed, last_end, seq = [], 0, 0
            for unit in split_units(name, data):
                counts = Counter(terms(unit.index_text()))
                if not counts:
                    continue
                packed += [unit.start - last_end, unit.end - unit.start, sum(counts.values())]
                last_end = unit.end
                for term, tf in counts.items():
                    lst = per_term.setdefault(term, [])
                    if lst and lst[-1][0] == item_id:
                        lst[-1][1].append((seq, tf))
                    else:
                        lst.append((item_id, [(seq, tf)]))
                units_total += 1
                words_total += sum(counts.values())
                seq += 1
            if packed:
                conn.execute("INSERT INTO b_units VALUES (?, ?)", (item_id, varints(packed)))
        rows = []
        for term, entries in per_term.items():
            first, data, df, prev = None, bytearray(), 0, 0
            for item_id, pairs in entries:
                if first is None:
                    first, prev = item_id, item_id
                e = entry(item_id - prev, pairs)
                if len(data) + len(e) > BLOCK and data:
                    rows.append((1, term, first, df, bytes(data)))
                    first, prev, data, df = item_id, item_id, bytearray(), 0
                    e = entry(0, pairs)
                data += e
                df += len(pairs)
                prev = item_id
            rows.append((1, term, first, df, bytes(data)))
        conn.executemany("INSERT INTO b_postings VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute("INSERT INTO b_stats VALUES (1, ?, ?)", (units_total, words_total))
        conn.commit()
        conn.execute("VACUUM")


def search_b(conn: sqlite3.Connection, query: str) -> list[tuple[float, int, int]]:
    words = list(dict.fromkeys(terms(query)))
    units, total = conn.execute("SELECT units, words FROM b_stats").fetchone()
    avg = total / units
    hits, df = [], Counter()
    marks = ",".join("?" * len(words))
    for term, first, n, data in conn.execute(
        f"SELECT term, first_item, df, data FROM b_postings WHERE scope_id = 1 AND term IN ({marks})", words
    ):
        df[term] += n
        for item, pairs in decode_block(first, data):
            hits += [(term, item, s, tf) for s, tf in pairs]
    lengths: dict[tuple[int, int], int] = {}
    items = sorted({h[1] for h in hits})
    for item, data in conn.execute(
        f"SELECT item_id, data FROM b_units WHERE item_id IN ({','.join('?' * len(items))})", items
    ):
        nums = unvarints(data)
        for seq in range(len(nums) // 3):
            lengths[(item, seq)] = nums[seq * 3 + 2]
    scores: dict[tuple[int, int], float] = {}
    for term, item, seq, tf in hits:
        idf = math.log(1 + (units - df[term] + 0.5) / (df[term] + 0.5))
        norm = K1 * (1 - B + B * lengths[(item, seq)] / avg)
        scores[(item, seq)] = scores.get((item, seq), 0.0) + idf * tf * (K1 + 1) / (tf + norm)
    return sorted(((-s, i, q) for (i, q), s in scores.items()))[:10]


def search_scan(store: MemoryStore, query: str) -> list[tuple[float, int, int]]:
    words = list(dict.fromkeys(terms(query)))
    units: list[tuple[int, int, Counter[str], int]] = []
    for item_id, name, data in latest_texts(store):
        seq = 0
        for unit in split_units(name, data):
            counts = Counter(terms(unit.index_text()))
            if counts:
                units.append((item_id, seq, counts, sum(counts.values())))
                seq += 1
    avg = sum(u[3] for u in units) / len(units)
    df = {w: sum(1 for u in units if w in u[2]) for w in words}
    out = []
    for item_id, seq, counts, length in units:
        score = 0.0
        for w in words:
            tf = counts.get(w, 0)
            if tf:
                idf = math.log(1 + (len(units) - df[w] + 0.5) / (df[w] + 0.5))
                score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / avg))
        if score:
            out.append((-score, item_id, seq))
    return sorted(out)[:10]


def median_ms(fn, queries: list[str]) -> float:  # type: ignore[no-untyped-def]
    times = []
    for q in queries:
        t0 = time.perf_counter()
        fn(q)
        times.append(1000 * (time.perf_counter() - t0))
    return statistics.median(times)


def main() -> None:
    repo = Path(".")
    notes = corpora.notes(repo, corpora.FULL)
    sets = {
        "all notes": notes.items,
        "notes 200 B to 1 KB": [(n, d) for n, d in notes.items if notes.groups[n] == "200 B to 1 KB"],
        "notes 200 to 300 B": [(n, d) for n, d in notes.items if notes.subgroups.get(n) == "200 to 300 B"],
        "docs at v0.3.0": docs_corpus(repo, "v0.3.0"),
    }
    questions = [
        q["question"]
        for q in yaml.safe_load(Path("evaluations/memory/search-questions.yaml").read_text())["questions"]
    ]
    print(
        "| Data | Versions | Raw bytes | Latest text | Base file | A: step 4 index | B: compact index | C: no index | Search ms A / B / C |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    with tempfile.TemporaryDirectory() as tmp:
        for label, items in sets.items():
            folder = Path(tmp) / label.replace(" ", "-")
            folder.mkdir()
            files = {}
            for kind, on in (("base", False), ("a", True)):
                path = folder / f"{kind}.db"
                with MemoryStore(path, index_text=on) as store:
                    store._conn.execute("PRAGMA synchronous=OFF")
                    for name, data in items:
                        store.add(SCOPE, name, data, source={"by": "benchmark"})
                    store.vacuum()
                files[kind] = path
            shutil.copy(files["base"], folder / "b.db")
            build_b(folder / "b.db")
            raw = sum(len(d) for _, d in items)
            base = files["base"].stat().st_size
            a = files["a"].stat().st_size - base
            b = (folder / "b.db").stat().st_size - base
            with (
                MemoryStore(files["a"]) as sa,
                MemoryStore(files["base"]) as sc,
                MemoryStore(folder / "b.db") as sb,
            ):
                latest = sum(len(d) for _, _, d in latest_texts(sc))
                ms_a = median_ms(lambda q: sa.search([SCOPE], q), questions)
                ms_b = median_ms(lambda q: search_b(sb._conn, q), questions)
                ms_c = median_ms(lambda q: search_scan(sc, q), questions[:5])
            v = len(items)
            print(
                f"| {label} | {v:,} | {raw:,} | {latest:,} | {base:,} | +{a:,} ({100 * a / base:.0f}%; {a / v:.0f} B/version) "
                f"| +{b:,} ({100 * b / base:.0f}%; {b / v:.0f} B/version) | 0 | {ms_a:.1f} / {ms_b:.1f} / {ms_c:.0f} |"
            )
            sys.stdout.flush()


if __name__ == "__main__":
    main()
