"""The memory benchmark's pre-registered files (M3): well-formed, and pointing at real doc sections."""

from __future__ import annotations

import re
import subprocess

import pytest
import yaml

from .conftest import REPO_ROOT

EVAL = REPO_ROOT / "evaluations" / "memory"


def _questions() -> dict[str, object]:
    data = yaml.safe_load((EVAL / "search-questions.yaml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_search_questions_are_well_formed() -> None:
    data = _questions()
    questions = data["questions"]
    assert isinstance(questions, list)
    ids = [q["id"] for q in questions]
    assert len(ids) == len(set(ids)) == 30
    for q in questions:
        assert set(q) == {"id", "wording", "question", "answers"}, q["id"]
        assert q["wording"] in {"same", "different"}
        assert q["question"].strip() and q["answers"]
        assert all(set(a) == {"file", "heading"} for a in q["answers"])
    assert sum(q["wording"] == "same" for q in questions) == 15


def test_every_answer_heading_exists_at_the_corpus_tag() -> None:
    data = _questions()
    tag = data["corpus_tag"]
    try:
        subprocess.run(
            ["git", "rev-parse", "--verify", f"{tag}^{{commit}}"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"git tag {tag} is not available in this checkout")
    missing = []
    for q in data["questions"]:  # type: ignore[attr-defined]
        for answer in q["answers"]:
            text = subprocess.run(
                ["git", "show", f"{tag}:{answer['file']}"],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
                encoding="utf-8",
            ).stdout
            headings = {
                re.sub(r"^#+\s*", "", line).strip() for line in text.splitlines() if line.startswith("#")
            }
            if answer["heading"] not in headings:
                missing.append(f"{q['id']}: {answer['file']} / {answer['heading']}")
    assert not missing, missing


def test_expectations_are_written_down() -> None:
    text = (EVAL / "expectations.md").read_text(encoding="utf-8")
    for corpus in ("orbis-history", "python-stdlib", "edits", "traces", "random", "precompressed", "notes"):
        assert f"`{corpus}`" in text, corpus
    assert "before any benchmark code or run exists" in text
