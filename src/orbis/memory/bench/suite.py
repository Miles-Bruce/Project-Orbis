"""The whole benchmark run: corpora, baselines, the sweep, the timed runs, the default choice, the files.

The default is chosen by the rule fixed in docs/milestone-3.md before the sweep: the setting with the
smallest total stored size across the text corpora, unless it ingests more than 2 times slower than the
runner-up, in which case the faster one wins.
"""

from __future__ import annotations

import platform
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ... import __version__
from .. import codec
from ..index import INDEX_ABOVE_BYTES
from ..store import STORE_CHUNKER, STORE_LEVEL
from . import corpora as corpora_mod
from .baselines import DESCRIPTIONS, baselines
from .corpora import ALL_CORPORA, FULL, NOTE_GROUPS, NOTE_SUBGROUPS, SMOKE, TEXT_CORPORA, Corpus, git
from .runner import (
    FULL_GRID,
    KIB,
    PRE_SWEEP_DEFAULT,
    SMOKE_GRID,
    VARIANTS,
    Grid,
    Job,
    Setting,
    default_workers,
    empty_file_bytes,
    load_corpus,
    measure_forget,
    run_parallel,
    run_timed,
    save_corpus,
)

SCHEMA = "orbis-memory-benchmark/1"
# What the store ships with (its defaults when the suite runs), measured on every corpus.
SHIPPED = Setting("cdc", STORE_CHUNKER.avg_size, STORE_LEVEL)
# The shipped settings with a dictionary: what part 3 of the shrink design (automatic training) would add.
SHIPPED_DICT = Setting("cdc", STORE_CHUNKER.avg_size, STORE_LEVEL, True)
# The shipped settings with search on: as shipped (reading small scopes, a stored index above
# INDEX_ABOVE_BYTES), and with a stored index forced, to show what a scope pays once it is indexed.
SHIPPED_SEARCH = replace(SHIPPED, index="auto")
SHIPPED_INDEXED = replace(SHIPPED, index="always")
# The owner's goal for the index round, written down before the run: with search on, notes under 1 KB take
# no more than 10% above their raw size. (The other half, at most 50% on the docs, is checked by the search
# evaluation, which stores those docs.)
NOTES_SEARCH_GOAL = 0.10
NOTE_CLASSES = tuple(g for g, _, _ in NOTE_GROUPS + NOTE_SUBGROUPS)


def _git_out(repo: Path, *args: str) -> str:
    try:
        return git(repo, *args).decode("utf-8", errors="replace").strip()
    except (OSError, RuntimeError, subprocess.CalledProcessError):
        return ""


def context(repo: Path, machine: str, workers: int, repeats: int, scale: str) -> dict[str, Any]:
    """Where and how the numbers were measured. No host name, user name or paths."""
    return {
        "date": datetime.now(UTC).date().isoformat(),
        "machine": machine,
        "os": f"{platform.system()} {platform.release()}",
        "os_version": platform.version(),
        "processor": platform.processor() or platform.machine(),
        "cpu_count": __import__("os").cpu_count(),
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "orbis_version": __version__,
        "orbis_commit": _git_out(repo, "rev-parse", "HEAD"),
        "orbis_tree_clean": _git_out(repo, "status", "--porcelain", "--untracked-files=no") == "",
        "zstd": codec.ZSTD_VERSION,
        "sqlite": sqlite3.sqlite_version,
        "parallel_workers": workers,
        "timing_repeats": repeats,
        "scale": scale,
        "timed_runs_durable": scale != "smoke",  # smoke runs skip the disk sync everywhere (CI speed)
    }


def _baselines_job(
    name: str, path: Path, params: dict[str, Any], repo: Path, group: str | None
) -> dict[str, Any]:
    items, groups = load_corpus(path)
    if group is not None:
        items = [(n, d) for n, d in items if group in groups.get(n, ())]
    corpus = Corpus(name, "", items, params)
    return {"corpus": name, "group": group, "sizes": baselines(corpus, repo if group is None else None)}


