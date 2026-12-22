"""Running one store setting on one corpus, and running the whole suite (docs/milestone-3.md).

Every job stores the corpus in a fresh ``memory.db`` through the real ``MemoryStore`` (chunking, hashing,
the secret check, compression, SQLite), runs ``VACUUM``, and takes the **file size** as the stored size, so
every index, manifest, dictionary and page overhead is counted. Then it reads every version back and
compares its SHA-256 with the original (exact rebuild), and times 100 random single reads.

Search is off unless a setting asks for it (``index``), so the sweep measures storage alone, as the results
made before search existed did. ``index="auto"`` is search as the store ships it: a scope is searched by
reading its text until it holds INDEX_ABOVE_BYTES of latest text, and through a stored index above that.
``index="always"`` forces the stored index whatever the size. Runs with search on also time 20 searches.

Sizes are deterministic, so the sweep runs jobs in parallel. Timings are not: the timed jobs run one after
another, after the parallel part, and each is repeated (the median is kept).
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import statistics
import struct
import tempfile
import time
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ...contracts import MemorySettings
from ..chunker import ChunkerParams, Chunking, FixedParams, iter_pieces
from ..index import INDEX_ABOVE_BYTES
from ..store import MemoryStore
from .corpora import Corpus, Item

SCOPE = "project:benchmark"
BENCH_SETTINGS = MemorySettings(max_scope_bytes=10**12, max_scope_items=10_000_000, max_item_bytes=1 << 30)
READ_PICKS = 100
KIB = 1024


@dataclass(frozen=True, order=True)
class Setting:
    chunking: str  # "cdc" (content-defined) or "fixed"
    size: int  # average piece size for "cdc" (min a quarter, max 8 times), piece size for "fixed"
    level: int | None  # zstd level; None stores pieces uncompressed (dedup only)
    dictionary: bool = False
    index: str = "off"  # search: "off", "auto" (as the store ships it) or "always" (a stored index)

    def chunker(self) -> Chunking:
        if self.chunking == "fixed":
            return FixedParams(self.size)
        return ChunkerParams(min_size=self.size // 4, avg_size=self.size, max_size=self.size * 8)

    @property
    def label(self) -> str:
        level = "raw" if self.level is None else f"z{self.level}"
        label = f"{self.chunking}-{self.size // KIB}k-{level}" + ("-dict" if self.dictionary else "")
        return label + INDEX_SUFFIX[self.index]

    def store_options(self) -> dict[str, Any]:
        return {
            "index_text": self.index != "off",
            "index_above": 0 if self.index == "always" else INDEX_ABOVE_BYTES,
        }

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"label": self.label, **asdict(self)}
        if self.chunking == "cdc":
            out["min_size"], out["max_size"] = self.size // 4, self.size * 8
        return out


INDEX_SUFFIX = {"off": "", "auto": "-search", "always": "-search-index"}
PRE_SWEEP_DEFAULT = Setting("cdc", 8 * KIB, 3)
SEARCH_PICKS = 20
WORD = re.compile(r"[a-z]{4,}")


@dataclass(frozen=True)
class Grid:
    sizes_kib: tuple[int, ...] = (1, 2, 4, 8, 16, 32)
    levels: tuple[int, ...] = (3, 9, 19)
    dictionaries: tuple[bool, ...] = (False, True)

    def settings(self) -> list[Setting]:
        return [
            Setting("cdc", kib * KIB, level, dictionary)
            for kib in self.sizes_kib
            for level in self.levels
            for dictionary in self.dictionaries
        ]


FULL_GRID = Grid()
SMOKE_GRID = Grid(sizes_kib=(1, 8), levels=(3,), dictionaries=(False, True))

VARIANTS = (
    Setting("cdc", 8 * KIB, None),  # dedup only
    Setting("fixed", 8 * KIB, 3),  # fixed-size pieces + zstd
    PRE_SWEEP_DEFAULT,  # content-defined pieces + zstd
    Setting("cdc", 8 * KIB, 3, True),  # ... + dictionary
)


def dictionary_size(sample_bytes: int) -> int:
    """The dictionary size used: about 1/50 of the data it is trained on, between 1 and 64 KiB."""
    return max(KIB, min(64 * KIB, sample_bytes // 50))


# ------------------------------------------------------------------------- corpus files for workers


def save_corpus(corpus: Corpus, folder: Path) -> Path:
    """A plain length-prefixed file (no pickle), so worker processes can load the corpus cheaply."""
    path = folder / f"{corpus.name}.bin"
    with path.open("wb") as out:
        for name, data in corpus.items:
            encoded = name.encode("utf-8")
            out.write(struct.pack(">IQ", len(encoded), len(data)))
            out.write(encoded)
            out.write(data)
    groups = {"groups": corpus.groups, "subgroups": corpus.subgroups}
    (folder / f"{corpus.name}.json").write_text(json.dumps(groups), encoding="utf-8")
    return path


_LOADED: dict[str, tuple[list[Item], dict[str, tuple[str, ...]]]] = {}


def load_corpus(path: Path) -> tuple[list[Item], dict[str, tuple[str, ...]]]:
    """The corpus's items, and for each item name the groups (and subgroups) it belongs to."""
    key = str(path)
    if key not in _LOADED:
        items: list[Item] = []
        blob = path.read_bytes()
        at = 0
        while at < len(blob):
            name_len, data_len = struct.unpack_from(">IQ", blob, at)
            at += 12
            name = blob[at : at + name_len].decode("utf-8")
            at += name_len
            items.append((name, blob[at : at + data_len]))
            at += data_len
        saved = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        member: dict[str, tuple[str, ...]] = {}
        for kind in ("groups", "subgroups"):
            for name, group in saved.get(kind, {}).items():
                member[name] = (*member.get(name, ()), group)
        _LOADED.clear()  # keep one corpus in memory per worker
        _LOADED[key] = (items, member)
    return _LOADED[key]


