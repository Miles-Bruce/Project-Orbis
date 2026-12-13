"""Milestone 2's exit test, offline: the changelog job (examples/changelog) on a copy of this repository.

The git_log calls are real (they read this repository's history); only the model is scripted. The tests
need the commits in the task's fixed range. CI checks out the full history; elsewhere (for example an
unpacked source archive) they are skipped, but never in CI.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from orbis.bundle import verify_bundle
from orbis.cli import main, with_project_roots
from orbis.contracts import HarnessPolicy, load_task
from orbis.errors import ContractError
from orbis.harness import Harness

from .conftest import EXAMPLES, REPO_ROOT

JOB = EXAMPLES / "changelog"
RANGE = "611170d..ccccd2b"


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, encoding="utf-8", check=False
    )


@pytest.fixture(scope="module")
def history() -> None:
    """Skip (or, in CI, fail) unless git and the task's commits are available."""
    ends = RANGE.split("..")
    ok = shutil.which("git") is not None and all(
        _git("cat-file", "-e", f"{c}^{{commit}}").returncode == 0 for c in ends
    )
    if ok:
        return
    message = f"needs git and this repository's history ({RANGE})"
    if os.environ.get("CI"):
        pytest.fail(message + "; CI must check out the full history (fetch-depth: 0)")
    pytest.skip(message)


@pytest.mark.usefixtures("history")
def test_the_task_lists_exactly_the_commits_in_its_range() -> None:
    task = load_task(JOB / "task.yaml")
    listed = next(v for v in task.verification if v.type == "file_contains_all")
    commits = _git("log", "--format=%h", RANGE).stdout.split()
    assert len(commits) == 17
    assert listed.texts == commits


@pytest.mark.usefixtures("history")
def test_changelog_job_passes_offline_on_a_copy_and_its_bundle_verifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(REPO_ROOT)  # the policy's paths are relative to the repository's top folder
    real_changelog = REPO_ROOT / "docs" / "CHANGELOG.md"
    before = real_changelog.read_bytes() if real_changelog.exists() else None
    state = tmp_path / "state"
    args = ["--state-dir", str(state), "run", str(JOB / "task.yaml"), "--agent", str(JOB / "agent.yaml")]
    args += [
        "--policy",
        str(JOB / "policy.yaml"),
        "--project-root",
        "orbis=.",
        "--script",
        str(JOB / "script.yaml"),
    ]
    code = main(args)
    out = capsys.readouterr().out
    assert code == 0, out
    assert "status: succeeded   verifiers: 4/4 passed" in out
    script = yaml.safe_load((JOB / "script.yaml").read_text(encoding="utf-8"))
    content = script["turns"][1]["tool_calls"][0]["arguments"]["content"]
    assert f"content=<{len(content)} chars>" in out  # the trace reports the real length, not the preview's

    # The real folder was not touched; only the copy changed, and only docs/CHANGELOG.md.
    assert (real_changelog.read_bytes() if real_changelog.exists() else None) == before
    with Harness(state_dir=state) as h:
        run_id = h.store.list_runs(1)[0].run_id
        events = h.store.events(run_id)
        started = next(e for e in events if e.type == "run.started").payload
        finished = next(e for e in events if e.type == "run.finished").payload
        assert started["project"]["path"] == str(REPO_ROOT)
        assert list(finished["changes"]) == ["docs/CHANGELOG.md"]
        git_calls = [
            e for e in events if e.type == "tool.completed" and e.payload["name"] == "mcp__git__git_log"
        ]
        assert len(git_calls) == 1
        diff = h.diff(run_id)
        assert "A docs/CHANGELOG.md" in diff and "+# Changelog\n" in diff
        bundle = h.export(run_id, tmp_path / "bundle", include_files=True)
    report = verify_bundle(bundle)
    assert report.ok, [(c.name, c.detail) for c in report.checks if not c.ok]


def test_project_root_option() -> None:
    policy = HarnessPolicy.model_validate({"project_roots": {"old": str(REPO_ROOT / "docs")}})
    updated = with_project_roots(policy, ["orbis=.", "old=examples"])
    assert updated.project_roots == {
        "old": str(Path("examples").resolve()),
        "orbis": str(Path(".").resolve()),
    }
    assert policy.project_roots == {"old": str(REPO_ROOT / "docs")}  # the original is not changed
    for bad in ["orbis", "=.", "orbis=", "bad name!=."]:
        with pytest.raises(ContractError, match="--project-root"):
            with_project_roots(policy, [bad])
