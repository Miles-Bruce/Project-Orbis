"""M3 step 3: the memory store benchmark (orbis.memory.bench).

CI checks correctness, not speed (docs/milestone-3.md): a smoke run on tiny corpora must rebuild every
item exactly and write a complete report. Timings in shared CI machines are too noisy to publish.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import zlib
from pathlib import Path
from typing import Any

import pytest

from orbis.memory.bench import corpora
from orbis.memory.bench.baselines import tar_of
from orbis.memory.bench.report import expectations
from orbis.memory.bench.runner import (
    KIB,
    PRE_SWEEP_DEFAULT,
    SMOKE_GRID,
    VARIANTS,
    Setting,
    dictionary_size,
    measure_forget,
)
from orbis.memory.bench.suite import choose_default, run_suite
from orbis.memory.chunker import ChunkerParams, FixedParams

from .conftest import REPO_ROOT


def _has_history() -> bool:
    if shutil.which("git") is None:
        return False
    done = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "cat-file", "-e", f"{corpora.CORPUS_TAG}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    return done.returncode == 0


@pytest.fixture(scope="module")
def history() -> None:
    if _has_history():
        return
    message = f"needs git and this repository's history up to {corpora.CORPUS_TAG}"
    if os.environ.get("CI"):
        pytest.fail(message + "; CI must check out the full history (fetch-depth: 0)")
    pytest.skip(message)


@pytest.fixture(scope="module")
def smoke(history: None, tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], str, bool]:
    out = tmp_path_factory.mktemp("bench")
    json_path, md_path, ok = run_suite(
        REPO_ROOT, out, smoke=True, workers=1, repeats=1, machine="ci-smoke", log=lambda _: None
    )
    assert json_path.name.endswith("-ci-smoke.json") and md_path.suffix == ".md"
    return json.loads(json_path.read_text(encoding="utf-8")), md_path.read_text(encoding="utf-8"), ok


# ------------------------------------------------------------------------------- the smoke run


def test_every_item_rebuilds_exactly_in_the_smoke_run(smoke: tuple[dict[str, Any], str, bool]) -> None:
    results, report, ok = smoke
    assert ok
    assert results["exact_rebuild"]["failures"] == 0
    assert results["exact_rebuild"]["versions_checked"] > 500
    assert all(r["rebuild_failures"] == 0 for r in results["runs"])
    assert "rebuilt exactly" in report


def test_the_smoke_report_is_complete(smoke: tuple[dict[str, Any], str, bool]) -> None:
    results, report, _ = smoke
    assert results["schema"] == "orbis-memory-benchmark/1"
    assert set(results["corpora"]) == set(corpora.ALL_CORPORA)
    labels = {(r["corpus"], r["group"], r["setting"]["label"]) for r in results["runs"]}
    for corpus in corpora.TEXT_CORPORA:
        for setting in SMOKE_GRID.settings():
            assert (corpus, None, setting.label) in labels
    for corpus in corpora.ALL_CORPORA:
        for variant in VARIANTS:
            assert (corpus, None, variant.label) in labels
    for group in results["note_groups"] + results["note_subgroups"]:
        assert ("notes", group, PRE_SWEEP_DEFAULT.label) in labels
        assert ("notes", group, results["shipped"]["label"]) in labels
        assert ("notes", group, results["shipped_with_dictionary"]["label"]) in labels
    assert results["empty_file_bytes"] > 0
    assert "forget_cost" in results
    timed = {(r["corpus"], r["setting"]["label"]) for r in results["runs"] if r["timed"]}
    assert {(c, PRE_SWEEP_DEFAULT.label) for c in corpora.ALL_CORPORA} <= timed
    baselines = {(b["corpus"], b["group"]) for b in results["baselines"]}
    assert {(c, None) for c in corpora.ALL_CORPORA} <= baselines
    assert "git-pack" in next(b["sizes"] for b in results["baselines"] if b["corpus"] == "orbis-history")
    assert results["default_choice"]["chosen"]["label"]
    for heading in (
        "## Exact rebuild",
        "## Per corpus, default settings",
        "## Against the baselines",
        "## What each part adds",
        "## Small notes (`notes`), reported separately",
        "## Shrink round: small notes against their raw size",
        "**What a dictionary adds to the cost of forget.**",
        "## Chunk size, zstd level and dictionary sweep",
        "## Expectations, checked",
        "## Limits of these numbers",
    ):
        assert heading in report
    checks = expectations(results)
    assert len(checks) == 36
    for check in checks:
        assert check["expectation"] in report
    # The notes section always carries a plain sentence about deduplication.
    assert "Whether deduplication helps small notes depends on the piece size" in report
    assert "## Per corpus, the settings the store ships with" in report
    assert results["shipped"]["label"] == "cdc-2k-z19"
    assert {(c, "cdc-2k-z19") for c in corpora.ALL_CORPORA} <= timed


def test_the_results_name_no_host_user_folder_or_path(smoke: tuple[dict[str, Any], str, bool]) -> None:
    results, report, _ = smoke
    text = json.dumps(results) + report
    assert socket.gethostname() not in text
    assert str(Path.home()) not in text and str(REPO_ROOT) not in text
    assert str(REPO_ROOT).replace("\\", "/") not in text
    assert results["context"]["machine"] == "ci-smoke"


# ------------------------------------------------------------------------------- the pieces


def test_settings_follow_the_plans_sizes() -> None:
    eight = Setting("cdc", 8 * KIB, 3)
    assert eight == PRE_SWEEP_DEFAULT and eight.label == "cdc-8k-z3"
    assert eight.chunker() == ChunkerParams(min_size=2 * KIB, avg_size=8 * KIB, max_size=64 * KIB)
    one = Setting("cdc", KIB, 19, True).chunker()
    assert isinstance(one, ChunkerParams) and (one.min_size, one.max_size) == (256, 8 * KIB)
    assert Setting("fixed", 8 * KIB, 3).chunker() == FixedParams(8 * KIB)
    assert Setting("cdc", 8 * KIB, None).label == "cdc-8k-raw"
    assert Setting("cdc", 32 * KIB, 9, True).label == "cdc-32k-z9-dict"


def test_dictionary_size_stays_between_1_and_64_kib() -> None:
    assert dictionary_size(0) == KIB
    assert dictionary_size(500_000) == 10_000
    assert dictionary_size(10**9) == 64 * KIB


def test_the_default_rule_prefers_smaller_unless_more_than_2x_slower() -> None:
    small, runner_up = Setting("cdc", 8 * KIB, 19), Setting("cdc", 8 * KIB, 3)
    chosen, reason = choose_default([small, runner_up], {small.label: 4.0, runner_up.label: 7.9})
    assert chosen == small and "within 2x" in reason
    chosen, reason = choose_default([small, runner_up], {small.label: 4.0, runner_up.label: 8.1})
    assert chosen == runner_up and "runner-up wins" in reason
    chosen, _ = choose_default([small], {})
    assert chosen == small


@pytest.mark.usefixtures("history")
def test_notes_are_seeded_sized_and_grouped() -> None:
    a = corpora.notes(REPO_ROOT, corpora.SMOKE)
    b = corpora.notes(REPO_ROOT, corpora.SMOKE)
    assert a.items == b.items  # same seed, same bytes
    first_versions: dict[str, bytes] = {}
    previous: dict[str, bytes] = {}
    for name, data in a.items:
        if name not in first_versions:
            first_versions[name] = data
            assert 150 <= len(data) <= 8192
        else:
            assert data != previous[name]  # every new version is an edit
        previous[name] = data
    assert set(a.groups) == set(first_versions)
    assert set(a.groups.values()) <= {g for g, _, _ in corpora.NOTE_GROUPS}
    # A subgroup is a narrower class inside a group: 200 to 300 B notes are also in "200 B to 1 KB".
    for name, sub in a.subgroups.items():
        low, high = next((lo, hi) for g, lo, hi in corpora.NOTE_SUBGROUPS if g == sub)
        assert low <= len(first_versions[name]) < high
        assert a.groups[name] == corpora.NOTE_GROUPS[0][0]


@pytest.mark.usefixtures("history")
def test_every_edit_round_changes_every_document() -> None:
    corpus = corpora.edits(REPO_ROOT, corpora.SMOKE)
    last: dict[str, bytes] = {}
    for name, data in corpus.items:
        assert last.get(name) != data
        last[name] = data
    assert corpus.names == corpus.params["documents"]
    assert len(corpus.items) == corpus.names * (corpus.params["rounds"] + 1)


def test_made_up_pngs_are_valid_and_already_compressed() -> None:
    data = bytes(range(256)) * 40
    png = corpora._png(data)
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and png.endswith(b"IEND\xaeB`\x82")
    idat = png.index(b"IDAT")
    length = int.from_bytes(png[idat - 4 : idat], "big")
    rows = zlib.decompress(png[idat + 4 : idat + 4 + length])
    assert b"".join(rows[r * 257 + 1 : (r + 1) * 257] for r in range(40)) == data


def test_the_tar_baseline_is_deterministic() -> None:
    corpus = corpora.Corpus("t", "", [("a", b"x" * 10), ("a", b"y" * 10), ("b/c", b"z")])
    assert tar_of(corpus) == tar_of(corpus)
    assert b"000001/a" in tar_of(corpus)  # every version is its own member


def test_items_with_key_shapes_are_left_out_and_counted() -> None:
    from .fake_keys import FAKE_KEYS

    kept, dropped = corpora._drop_secrets(
        [("ok", b"plain text"), ("bad", f"token {FAKE_KEYS['a GitHub token']}".encode())]
    )
    assert kept == [("ok", b"plain text")] and dropped == 1


@pytest.mark.usefixtures("history")
def test_the_store_defaults_are_the_ones_the_committed_results_chose() -> None:
    """The newest full benchmark (measured on the newest commit, not the last file name) sets the
    store's defaults."""
    from orbis.memory.store import STORE_CHUNKER, STORE_LEVEL

    results_dir = REPO_ROOT / "evaluations" / "memory" / "results"
    every = [json.loads(p.read_text(encoding="utf-8")) for p in results_dir.glob("*.json")]
    full = [r for r in every if r["schema"] == "orbis-memory-benchmark/1" and r["context"]["scale"] == "full"]
    assert full, "no full results file is committed"
    latest = max(
        full, key=lambda r: int(corpora.git(REPO_ROOT, "rev-list", "--count", r["context"]["orbis_commit"]))
    )
    chosen = Setting(
        **{k: latest["default_choice"]["chosen"][k] for k in ("chunking", "size", "level", "dictionary")}
    )
    assert chosen.chunker() == STORE_CHUNKER
    assert chosen.level == STORE_LEVEL