# ------------------------------------------------------------------------------------- one job


@dataclass(frozen=True)
class Job:
    corpus: str
    setting: Setting
    group: str | None = None  # only this group of the corpus (the notes' size classes)
    timed: bool = False

    @property
    def key(self) -> tuple[str, str | None, str]:
        return (self.corpus, self.group, self.setting.label)


def run_items(
    items: list[Item],
    setting: Setting,
    folder: Path,
    *,
    durable: bool = True,
    time_chunker: bool = False,
    seed: int = 11,
) -> dict[str, Any]:
    """Store ``items`` with ``setting`` in a fresh database under ``folder`` and measure it.

    ``durable=False`` turns off SQLite's syncing to disk after each store. The file ends up byte for byte
    the same, so the size runs use it to finish in reasonable time; timed runs keep the store's real
    (durable) behaviour, where each store waits for the disk.
    """
    path = folder / "memory.db"
    logical = sum(len(d) for _, d in items)
    stored: list[tuple[str, int, bytes]] = []  # name, version, sha256
    dictionary: dict[str, Any] = {"used": False}
    if setting.dictionary and len(items) < 2:
        dictionary["error"] = "too few items to train a dictionary on the first 10%"
    train_at = max(1, len(items) // 10) if setting.dictionary else -1
    with MemoryStore(
        path,
        BENCH_SETTINGS,
        chunker=setting.chunker(),
        level=setting.level,
        use_dictionary=setting.dictionary,
        **setting.store_options(),
    ) as store:
        if not durable:
            store._conn.execute("PRAGMA synchronous=OFF")  # same file contents, no waiting for the disk
        started = time.perf_counter()
        for index, (name, data) in enumerate(items):
            if index == train_at:
                sample = sum(len(d) for _, d in items[:index])
                size = dictionary_size(sample)
                try:
                    store.train_dictionary(SCOPE, size)
                    dictionary = {"used": True, "trained_on_items": index, "max_size": size}
                except Exception as exc:
                    dictionary = {"used": False, "error": str(exc)[:200]}
            result = store.add(SCOPE, name, data, source={"by": "benchmark"})
            stored.append((name, result.item.version, hashlib.sha256(data).digest()))
        ingest = time.perf_counter() - started
        store.vacuum()
        stats = store.stats()
        scope = stats.scopes[0] if stats.scopes else None
        started = time.perf_counter()
        failures = 0
        for name, version, digest in stored:
            if hashlib.sha256(store.read(SCOPE, name, version)).digest() != digest:
                failures += 1
        rebuild = time.perf_counter() - started
        rng = random.Random(seed)
        latencies = []
        for _ in range(min(READ_PICKS, len(stored)) if stored else 0):
            name, version, _digest = rng.choice(stored)
            t0 = time.perf_counter()
            store.read(SCOPE, name, version)
            latencies.append(time.perf_counter() - t0)
        searches = _time_searches(store, items, seed) if setting.index != "off" else []
    file_bytes = path.stat().st_size
    latencies.sort()
    chunk_seconds = None
    if time_chunker:  # timed runs also time the chunker alone, to show how much of ingest it is
        chunker = setting.chunker()
        started = time.perf_counter()
        for _name, data in items:
            for _piece in iter_pieces(data, chunker):
                pass
        chunk_seconds = time.perf_counter() - started
    return {
        "durable": durable,
        "chunk_seconds": chunk_seconds,
        "logical_bytes": logical,
        "versions": len(items),
        "file_bytes": file_bytes,
        "savings": 1 - file_bytes / logical if logical else None,
        "pieces": scope.pieces if scope else 0,
        "unique_bytes": scope.unique_bytes if scope else 0,
        "piece_bytes": scope.stored_bytes if scope else 0,
        "dictionary_bytes": scope.dictionary_bytes if scope else 0,
        "stored_versions": scope.versions if scope else 0,
        "dedup_ratio": logical / scope.unique_bytes if scope and scope.unique_bytes else None,
        "compression_ratio": scope.unique_bytes / scope.stored_bytes
        if scope and scope.stored_bytes
        else None,
        "overhead_bytes": file_bytes - (scope.stored_bytes if scope else 0),
        "dictionary": dictionary,
        "rebuild_failures": failures,
        "ingest_seconds": ingest,
        "rebuild_seconds": rebuild,
        "read_median_ms": 1000 * statistics.median(latencies) if latencies else None,
        "read_p95_ms": 1000 * latencies[max(0, int(len(latencies) * 0.95) - 1)] if latencies else None,
        "index_bytes": scope.index_bytes if scope else 0,
        "search_indexed": scope.search_indexed if scope else False,
        "searches": len(searches),
        "search_median_ms": 1000 * statistics.median(searches) if searches else None,
        "search_p95_ms": 1000 * searches[max(0, int(len(searches) * 0.95) - 1)] if searches else None,
    }


def _time_searches(store: MemoryStore, items: list[Item], seed: int) -> list[float]:
    """Seconds for SEARCH_PICKS searches of two words each, taken from random stored text items."""
    rng = random.Random(seed + 1)
    words = [w for w in (WORD.findall(d[:4096].decode("utf-8", "ignore").lower()) for _, d in items) if w]
    out: list[float] = []
    for _ in range(SEARCH_PICKS if words else 0):
        found = rng.choice(words)  # two words that occur together in one item
        query = f"{rng.choice(found)} {rng.choice(found)}"
        t0 = time.perf_counter()
        store.search([SCOPE], query, limit=10)
        out.append(time.perf_counter() - t0)
    return sorted(out)


def run_job(job: Job, corpus_file: Path, durable: bool | None = None) -> dict[str, Any]:
    items, groups = load_corpus(corpus_file)
    if job.group is not None:
        items = [(n, d) for n, d in items if job.group in groups.get(n, ())]
    with tempfile.TemporaryDirectory(prefix="orbis-bench-") as tmp:
        metrics = run_items(
            items,
            job.setting,
            Path(tmp),
            durable=job.timed if durable is None else durable,
            time_chunker=job.timed,
        )
    return {"corpus": job.corpus, "group": job.group, "setting": job.setting.describe(), **metrics}


def _speed_fields(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Medians of the timings over repeated runs of the same job (sizes are identical)."""
    first = dict(runs[0])
    for key in ("ingest_seconds", "rebuild_seconds", "chunk_seconds", "read_median_ms", "read_p95_ms"):
        values = [r[key] for r in runs if r[key] is not None]
        first[key] = statistics.median(values) if values else None
    first["repeats"] = len(runs)
    first["timed"] = True
    first["sizes_identical_across_repeats"] = len({r["file_bytes"] for r in runs}) == 1
    return first


def run_parallel(jobs: Iterable[Job], files: dict[str, Path], workers: int) -> list[dict[str, Any]]:
    """Size jobs, in parallel. Their timings are kept but marked as measured under parallel load."""
    job_list = sorted(set(jobs), key=lambda j: (j.corpus, j.group or "", j.setting.label))
    if workers <= 1:
        results = [run_job(j, files[j.corpus]) for j in job_list]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run_job, j, files[j.corpus]) for j in job_list]
            results = [f.result() for f in futures]
    for r in results:
        r["timed"] = False
        r["parallel_workers"] = workers
    return results


def run_timed(
    jobs: Iterable[Job], files: dict[str, Path], repeats: int, durable: bool = True
) -> list[dict[str, Any]]:
    """Timed jobs, one at a time in this process, each repeated; the median timing is kept."""
    out = []
    for job in sorted(set(jobs), key=lambda j: (j.corpus, j.group or "", j.setting.label)):
        out.append(_speed_fields([run_job(job, files[job.corpus], durable) for _ in range(repeats)]))
    return out


def empty_file_bytes(folder: Path) -> int:
    """The size of a store file holding nothing: the fixed cost every job's file size includes."""
    path = folder / "empty.db"
    with MemoryStore(path) as store:
        store.vacuum()
    return path.stat().st_size


def _forget_once(path: Path, setting: Setting, name: str, durable: bool) -> dict[str, Any]:
    with MemoryStore(
        path, BENCH_SETTINGS, chunker=setting.chunker(), level=setting.level, **setting.store_options()
    ) as store:
        conn = store._conn
        if not durable:
            conn.execute("PRAGMA synchronous=OFF")
        pieces, piece_bytes = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(raw_len), 0) FROM chunks WHERE dict_id IS NOT NULL"
        ).fetchone()
        inline, inline_bytes = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM items WHERE inline_dict IS NOT NULL"
        ).fetchone()
        before = path.stat().st_size
        started = time.perf_counter()
        result = store.forget(SCOPE, name)
        seconds = time.perf_counter() - started
    retired = result.dictionaries_retired
    return {
        "seconds": seconds,
        "dictionaries_retired": retired,
        "file_bytes_before": before,
        "file_bytes_after": path.stat().st_size,
        "recompressed_pieces": (pieces + inline) if retired else 0,
        "recompressed_bytes": (piece_bytes + inline_bytes) if retired else 0,
    }


