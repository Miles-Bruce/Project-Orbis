"""Keyword search quality (M3 step 4): the questions committed in evaluations/memory/search-questions.yaml
before any search code existed, asked of the memory store's keyword search and of a naive baseline.

The corpus is ORBIS's own Markdown docs at the questions' git tag (README.md, SECURITY.md, CONTRIBUTING.md
and docs/*.md), each stored as one item. A result is a hit if the unit it returns lies inside one of the
question's answer sections; a section runs from its heading to the next heading of the same or a higher
level, so it includes its subsections. Both rankings search the same units with the same words:

- ``bm25``: the store's ranking (BM25, k1 = 1.2, b = 0.75).
- ``count``: the naive baseline the plan names, counting how often the question's words occur in a unit.

"Beats" is fixed here, before the first run: a higher share of questions answered in the top 5, or the same
share and a higher mean reciprocal rank.
"""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from ..store import MemoryStore
from ..units import sections
from .corpora import git
from .suite import context

QUESTIONS = Path("evaluations") / "memory" / "search-questions.yaml"
SCOPE = "project:docs"
TOP = 5
RANKINGS = ("bm25", "count")
TOP_LEVEL = ("README.md", "SECURITY.md", "CONTRIBUTING.md")
ALL = 1_000_000  # a limit no corpus here reaches, so every matching unit is ranked
# The same docs three ways. These docs are far below INDEX_ABOVE_BYTES, so by default the store searches
# them by reading their text; index_above=0 forces the stored index; index_text=False turns search off.
MODES: dict[str, dict[str, object]] = {
    "reading": {},
    "stored_index": {"index_above": 0},
    "without_index": {"index_text": False},
}
DOCS_GOAL = 0.50  # the owner's goal, written down before the index round: the index adds at most 50%


def corpus(repo: Path, tag: str) -> list[tuple[str, bytes]]:
    names = git(repo, "ls-tree", "-r", "--name-only", tag, "--", *TOP_LEVEL, "docs/").decode().split("\n")
    wanted = [n for n in names if n in TOP_LEVEL or (n.startswith("docs/") and n.count("/") == 1)]
    return [(n, git(repo, "show", f"{tag}:{n}")) for n in sorted(wanted) if n.endswith(".md")]


def answer_ranges(files: dict[str, bytes], answers: list[dict[str, str]]) -> list[tuple[str, int, int]]:
    out = []
    for answer in answers:
        found = [s for s in sections(files[answer["file"]]) if s.title == answer["heading"]]
        if len(found) != 1:
            raise ValueError(
                f"answer heading {answer['heading']!r} found {len(found)} times in {answer['file']}"
            )
        out.append((answer["file"], found[0].start, found[0].end))
    return out


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ranks = [r["rank"] for r in rows]
    found = [r for r in ranks if r is not None]
    return {
        "questions": len(rows),
        "top5": sum(1 for r in found if r <= TOP),
        "top5_share": sum(1 for r in found if r <= TOP) / len(rows) if rows else None,
        "mrr": sum(1 / r for r in found) / len(rows) if rows else None,
        "mean_rank_when_found": sum(found) / len(found) if found else None,
        "not_found": len(ranks) - len(found),
    }