def test_forget_cost_measures_a_retired_dictionary(tmp_path: Path) -> None:
    words = b"agent policy verifier budget trace scope memory piece manifest harness approval".split()
    items = []
    for i in range(400):
        digest = bytes(range(256))[i % 200 :] + str(i).encode()
        items.append((f"notes/n{i:04d}", b" ".join(words[b % len(words)] for b in digest[:60]) + b"\n"))
    cost = measure_forget(items, Setting("cdc", 2 * KIB, 3, True), tmp_path, repeats=1, durable=False)
    assert "error" not in cost, cost
    assert cost["keeps_dictionary"]["dictionaries_retired"] == 0
    assert cost["retires_dictionary"]["dictionaries_retired"] == 1
    assert cost["retires_dictionary"]["recompressed_pieces"] > 0
    with pytest.raises(ValueError):
        measure_forget(items, Setting("cdc", 2 * KIB, 3), tmp_path)


@pytest.mark.usefixtures("history")
def test_the_search_evaluation_runs_and_reports_every_question(tmp_path: Path) -> None:
    from orbis.memory.bench import search_eval

    json_path, md_path = search_eval.run(REPO_ROOT, tmp_path, "ci", log=lambda _m: None)
    results = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(results["questions"]) == 30
    assert {q["wording"] for q in results["questions"]} == {"same", "different"}
    for ranking in search_eval.RANKINGS:
        for wording in ("same", "different"):
            assert results["summary"][ranking][wording]["questions"] == 15
    assert len(results["expectations"]) == 3
    sizes = results["index_bytes"]
    assert sizes["stored_index"] > sizes["reading"] >= sizes["without_index"]
    assert results["same_results_both_ways"] is True
    report = md_path.read_text(encoding="utf-8")
    for heading in (
        "## Results",
        "## Expectations, checked",
        "## Every question",
        "## Limits of these numbers",
    ):
        assert heading in report