def measure_forget(
    items: list[Item], setting: Setting, folder: Path, repeats: int = 3, durable: bool = True
) -> dict[str, Any]:
    """What a forget costs when it retires the scope's dictionary, against one that does not.

    The items are stored with a dictionary trained on the first 10% (as in the sweep). Then, each time on a
    fresh copy of that file: forgetting a note stored after training (the dictionary stays), and forgetting
    the first note (the dictionary learned from it, so it is retired and everything that used it is
    recompressed without it). The median time of ``repeats`` runs is kept.
    """
    if not setting.dictionary:
        raise ValueError("measure_forget needs a setting with a dictionary")
    base = folder / "forget-base.db"
    train_at = max(1, len(items) // 10)
    early = {name for name, _ in items[:train_at]}
    later = next((name for name, _ in items[train_at:] if name not in early), None)
    out: dict[str, Any] = {"setting": setting.describe(), "versions": len(items), "repeats": repeats}
    if later is None:
        return {**out, "error": "no note was stored only after the dictionary was trained"}
    with MemoryStore(
        base,
        BENCH_SETTINGS,
        chunker=setting.chunker(),
        level=setting.level,
        use_dictionary=True,
        **setting.store_options(),
    ) as store:
        store._conn.execute("PRAGMA synchronous=OFF")  # building the starting file only; same bytes
        for index, (name, data) in enumerate(items):
            if index == train_at:
                try:
                    store.train_dictionary(SCOPE, dictionary_size(sum(len(d) for _, d in items[:index])))
                except Exception as exc:
                    return {**out, "error": str(exc)[:200]}
            store.add(SCOPE, name, data, source={"by": "benchmark"})
        store.vacuum()
        out["dictionary_bytes"] = store.stats().scopes[0].dictionary_bytes
    out["durable"] = durable
    for case, name in (("keeps_dictionary", later), ("retires_dictionary", items[0][0])):
        runs = []
        for _ in range(repeats):
            copy = folder / "forget-run.db"
            copy.write_bytes(base.read_bytes())
            runs.append(_forget_once(copy, setting, name, durable))
            copy.unlink()
        first = runs[0]
        first["seconds"] = statistics.median(r["seconds"] for r in runs)
        out[case] = first
    return out


def default_workers() -> int:
    return max(1, (os.cpu_count() or 2) // 2)
