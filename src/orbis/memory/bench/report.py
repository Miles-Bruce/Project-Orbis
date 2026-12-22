"""The Markdown report made from a results file, including the check of every expectation in
evaluations/memory/expectations.md (written before the first run). Words like "wide margin" or "close" in
the expectations are read as the numbers given next to each check, and the report says so."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .corpora import ALL_CORPORA, TEXT_CORPORA

BASELINE_ORDER = (
    "gzip-per-file",
    "zstd3-per-file",
    "zstd19-per-file",
    "tar-gzip",
    "tar-zstd3",
    "tar-zstd19",
    "tar-zstd19-long",
    "git-pack",
)
VARIANT_LABELS = (
    ("cdc-8k-raw", "Dedup only (no compression)"),
    ("fixed-8k-z3", "Fixed-size 8 KiB pieces + zstd 3"),
    ("cdc-8k-z3", "Content-defined pieces + zstd 3"),
    ("cdc-8k-z3-dict", "Content-defined + zstd 3 + dictionary"),
)


def pct(value: float | None, digits: int = 1) -> str:
    return "n/a" if value is None else f"{100 * value:.{digits}f}%"


def mb(value: float | None) -> str:
    return "n/a" if value is None else f"{value / 1e6:,.2f}"


def num(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:,.{digits}f}"


def find(
    results: dict[str, Any], corpus: str, label: str, group: str | None = None, timed: bool | None = None
) -> dict[str, Any] | None:
    for r in results["runs"]:
        same = r["corpus"] == corpus and r["group"] == group and r["setting"]["label"] == label
        if same and (timed is None or r["timed"] == timed):
            found: dict[str, Any] = r
            return found
    return None


def base(results: dict[str, Any], corpus: str, group: str | None = None) -> dict[str, int]:
    for b in results["baselines"]:
        if b["corpus"] == corpus and b["group"] == group:
            return dict(b["sizes"])
    return {}


def savings(stored: float | None, logical: float | None) -> float | None:
    return None if stored is None or not logical else 1 - stored / logical


def mbps(r: dict[str, Any] | None, key: str) -> float | None:
    if r is None or not r.get(key):
        return None
    return float(r["logical_bytes"]) / float(r[key]) / 1e6


# --------------------------------------------------------------------------------- expectations


def _held(ok: bool | None) -> str:
    return {True: "**held**", False: "**did not hold**", None: "not measured"}[ok]


def expectations(results: dict[str, Any]) -> list[dict[str, Any]]:
    """Each expectation, what was measured, and whether it held."""
    out: list[dict[str, Any]] = []

    def check(text: str, measured: str, ok: bool | None) -> None:
        out.append({"expectation": text, "measured": measured, "held": ok})

    default = results["pre_sweep_default"]["label"]

    def sav(corpus: str, label: str = default, group: str | None = None) -> float | None:
        r = find(results, corpus, label, group)
        return r["savings"] if r else None

    def bsav(corpus: str, name: str, group: str | None = None) -> float | None:
        b = base(results, corpus, group)
        return savings(b.get(name), b.get("raw"))

    def between(value: float | None, low: float, high: float) -> bool | None:
        return None if value is None else low <= value <= high

    def gap(a: float | None, b: float | None) -> float | None:
        return None if a is None or b is None else a - b

    s = sav("orbis-history")
    check("`orbis-history`: savings at least 90%", pct(s), between(s, 0.90, 1))
    g = gap(s, bsav("orbis-history", "zstd3-per-file"))
    check(
        "`orbis-history`: beats zstd per file by a wide margin (read as: at least 20 points)",
        f"{num(None if g is None else 100 * g, 1)} points ahead of zstd 3 per file",
        None if g is None else g >= 0.20,
    )
    for name, what in (("git-pack", "git's packed size"), ("tar-zstd19-long", "tar + zstd 19 long-distance")):
        b = bsav("orbis-history", name)
        check(
            f"`orbis-history`: loses to {what}",
            f"store {pct(s)}, {what} {pct(b)}",
            None if s is None or b is None else s < b,
        )
    s = sav("python-stdlib")
    check("`python-stdlib`: savings 60% to 75%", pct(s), between(s, 0.60, 0.75))
    b = bsav("python-stdlib", "zstd3-per-file")
    check(
        "`python-stdlib`: loses to zstd per file (level 3)",
        f"store {pct(s)}, zstd 3 per file {pct(b)}",
        None if s is None or b is None else s < b,
    )
    g = gap(bsav("python-stdlib", "tar-zstd19"), s)
    check(
        "`python-stdlib`: loses to tar + zstd 19 by at least 5 points",
        f"{num(None if g is None else 100 * g, 1)} points behind",
        None if g is None else g >= 0.05,
    )
    s = sav("edits")
    check("`edits`: savings at least 85%", pct(s), between(s, 0.85, 1))
    g = gap(s, sav("edits", "fixed-8k-z3"))
    check(
        "`edits`: content-defined pieces beat fixed-size pieces by at least 30 points",
        f"{num(None if g is None else 100 * g, 1)} points",
        None if g is None else g >= 0.30,
    )
    s = sav("traces")
    check("`traces`: savings 70% to 95%", pct(s), between(s, 0.70, 0.95))
    g = gap(bsav("traces", "tar-zstd3"), s)
    check(
        "`traces`: close to tar + zstd, maybe a little worse (read as: at most 10 points worse than tar "
        "+ zstd 3)",
        f"{num(None if g is None else 100 * g, 1)} points behind tar + zstd 3",
        None if g is None else g <= 0.10,
    )
    s = sav("random")
    check("`random`: savings between -2% and 0%", pct(s, 2), between(s, -0.02, 0))
    check("`random`: never below -5%", pct(s, 2), None if s is None else s >= -0.05)
    s = sav("precompressed")
    check("`precompressed`: savings between -3% and +5%", pct(s, 2), between(s, -0.03, 0.05))
    s = sav("notes")
    check("`notes`: savings between -40% and +45%", pct(s), between(s, -0.40, 0.45))
    b = bsav("notes", "tar-zstd3")
    check("`notes`: tar + zstd of all versions saves 60% or more", pct(b), between(b, 0.60, 1))
    check(
        "`notes`: the store loses to tar + zstd of all versions",
        f"store {pct(s)}, tar + zstd 3 {pct(b)}",
        None if s is None or b is None else s < b,
    )
    b = bsav("notes", "zstd3-per-file")
    check(
        "`notes`: the store loses to zstd per note",
        f"store {pct(s)}, zstd 3 per note {pct(b)}",
        None if s is None or b is None else s < b,
    )
    r = find(results, "notes", default)
    d = r["dedup_ratio"] if r else None
    check("`notes`: dedup ratio at most 1.15", num(d, 3), None if d is None else d <= 1.15)
    groups = results["note_groups"]
    s = sav("notes", default, groups[0])
    check(
        f"`notes` {groups[0]}: negative or near-zero savings (read as: at most +5%)",
        pct(s),
        None if s is None else s <= 0.05,
    )
    s = sav("notes", default, groups[-1])
    check(f"`notes` {groups[-1]}: savings 20% to 50%", pct(s), between(s, 0.20, 0.50))
    overhead = (r["file_bytes"] - r["piece_bytes"]) / r["versions"] if r else None
    check(
        "`notes`: about 100 to 250 bytes of overhead per stored version",
        f"{num(overhead, 0)} bytes",
        between(overhead, 100, 250),
    )
    small = [sav("notes", f"cdc-{k}k-z3") for k in (1, 2)]
    eight = sav("notes")
    best_small = max((v for v in small if v is not None), default=None)
    check(
        "`notes`: 1 and 2 KiB pieces don't rescue small notes (read as: no more than 2 points better "
        "than 8 KiB)",
        f"best of 1 and 2 KiB {pct(best_small)}, 8 KiB {pct(eight)}",
        None if best_small is None or eight is None else best_small <= eight + 0.02,
    )
    g = gap(sav("notes", f"{default}-dict"), eight)
    check(
        "`notes`: a zstd dictionary adds 10 to 25 points",
        f"{num(None if g is None else 100 * g, 1)} points",
        between(g, 0.10, 0.25),
    )
    worse = []
    measured_any = False
    for corpus in TEXT_CORPORA:
        if corpus == "edits":
            continue
        ref = find(results, corpus, default)
        for k in (1, 2):
            r_small = find(results, corpus, f"cdc-{k}k-z3")
            if ref and r_small:
                measured_any = True
                worse.append(r_small["file_bytes"] > ref["file_bytes"])
    check(
        "Sweep: 1 and 2 KiB pieces are worse in total stored size than 8 KiB on every text corpus except "
        "possibly `edits` (zstd 3, no dictionary)",
        f"worse in {sum(worse)} of {len(worse)} comparisons",
        all(worse) if measured_any else None,
    )
    chosen = results["default_choice"]["chosen"]
    check(
        "Sweep: the chosen default is the 8 or 16 KiB average",
        chosen["label"],
        chosen["chunking"] == "cdc" and chosen["size"] in (8 * 1024, 16 * 1024),
    )
    totals = {t["setting"]["label"]: t for t in results["sweep_totals"]}
    t3, t19 = totals.get("cdc-8k-z3"), totals.get("cdc-8k-z19")
    g = (
        savings(t19["file_bytes"], t19["logical_bytes"]) - savings(t3["file_bytes"], t3["logical_bytes"])  # type: ignore[operator]
        if t3 and t19
        else None
    )
    check(
        "Sweep: zstd 19 saves a few more points than zstd 3 (read as: 1 to 10 points, text corpora, 8 KiB)",
        f"{num(None if g is None else 100 * g, 1)} points",
        between(g, 0.01, 0.10),
    )
    speed3 = _total_speed(results, "cdc-8k-z3")
    speed19 = _total_speed(results, "cdc-8k-z19")
    ratio = speed3 / speed19 if speed3 and speed19 else None
    check(
        "Sweep: zstd 19 ingests several times slower than zstd 3 (read as: at least 2 times)",
        f"{num(ratio)} times slower",
        None if ratio is None else ratio >= 2,
    )
    check(
        "Sweep: the 2x speed rule keeps level 3 or 9", f"level {chosen['level']}", chosen["level"] in (3, 9)
    )
    rebuild = results["exact_rebuild"]
    check(
        "Exact rebuild: 100% of items on every corpus",
        f"{rebuild['versions_checked'] - rebuild['failures']:,} of {rebuild['versions_checked']:,} versions",
        rebuild["failures"] == 0,
    )
    speed = _total_speed(results, default)
    check(
        "Ingest: about 5 to 10 MB/s (text corpora, default settings)",
        f"{num(speed)} MB/s",
        between(speed, 5, 10),
    )
    rebuild_speed = _total_speed(results, default, "rebuild_seconds")
    check(
        "Rebuild: at least 50 MB/s (text corpora, default settings)",
        f"{num(rebuild_speed)} MB/s",
        None if rebuild_speed is None else rebuild_speed >= 50,
    )
    r = find(results, "notes", default, timed=True)
    median = r["read_median_ms"] if r else None
    check(
        "Reading one note: median under 5 ms", f"{num(median, 3)} ms", None if median is None else median < 5
    )
    for text in (
        "Keyword search, same-words questions: answer in the top 5 for at least 70%",
        "Keyword search, different-words questions: at most 40%",
        "Keyword ranking (BM25) beats the naive word-count baseline on both kinds",
    ):
        check(text, "measured in step 4 (search is not built yet)", None)
    return out


def _total_speed(results: dict[str, Any], label: str, key: str = "ingest_seconds") -> float | None:
    rows = [find(results, c, label, timed=True) for c in TEXT_CORPORA]
    if any(r is None for r in rows):
        return None
    seconds = sum(r[key] for r in rows if r)
    return sum(r["logical_bytes"] for r in rows if r) / seconds / 1e6 if seconds else None


# ------------------------------------------------------------------------------------- rendering


def _table(header: list[str], rows: list[list[str]]) -> Iterator[str]:
    yield "| " + " | ".join(header) + " |"
    yield "|" + "|".join("---" if i == 0 else "---:" for i in range(len(header))) + "|"
    for row in rows:
        yield "| " + " | ".join(row) + " |"


def shipped_label(results: dict[str, Any]) -> str:
    """The setting the store ships with. Older results files don't record it: there it is the chosen
    default without a dictionary (the store couldn't train one by itself yet)."""
    if "shipped" in results:
        return str(results["shipped"]["label"])
    return str(results["default_choice"]["chosen"]["label"]).removesuffix("-dict")


def render(results: dict[str, Any], json_name: str, note: str | None = None) -> str:
    ctx = results["context"]
    default = results["pre_sweep_default"]["label"]
    lines: list[str] = [
        f"# Memory store benchmark results: {ctx['date']}, {ctx['machine']}",
        "",
        f"> Made from [{json_name}]({json_name}) by `python -m orbis.memory.bench`. Plan: "
        "[milestone-3.md](../../../docs/milestone-3.md). Expectations, written before this run: "
        "[expectations.md](../expectations.md). Timings are true only for this machine.",
        "",
        *([f"> **Note:** {note}", ""] if note else []),
        f"- **Machine:** {ctx['machine']} ({ctx['os']}, {ctx['processor']}, {ctx['cpu_count']} logical CPUs)",
        f"- **Python** {ctx['python']}, **zstd** {ctx['zstd']}, **SQLite** {ctx['sqlite']}",
        f"- **ORBIS** {ctx['orbis_version']}, commit `{ctx['orbis_commit'][:7]}`"
        + ("" if ctx["orbis_tree_clean"] else " (with uncommitted changes)"),
        f"- **Timings:** median of {ctx['timing_repeats']} run(s), one at a time. Size-only runs used "
        f"{ctx['parallel_workers']} parallel workers and skipped SQLite's syncing to disk (the file comes "
        "out "
        "the same); their timings are not shown.",
        f"- **Scale:** {ctx['scale']}"
        + (
            ""
            if ctx["timed_runs_durable"]
            else " (timed runs skipped the disk sync too: timings mean nothing)"
        ),
        "",
        "**Savings** = 1 - stored bytes / logical bytes, where stored bytes is the size of the "
        "`memory.db` file "
        "after `VACUUM` (every index, manifest, dictionary and page overhead included). Negative means "
        "the store "
        "is bigger than the input. **Dedup ratio** = logical bytes / unique piece bytes; **compression "
        "ratio** = "
        "unique piece bytes / stored piece bytes.",
        "",
    ]
    rebuild = results["exact_rebuild"]
    ok = rebuild["failures"] == 0
    lines += [
        "## Exact rebuild",
        "",
        (
            f"**{rebuild['versions_checked']:,} of {rebuild['versions_checked']:,} stored versions rebuilt "
            "exactly** (SHA-256 compared with the original) across every run below."
            if ok
            else f"**FAILED: {rebuild['failures']} of {rebuild['versions_checked']:,} versions did not "
            "rebuild "
            "exactly. These results must not be used.**"
        ),
        "",
        f"## Per corpus, default settings ({default}: pieces of 2, 8 and 64 KiB min, average and max; "
        "zstd 3)",
        "",
    ]
    lines += _corpus_table(results, default)
    shipped = shipped_label(results)
    lines += [
        "",
        f"## Per corpus, the settings the store ships with ({shipped})",
        "",
        "These are the defaults `orbis memory` uses after this run's sweep. Where this run didn't measure a "
        "corpus or a timing at these settings, the table says so; the numbers above are unchanged.",
        "",
    ]
    lines += _corpus_table(results, shipped)
    lines += [
        "",
        "Ingest is the whole store, as an agent or the owner would see it: the secret check, chunking, "
        "hashing, "
        "compression and one durable SQLite transaction per stored version (it waits for the disk). "
        '"Chunker alone" is cutting the same data into pieces and nothing else.',
        "",
        "What each corpus is:",
        "",
    ]
    for c in ALL_CORPORA:
        info = results["corpora"][c]
        left = info["left_out_for_key_shapes"]
        extra = (
            f" {left} item(s) were left out because they contain an API-key shape, which the store refuses."
            if left
            else ""
        )
        lines.append(f"- `{c}`: {info['description']}{extra}")
    lines += ["", "## Against the baselines (savings; the store at default settings)", ""]
    rows = []
    for c in ALL_CORPORA:
        b = base(results, c)
        r = find(results, c, default)
        if not b or r is None:
            continue
        losses = [n for n in BASELINE_ORDER if n in b and b[n] < r["file_bytes"]]
        rows.append(
            [f"`{c}`", f"**{pct(r['savings'])}**"]
            + [pct(savings(b.get(n), b["raw"])) if n in b else "" for n in BASELINE_ORDER]
            + [", ".join(losses) or "none"]
        )
    lines += list(_table(["Corpus", "Store", *BASELINE_ORDER, "Store loses to"], rows))
    lines += ["", "Baselines:", ""]
    described = results["baseline_descriptions"]
    lines += [f"- `{n}`: {described[n]}" for n in BASELINE_ORDER if n in described]
    lines += ["", "## What each part adds (savings)", ""]
    rows = []
    for c in ALL_CORPORA:
        cells = []
        for label, _ in VARIANT_LABELS:
            r = find(results, c, label)
            cells.append(pct(r["savings"]) if r else "")
        rows.append([f"`{c}`", *cells])
    lines += list(_table(["Corpus", *[t for _, t in VARIANT_LABELS]], rows))
    lines += _notes_section(results)
    lines += _shrink_section(results)
    lines += _search_section(results)
    lines += _sweep_section(results)
    lines += ["", "## Expectations, checked", ""]
    lines += list(
        _table(
            ["Expectation (from expectations.md)", "Measured", "Result"],
            [[e["expectation"], e["measured"], _held(e["held"])] for e in expectations(results)],
        )
    )
    lines += [
        "",
        "## Limits of these numbers",
        "",
        "- Timings are for this one machine and change with load, power settings and temperature.",
        "- The `traces` corpus is made fresh for each run, so its timestamps and run IDs (and so its sizes) "
        "differ slightly from run to run.",
        "- `orbis-history` is small (one repository's short history) and is the best case for deduplication; "
        "a larger multi-release codebase would be a fairer test but needs a download.",
        "- With a dictionary, the first 10% of each corpus is stored first, the dictionary is trained on "
        "those "
        "pieces (about 1/50 of their size, 1 to 64 KiB), and the rest is stored with it. Its bytes are "
        "in the "
        "file size.",
        "- `python-stdlib` and `precompressed` depend on the Python version running the suite.",
    ]
    missing = sorted(
        {
            (
                r["corpus"] + (f" ({r['group']})" if r["group"] else ""),
                r["setting"]["label"],
                r["dictionary"].get("error", "not trained"),
            )
            for r in results["runs"]
            if r["setting"]["dictionary"] and not r["dictionary"]["used"]
        }
    )
    if missing:
        lines += [
            '- **No dictionary could be trained** in these runs, so their "-dict" numbers are really without '
            "one:",
            *[f"  - `{c}`, `{label}`: {why}" for c, label, why in missing],
        ]
    lines.append("")
    return "\n".join(lines)


CORPUS_HEADER = [
    "Corpus",
    "Versions",
    "Logical MB",
    "Stored MB",
    "Savings",
    "Dedup",
    "Compression",
    "Ingest MB/s",
    "Chunker alone MB/s",
    "Rebuild MB/s",
    "One read ms (median / p95)",
]


def _corpus_table(results: dict[str, Any], label: str) -> list[str]:
    """One row per corpus at ``label``. Timings come only from timed runs; size-only runs' timings were
    measured under parallel load without disk syncing, so they are shown as not timed."""
    rows = []
    untimed = "not timed in this run"
    for c in ALL_CORPORA:
        info = results["corpora"][c]
        timed = find(results, c, label, timed=True)
        r = timed or find(results, c, label)
        if r is None:
            rows.append([f"`{c}`", f"{info['versions']:,}", "not measured in this run", *[""] * 8])
            continue
        speed = [
            num(mbps(r, "ingest_seconds")),
            num(mbps(r, "chunk_seconds")),
            num(mbps(r, "rebuild_seconds")),
            f"{num(r['read_median_ms'], 2)} / {num(r['read_p95_ms'], 2)}",
        ]
        rows.append(
            [
                f"`{c}`",
                f"{info['versions']:,}",
                mb(r["logical_bytes"]),
                mb(r["file_bytes"]),
                f"**{pct(r['savings'])}**",
                num(r["dedup_ratio"]),
                num(r["compression_ratio"]),
                *(speed if timed else [untimed, "", "", ""]),
            ]
        )
    return list(_table(CORPUS_HEADER, rows))


def _dedup_sentence(results: dict[str, Any], label: str, what: str) -> str | None:
    r = find(results, "notes", label)
    if r is None or not r["dedup_ratio"]:
        return None
    dedup = float(r["dedup_ratio"])
    shared = 100 * (1 - 1 / dedup)
    verdict = "deduplication does not help small notes" if dedup < 1.15 else "deduplication helps small notes"
    return (
        f"At {what} (`{label}`), {verdict}: the dedup ratio is {dedup:.3f}, so {shared:.1f}% of the bytes "
        f"were repeats the store could share, and the savings are {pct(r['savings'])}."
    )


def _notes_section(results: dict[str, Any]) -> list[str]:
    default = results["pre_sweep_default"]["label"]
    groups = results["note_groups"]
    r = find(results, "notes", default)
    lines = ["", "## Small notes (`notes`), reported separately", ""]
    if r is None:
        return lines
    shipped = shipped_label(results)
    sentences = [_dedup_sentence(results, default, "the default before the sweep, 8 KiB pieces")]
    if shipped != default:
        sentences.append(_dedup_sentence(results, shipped, "the settings the store ships with"))
    lines += [
        "**Whether deduplication helps small notes depends on the piece size.** "
        + " ".join(x for x in sentences if x)
        + " A note smaller than one piece is stored whole again each time it changes; smaller pieces let "
        "the unchanged parts of an edited note be shared.",
        "",
    ]
    per = (r["file_bytes"] - r["piece_bytes"]) / r["versions"] if r["versions"] else 0
    lines += [
        f"All overhead is counted: the file is {mb(r['file_bytes'])} MB for {r['versions']:,} stored "
        "versions "
        f"(average {r['logical_bytes'] / r['versions']:,.0f} bytes each); everything other than piece data "
        f"(manifests, indexes, names, page slack) comes to **{per:,.0f} bytes per version**.",
        "",
        "Each size class below is stored in its own file, so its overhead is its own.",
        "",
    ]
    groups = [*groups, *results.get("note_subgroups", [])]  # subgroups lie inside a group
    header = ["Setting", "All notes", "Dedup", "Overhead per version (bytes)", *groups]
    rows = []
    labels = sorted(
        {
            x["setting"]["label"]
            for x in results["runs"]
            if x["corpus"] == "notes" and x["group"] is None and x["setting"].get("index", "off") == "off"
        },
        key=lambda label: _sort_key(results, label),
    )
    for label in labels:
        whole = find(results, "notes", label)
        if whole is None:
            continue
        cells = []
        for g in groups:
            x = find(results, "notes", label, g)
            cells.append(pct(x["savings"]) if x else "")
        over = (whole["file_bytes"] - whole["piece_bytes"]) / whole["versions"]
        rows.append(
            [f"`{label}`", pct(whole["savings"]), num(whole["dedup_ratio"], 3), f"{over:,.0f}", *cells]
        )
    for name in ("zstd3-per-file", "zstd19-per-file", "tar-zstd3", "tar-zstd19"):
        cells = []
        for g in groups:
            b = base(results, "notes", g)
            cells.append(pct(savings(b.get(name), b.get("raw"))) if b else "")
        b = base(results, "notes")
        rows.append([f"baseline `{name}`", pct(savings(b.get(name), b.get("raw"))), "", "", *cells])
    lines += list(_table(header, rows))
    best = results["default_choice"]["best_for_notes_alone"]
    lines += ["", f"Best setting for notes alone: `{best['label']}`."]
    return lines


def _shrink_section(results: dict[str, Any]) -> list[str]:
    """The shrink round's goal and the cost of part 3 (results files written after the shrink round)."""
    if "note_subgroups" not in results:
        return []
    shipped = shipped_label(results)
    with_dict = results["shipped_with_dictionary"]["label"]
    empty = results["empty_file_bytes"]
    groups, subgroups = results["note_groups"], results["note_subgroups"]
    small = {groups[0], *subgroups}  # the classes under 1 KB, which the goal is about
    lines = [
        "",
        "## Shrink round: small notes against their raw size",
        "",
        "Goal, set before this run: notes under 1 KB take no more space than raw, at the settings the "
        f"store ships with (`{shipped}`, no dictionary). The test is the whole file: stored bytes per "
        "version must be at most raw bytes per version. Each class is stored in a file of its own. A "
        f"store file holding nothing is {empty:,} bytes (the schema and empty indexes); it is part of "
        "every file, and the column without it shows the cost per note once a store holds anything else.",
        "",
    ]
    header = [
        "Notes",
        "Versions",
        "Raw bytes per version",
        f"`{shipped}` per version",
        "Without the empty file",
        "Savings",
        "Goal",
        f"`{with_dict}` per version",
        "Savings",
    ]
    rows = []
    for group in [None, *groups, *subgroups]:
        r = find(results, "notes", shipped, group)
        if r is None or not r["versions"]:
            continue
        d = find(results, "notes", with_dict, group)
        versions = r["versions"]
        goal = ("met" if r["file_bytes"] <= r["logical_bytes"] else "missed") if group in small else ""
        rows.append(
            [
                group or "all notes",
                f"{versions:,}",
                f"{r['logical_bytes'] / versions:,.0f}",
                f"{r['file_bytes'] / versions:,.0f}",
                f"{(r['file_bytes'] - empty) / versions:,.0f}",
                pct(r["savings"]),
                goal,
                f"{d['file_bytes'] / versions:,.0f}" if d else "n/a",
                pct(d["savings"]) if d else "n/a",
            ]
        )
    lines += list(_table(header, rows))
    fc = results.get("forget_cost") or {}
    lines += ["", "**What a dictionary adds to the cost of forget.**"]
    if "error" in fc or "retires_dictionary" not in fc:
        lines[-1] += f" Not measured: {fc.get('error', 'no result')}."
        return lines
    keep, retire = fc["keeps_dictionary"], fc["retires_dictionary"]
    before, after = retire["file_bytes_before"], retire["file_bytes_after"]
    grew = after / before - 1 if before else None
    lines[-1] += (
        f" All notes ({fc['versions']:,} versions) stored with `{with_dict}`, the dictionary "
        f"({fc['dictionary_bytes']:,} bytes) trained on the first 10%. Forgetting a note stored after "
        f"training took {1000 * keep['seconds']:,.0f} ms. Forgetting a note the dictionary learned from took "
        f"{1000 * retire['seconds']:,.0f} ms: the dictionary was retired and "
        f"{retire['recompressed_pieces']:,} pieces and notes ({mb(retire['recompressed_bytes'])} MB before "
        "compression) were recompressed without it, and the file grew from "
        f"{retire['file_bytes_before']:,} to {retire['file_bytes_after']:,} bytes "
        f"({'+' if grew and grew > 0 else ''}{pct(grew)}) until a new dictionary is trained. "
        "Both times include "
        f"the `VACUUM` every forget runs; median of {fc['repeats']} run(s)"
        + ("." if fc.get("durable") else ", without the disk sync (timings mean little).")
    )
    return lines


def _over(stored: float, base: float) -> str:
    return f"{stored:,.0f} ({'+' if stored >= base else ''}{pct(stored / base - 1 if base else None)})"


def _search_section(results: dict[str, Any]) -> list[str]:
    """What keyword search costs in space and time (results files written after the index round)."""
    if "search_settings" not in results:
        return []
    off = shipped_label(results)
    auto, always = results["search_settings"]["auto"]["label"], results["search_settings"]["always"]["label"]
    info = results["search_index"]
    goal = info["notes_goal"]
    groups, subgroups = results["note_groups"], results["note_subgroups"]
    small = {groups[0], *subgroups}
    lines = [
        "",
        "## Search: what it costs",
        "",
        f"The shipped settings three ways: search off (`{off}`), search as shipped (`{auto}`), and a stored "
        f"index forced at any size (`{always}`). As shipped, a scope is searched by reading its text until "
        f"it holds {info['index_above_bytes'] // 1024:,} KiB of latest text; above that it gets a stored "
        f"index, which is dropped again below {info['index_below_bytes'] // 1024:,} KiB. Each line is one "
        "scope in a file of its own. Sizes are whole files after `VACUUM`, per stored version, against "
        "search off. Search times are the median of 20 two-word searches (top 10) from timed runs.",
        "",
        f"Goal, written down before this run: with search on, notes under 1 KB take no more than "
        f"{goal:.0%} above their raw size (whole file per version against raw bytes per version). The other "
        "half of the goal, an index of at most 50% on the docs, is checked in the search results file.",
        "",
    ]
    header = [
        "Data",
        "Versions",
        "Raw per version",
        "Search off",
        "As shipped",
        "Searched by",
        "Stored index forced",
        "Search ms as shipped / forced",
        "Goal (as shipped / forced)",
    ]
    rows = []
    places = [(c, None) for c in ALL_CORPORA] + [("notes", g) for g in [*groups, *subgroups]]
    for corpus, group in places:
        r0, r1, r2 = (find(results, corpus, label, group) for label in (off, auto, always))
        if r0 is None or r1 is None or r2 is None or not r0["versions"]:
            continue
        t1, t2 = (find(results, corpus, label, group, timed=True) for label in (auto, always))
        v = r0["versions"]
        raw = r0["logical_bytes"] / v
        cells = [r0["file_bytes"] / v, r1["file_bytes"] / v, r2["file_bytes"] / v]
        verdict = ""
        if group in small:
            verdict = " / ".join(
                "met" if c <= raw * (1 + goal) else "**missed**" for c in (cells[1], cells[2])
            )
        rows.append(
            [
                f"`{corpus}` {group}" if group else f"`{corpus}`",
                f"{v:,}",
                f"{raw:,.0f}",
                f"{cells[0]:,.0f}",
                _over(cells[1], cells[0]),
                "stored index" if r1["search_indexed"] else "reading",
                _over(cells[2], cells[0]),
                " / ".join(num(t["search_median_ms"] if t else None, 1) for t in (t1, t2)),
                verdict,
            ]
        )
    lines += list(_table(header, rows))
    speeds = []
    for c in TEXT_CORPORA:
        a, b = find(results, c, off, timed=True), find(results, c, auto, timed=True)
        if a and b:
            speeds.append(f"`{c}` {num(mbps(a, 'ingest_seconds'))} → {num(mbps(b, 'ingest_seconds'))}")
    if speeds:
        lines += ["", f"Ingest MB/s, search off → as shipped (timed): {'; '.join(speeds)}."]
    return lines


def _sort_key(results: dict[str, Any], label: str) -> tuple[Any, ...]:
    for r in results["runs"]:
        if r["setting"]["label"] == label:
            s = r["setting"]
            return (s["chunking"] != "cdc", s["size"], s["level"] or 0, s["dictionary"])
    return (True, 0, 0, False)


def _sweep_section(results: dict[str, Any]) -> list[str]:
    choice = results["default_choice"]
    lines = [
        "",
        "## Chunk size, zstd level and dictionary sweep (total over the text corpora)",
        "",
        f"Rule, fixed before the sweep: {choice['rule']}.",
        "",
    ]
    rows = []
    for t in results["sweep_totals"]:
        label = t["setting"]["label"]
        cells = []
        for c in TEXT_CORPORA:
            r = find(results, c, label)
            cells.append(pct(r["savings"]) if r else "")
        rows.append(
            [f"`{label}`", mb(t["file_bytes"]), pct(savings(t["file_bytes"], t["logical_bytes"])), *cells]
        )
    lines += list(
        _table(["Setting", "Total stored MB", "Total savings", *[f"`{c}`" for c in TEXT_CORPORA]], rows)
    )
    speeds = ", ".join(f"`{k}` {num(v)} MB/s" for k, v in choice["ingest_mb_per_s"].items())
    lines += [
        "",
        f"Ingest speed of the two smallest (text corpora, timed): {speeds}.",
        "",
        f"**Chosen default: `{choice['chosen']['label']}`** ({choice['reason']}).",
        "",
        "zstd level at 8 KiB pieces, timed (text corpora):",
        "",
    ]
    rows = []
    for t in results["sweep_totals"]:
        s = t["setting"]
        if s["chunking"] == "cdc" and s["size"] == 8 * 1024 and not s["dictionary"] and s["level"]:
            speed = _total_speed(results, s["label"])
            rebuild = _total_speed(results, s["label"], "rebuild_seconds")
            rows.append(
                [
                    f"`{s['label']}`",
                    pct(savings(t["file_bytes"], t["logical_bytes"])),
                    num(speed),
                    num(rebuild),
                ]
            )
    lines += list(_table(["Setting", "Total savings", "Ingest MB/s", "Rebuild MB/s"], sorted(rows)))
    return lines