def _totals(results: list[dict[str, Any]], corpora: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    """Per setting label: total file bytes and logical bytes over ``corpora`` (whole corpora only)."""
    totals: dict[str, dict[str, Any]] = {}
    for r in results:
        if r["group"] is not None or r["corpus"] not in corpora or r["setting"].get("index", "off") != "off":
            continue  # the default is chosen on storage alone; search costs the same rows whatever it is
        t = totals.setdefault(
            r["setting"]["label"],
            {"setting": r["setting"], "file_bytes": 0, "logical_bytes": 0, "corpora": []},
        )
        t["file_bytes"] += r["file_bytes"]
        t["logical_bytes"] += r["logical_bytes"]
        t["corpora"].append(r["corpus"])
    return {k: v for k, v in totals.items() if sorted(v["corpora"]) == sorted(corpora)}


def _setting_from(described: dict[str, Any]) -> Setting:
    return Setting(
        described["chunking"],
        described["size"],
        described["level"],
        described["dictionary"],
        described.get("index", "off"),
    )


def _speed(timed: list[dict[str, Any]], label: str, corpora: tuple[str, ...]) -> float | None:
    rows = [
        r for r in timed if r["setting"]["label"] == label and r["group"] is None and r["corpus"] in corpora
    ]
    if len(rows) != len(corpora):
        return None
    seconds = sum(r["ingest_seconds"] for r in rows)
    return sum(r["logical_bytes"] for r in rows) / seconds / 1e6 if seconds else None


def choose_default(top: list[Setting], speeds: dict[str, float | None]) -> tuple[Setting, str]:
    """The fixed rule: the smallest setting wins unless it ingests more than 2 times slower than the
    runner-up (``top`` is ordered smallest first; ``speeds`` are ingest MB/s)."""
    chosen = top[0]
    reason = "smallest total stored size across the text corpora"
    if len(top) < 2:
        return chosen, reason
    first, second = speeds.get(top[0].label), speeds.get(top[1].label)
    if first and second and second > 2 * first:
        return top[1], (
            f"the smallest ({top[0].label}) ingests {second / first:.1f} times slower than the runner-up, "
            "more than the 2x allowed, so the runner-up wins"
        )
    if first and second:
        reason += f"; the runner-up ({top[1].label}) is {second / first:.2f} times as fast, within 2x"
    return chosen, reason


def run_suite(
    repo: Path,
    out_dir: Path,
    *,
    smoke: bool = False,
    workers: int | None = None,
    repeats: int = 3,
    machine: str = "local",
    log: Callable[[str], None] = print,
) -> tuple[Path, Path, bool]:
    """Run everything and write ``<date>-<machine>.json`` and ``.md`` into ``out_dir``. Returns the two
    paths and whether every item rebuilt exactly."""
    from .report import render

    scale = SMOKE if smoke else FULL
    grid: Grid = SMOKE_GRID if smoke else FULL_GRID
    workers = workers or default_workers()
    repo = repo.resolve()
    info = context(repo, machine, workers, repeats, "smoke" if smoke else "full")
    corpora: dict[str, Corpus] = {}
    for name in ALL_CORPORA:
        log(f"building corpus {name}")
        corpora[name] = corpora_mod.build(name, repo, scale)
    with tempfile.TemporaryDirectory(prefix="orbis-bench-corpora-") as tmp:
        folder = Path(tmp)
        files = {name: save_corpus(c, folder) for name, c in corpora.items()}

        log("baselines")
        base_jobs: list[tuple[str, str | None]] = [(n, None) for n in ALL_CORPORA]
        base_jobs += [("notes", g) for g in NOTE_CLASSES]
        if workers <= 1:
            base = [_baselines_job(n, files[n], corpora[n].params, repo, g) for n, g in base_jobs]
        else:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(_baselines_job, n, files[n], corpora[n].params, repo, g) for n, g in base_jobs
                ]
                base = [f.result() for f in futures]

        settings = grid.settings()
        size_jobs = [Job(c, s) for c in TEXT_CORPORA for s in settings]
        size_jobs += [Job("notes", s, group=g) for g in NOTE_CLASSES for s in settings]
        size_jobs += [Job(c, v) for c in ALL_CORPORA for v in VARIANTS]
        size_jobs += [Job("notes", v, group=g) for g in NOTE_CLASSES for v in VARIANTS]
        size_jobs += [Job(c, SHIPPED) for c in ALL_CORPORA]
        size_jobs += [Job(c, SHIPPED_DICT) for c in ALL_CORPORA]
        size_jobs += [Job("notes", s, group=g) for g in NOTE_CLASSES for s in (SHIPPED, SHIPPED_DICT)]
        searched = (SHIPPED_SEARCH, SHIPPED_INDEXED)
        size_jobs += [Job(c, s) for c in ALL_CORPORA for s in searched]
        size_jobs += [Job("notes", s, group=g) for g in NOTE_CLASSES for s in searched]
        log(f"size runs: {len(set(size_jobs))} jobs on {workers} workers")
        sized = run_parallel(size_jobs, files, workers)

        totals = _totals(sized, TEXT_CORPORA)
        ranked = sorted(totals.values(), key=lambda t: (t["file_bytes"], t["setting"]["label"]))
        top = [_setting_from(t["setting"]) for t in ranked[:2]]
        timed_jobs = [Job(c, PRE_SWEEP_DEFAULT, timed=True) for c in ALL_CORPORA]
        timed_jobs += [Job(c, SHIPPED, timed=True) for c in ALL_CORPORA]
        compare = [Setting("cdc", 8 * KIB, level) for level in grid.levels]
        timed_jobs += [Job(c, s, timed=True) for c in TEXT_CORPORA for s in {*compare, *top}]
        timed_jobs += [Job(c, s, timed=True) for c in ALL_CORPORA for s in searched]
        timed_jobs += [Job("notes", s, group=g, timed=True) for g in NOTE_CLASSES for s in searched]
        log(f"timed runs: {len(set(timed_jobs))} jobs, {repeats} times each, one at a time")
        timed = run_timed(timed_jobs, files, repeats, durable=not smoke)
        log("forget cost with and without retiring a dictionary")
        forget_cost = measure_forget(
            load_corpus(files["notes"])[0], SHIPPED_DICT, folder, repeats, durable=not smoke
        )
        empty_bytes = empty_file_bytes(folder)

    speeds = {s.label: _speed(timed, s.label, TEXT_CORPORA) for s in top}
    chosen, reason = choose_default(top, speeds)
    notes_best = min(
        (
            r
            for r in sized
            if r["corpus"] == "notes" and r["group"] is None and r["setting"]["chunking"] == "cdc"
        ),
        key=lambda r: (r["file_bytes"], r["setting"]["label"]),
    )
    every = sized + timed
    failures = sum(r["rebuild_failures"] for r in every)
    checked = sum(r["stored_versions"] for r in every)
    results: dict[str, Any] = {
        "schema": SCHEMA,
        "context": info,
        "plan": "docs/milestone-3.md",
        "expectations_file": "evaluations/memory/expectations.md",
        "grid": {
            "sizes_kib": list(grid.sizes_kib),
            "levels": list(grid.levels),
            "dictionaries": list(grid.dictionaries),
        },
        "pre_sweep_default": PRE_SWEEP_DEFAULT.describe(),
        "shipped": SHIPPED.describe(),
        "corpora": {n: c.summary() for n, c in corpora.items()},
        "note_groups": [g for g, _, _ in NOTE_GROUPS],
        "note_subgroups": [g for g, _, _ in NOTE_SUBGROUPS],
        "shipped_with_dictionary": SHIPPED_DICT.describe(),
        "search_settings": {"auto": SHIPPED_SEARCH.describe(), "always": SHIPPED_INDEXED.describe()},
        "search_index": {
            "index_above_bytes": INDEX_ABOVE_BYTES,
            "index_below_bytes": INDEX_ABOVE_BYTES // 2,
            "notes_goal": NOTES_SEARCH_GOAL,
        },
        "empty_file_bytes": empty_bytes,
        "forget_cost": forget_cost,
        "baseline_descriptions": DESCRIPTIONS,
        "baselines": base,
        "runs": every,
        "sweep_totals": ranked,
        "default_choice": {
            "rule": (
                "the setting with the smallest total stored size across the text corpora "
                f"({', '.join(TEXT_CORPORA)}), unless it ingests more than 2 times slower than the "
                "runner-up, in which case the faster one wins"
            ),
            "candidates": [s.describe() for s in top],
            "ingest_mb_per_s": speeds,
            "chosen": chosen.describe(),
            "reason": reason,
            "best_for_notes_alone": notes_best["setting"],
        },
        "exact_rebuild": {"versions_checked": checked, "failures": failures},
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{info['date']}-{machine}"
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    import json

    json_path.write_text(json.dumps(results, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render(results, json_path.name), encoding="utf-8")
    log(f"wrote {json_path} and {md_path}")
    if sys.stdout is not None:
        sys.stdout.flush()
    return json_path, md_path, failures == 0