def beats(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return bool(a["top5"] > b["top5"] or (a["top5"] == b["top5"] and a["mrr"] > b["mrr"]))


def run(repo: Path, out_dir: Path, machine: str, log: Callable[[str], None] = print) -> tuple[Path, Path]:
    repo = repo.resolve()
    spec = yaml.safe_load((repo / QUESTIONS).read_text(encoding="utf-8"))
    files = dict(corpus(repo, spec["corpus_tag"]))
    log(f"{len(files)} docs at {spec['corpus_tag']}, {len(spec['questions'])} questions")
    rows: list[dict[str, Any]] = []
    answers: dict[str, list[list[tuple[str, int, int]]]] = {}
    sizes: dict[str, int] = {}
    with tempfile.TemporaryDirectory(prefix="orbis-search-") as tmp:
        for mode, options in MODES.items():
            path = Path(tmp) / f"m-{mode}.db"
            with MemoryStore(path, **options) as store:  # type: ignore[arg-type]
                for name, data in files.items():
                    store.add(SCOPE, name, data, source={"by": "benchmark"})
                store.vacuum()
                if mode == "without_index":
                    sizes[mode] = path.stat().st_size
                    continue
                if store.stats().scopes[0].search_indexed != (mode == "stored_index"):
                    raise RuntimeError(f"the {mode} store did not search the way it was set up to")
                answers[mode] = []
                for q in spec["questions"]:
                    for ranking in RANKINGS:
                        hits = store.search([SCOPE], q["question"], limit=ALL, ranking=ranking)
                        answers[mode].append([(h.name, h.start, h.end) for h in hits])
                        if mode != "reading":
                            continue
                        ranges = answer_ranges(files, q["answers"])
                        if ranking == RANKINGS[0]:
                            rows.append({"id": q["id"], "wording": q["wording"], "question": q["question"]})
                        rows[-1][ranking] = {
                            "rank": next(
                                (
                                    i + 1
                                    for i, h in enumerate(hits)
                                    if any(h.name == f and s <= h.start and h.end <= e for f, s, e in ranges)
                                ),
                                None,
                            ),
                            "top": [f"{h.name}:{h.start}-{h.end}" for h in hits[:TOP]],
                        }
            sizes[mode] = path.stat().st_size
    if answers["reading"] != answers["stored_index"]:
        raise RuntimeError("searching by reading and searching the stored index gave different results")
    summary = {
        ranking: {
            wording: _summary([{"rank": r[ranking]["rank"]} for r in rows if r["wording"] == wording])
            for wording in ("same", "different")
        }
        for ranking in RANKINGS
    }
    bm, naive = summary["bm25"], summary["count"]
    checks = [
        {
            "expectation": "Same-words questions: the answer is in the top 5 for at least 70% of them",
            "measured": bm["same"]["top5_share"],
            "held": bm["same"]["top5_share"] >= 0.70,
        },
        {
            "expectation": "Different-words questions: at most 40% (the expected weakness of keyword search)",
            "measured": bm["different"]["top5_share"],
            "held": bm["different"]["top5_share"] <= 0.40,
        },
        {
            "expectation": "Keyword ranking (BM25) beats the naive word-count baseline on both kinds",
            "measured": {w: [bm[w]["top5"], naive[w]["top5"]] for w in ("same", "different")},
            "held": beats(bm["same"], naive["same"]) and beats(bm["different"], naive["different"]),
        },
    ]
    results = {
        "schema": "orbis-memory-search/1",
        "context": context(repo, machine, 1, 1, "full"),
        "questions_file": QUESTIONS.as_posix(),
        "corpus_tag": spec["corpus_tag"],
        "docs": {name: len(data) for name, data in files.items()},
        "top": TOP,
        "beats_rule": "a higher top-5 share, or the same share and a higher mean reciprocal rank",
        "index_bytes": sizes,
        "same_results_both_ways": True,
        "docs_goal": {
            "goal": f"the search index adds at most {DOCS_GOAL:.0%} to the docs' store file",
            "measured": {m: sizes[m] / sizes["without_index"] - 1 for m in ("reading", "stored_index")},
            "held": {
                m: sizes[m] / sizes["without_index"] - 1 <= DOCS_GOAL for m in ("reading", "stored_index")
            },
        },
        "summary": summary,
        "expectations": checks,
        "questions": rows,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{results['context']['date']}-{machine}-search"
    json_path, md_path = out_dir / f"{stem}.json", out_dir / f"{stem}.md"
    json_path.write_text(json.dumps(results, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render(results, json_path.name), encoding="utf-8")
    log(f"wrote {json_path} and {md_path}")
    if sys.stdout is not None:
        sys.stdout.flush()
    return json_path, md_path


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def _num(x: float | None, digits: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{digits}f}"


def render(results: dict[str, Any], json_name: str) -> str:
    ctx = results["context"]
    s = results["summary"]
    size = results["index_bytes"]
    if "with_index" in size:  # results made before the index round (one way of searching)
        grow = size["with_index"] / size["without_index"] - 1
        size_line = (
            f"- **Index size:** the store file is {size['with_index']:,} bytes with the search index and "
            f"{size['without_index']:,} without, so the index adds {_pct(grow)} for these docs."
        )
    else:
        goal = results["docs_goal"]
        size_line = (
            f"- **Index size:** the store file is {size['without_index']:,} bytes with search off, "
            f"{size['reading']:,} searched by reading the text (the default at this size; "
            f"{_pct(goal['measured']['reading'])}), and {size['stored_index']:,} with a stored index "
            f"({_pct(goal['measured']['stored_index'])}). Goal, {goal['goal']}: "
            f"{'met' if goal['held']['reading'] else '**missed**'} by default, "
            f"{'met' if goal['held']['stored_index'] else '**missed**'} with a stored index.\n"
            "- **Both ways give the same results:** every question was asked both ways, and the run stops "
            "if any result differs. The ranks below are the same for both."
        )
    lines = [
        f"# Memory keyword search results: {ctx['date']}, {ctx['machine']}",
        "",
        f"> Made from [{json_name}]({json_name}) by `python -m orbis.memory.bench --search`. Questions, "
        f"committed before the search code: [search-questions.yaml](../search-questions.yaml). "
        "Expectations: [expectations.md](../expectations.md).",
        "",
        f"- **ORBIS** {ctx['orbis_version']}, commit `{ctx['orbis_commit'][:7]}`"
        + ("" if ctx["orbis_tree_clean"] else " (with uncommitted changes)"),
        f"- **Corpus:** {len(results['docs'])} Markdown docs at `{results['corpus_tag']}` "
        f"({sum(results['docs'].values()):,} bytes), one item each.",
        f"- A result is a hit if its unit lies inside an answer section (a section includes its "
        f"subsections). **Top {results['top']}** = the answer is among the first {results['top']} results. "
        "**MRR** = mean reciprocal rank (1 for first place, 1/2 for second, 0 if never found).",
        f"- **Beats** means {results['beats_rule']} (fixed before the first run).",
        size_line,
        "",
        "## Results",
        "",
        "| Ranking | Wording | Questions | Top 5 | MRR | Mean rank when found | Not found |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for ranking in RANKINGS:
        for wording in ("same", "different"):
            x = s[ranking][wording]
            lines.append(
                f"| {ranking} | {wording} words | {x['questions']} | {x['top5']} ({_pct(x['top5_share'])}) | "
                f"{_num(x['mrr'])} | {_num(x['mean_rank_when_found'], 1)} | {x['not_found']} |"
            )
    lines += ["", "## Expectations, checked", "", "| Expectation | Measured | Held |", "|---|---|---|"]
    for c in results["expectations"]:
        m = c["measured"]
        shown = (
            _pct(m)
            if isinstance(m, float)
            else "; ".join(
                f"{w}: BM25 {m[w][0]} vs count {m[w][1]} in the top 5" for w in ("same", "different")
            )
        )
        lines.append(f"| {c['expectation']} | {shown} | {'yes' if c['held'] else '**no**'} |")
    lines += [
        "",
        "## Every question",
        "",
        "| Id | Wording | Question | BM25 rank | Count rank |",
        "|---|---|---|---:|---:|",
    ]
    for r in results["questions"]:
        lines.append(
            f"| {r['id']} | {r['wording']} | {r['question']} | {r['bm25']['rank'] or 'not found'} | "
            f"{r['count']['rank'] or 'not found'} |"
        )
    lines += [
        "",
        "## Limits of these numbers",
        "",
        "- Thirty questions about one set of docs: a single question moves a share by 7 points.",
        "- The questions were written by the same project that wrote the docs, before the search existed; "
        "they were not changed after the search was built.",
        "- Keyword search finds words, not meaning. The different-words questions show how often that "
        "matters; it is the evidence for or against adding embeddings later (a later milestone, owner "
        "decision 3).",
        "",
    ]
    return "\n".join(lines)
