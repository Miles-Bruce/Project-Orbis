"""Project-folder mode (M2 step 6, decision O3, T31): the agent works on a copy of a real folder; writes are
limited to write_paths; `orbis diff` shows the changes; `orbis apply` copies them back only for a succeeded
run, only inside write_paths, and only if nothing changed in the meantime."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from orbis import Harness, HarnessPolicy, ScriptedAdapter, project
from orbis.checkpoint import workspace_hashes
from orbis.cli import main
from orbis.contracts import document_data, load_policy, parse_document
from orbis.errors import ContractError, WorkspaceError
from orbis.project import ApplyRefused
from orbis.verify import check_one
from orbis.workspace import Workspace

from .conftest import make_genome, make_task

CHANGELOG = "# Changelog\n\n## 0.1.0\n- first\n"
NEW_ENTRY = "# Changelog\n\n## 0.2.0\n- resume\n\n## 0.1.0\n- first\n"


def _write(root: Path, files: dict[str, str | bytes]) -> Path:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_bytes(content.encode("utf-8"))
    return root


def _project(tmp_path: Path, extra: dict[str, str | bytes] | None = None) -> Path:
    files: dict[str, str | bytes] = {
        "README.md": "# Demo\n",
        "src/app.py": "print('hi')\n",
        "docs/CHANGELOG.md": CHANGELOG,
        **(extra or {}),
    }
    return _write(tmp_path / "proj", files)


def _policy(folder: Path, **extra: Any) -> HarnessPolicy:
    return HarnessPolicy.model_validate({"project_roots": {"demo": str(folder)}, **extra})


def _task(**overrides: Any) -> Any:
    data: dict[str, Any] = {
        "objective": "Add a 0.2.0 entry to docs/CHANGELOG.md.",
        "deliverables": ["docs/CHANGELOG.md"],
        "project": {"root": "demo"},
        "write_paths": ["docs/"],
        "verification": [
            {"type": "file_contains", "path": "docs/CHANGELOG.md", "text": "## 0.2.0"},
            {"type": "files_unchanged"},
        ],
    }
    data.update(overrides)
    return make_task(**data)


def _write_call(path: str, content: str) -> dict[str, Any]:
    return {"name": "write_file", "arguments": {"path": path, "content": content}}


EDIT = [
    {"tool_calls": [_write_call("docs/CHANGELOG.md", NEW_ENTRY), _write_call("docs/notes/new.md", "new\n")]},
    {"text": "Done."},
]


def _run(h: Harness, turns: list[dict[str, Any]] | None = None, **task: Any) -> Any:
    return h.run(_task(**task), make_genome(), adapter=ScriptedAdapter(turns or EDIT))


def _started(result: Any) -> dict[str, Any]:
    payload: dict[str, Any] = next(e for e in result.events() if e.type == "run.started").payload
    return payload


# --------------------------------------------------------------------------------------- the rules


def test_task_rules() -> None:
    with pytest.raises(ContractError, match="must list write_paths"):
        make_task(project={"root": "demo"})
    with pytest.raises(ContractError, match="either from a project folder or from inputs"):
        make_task(project={"root": "demo"}, write_paths=["docs/"], inputs=[{"path": "a.txt", "content": ""}])
    with pytest.raises(ContractError, match="set write_paths"):
        make_task(verification=[{"type": "files_unchanged"}])
    with pytest.raises(ContractError, match=re.escape("'..' is not allowed")):
        make_task(project={"root": "demo", "folder": "../other"}, write_paths=["docs/"])
    task = make_task(write_paths=["docs/", "./CHANGELOG.md"])
    assert task.write_paths == ["docs/", "CHANGELOG.md"]
    with pytest.raises(ContractError, match="absolute folder path"):
        parse_document({"orbis_policy": "1", "project_roots": {"demo": "relative/folder"}})


def test_documents_that_do_not_use_the_new_fields_keep_their_hash() -> None:
    # Stored documents (and their hashes) leave the new fields out while unset, so recordings and runs
    # made before step 6 still match.
    assert "project" not in document_data(make_task()) and "write_paths" not in document_data(make_task())
    policy = document_data(HarnessPolicy())
    assert "project_roots" not in policy and "project_max_files" not in policy


def test_writes_outside_write_paths_are_refused_by_the_workspace(tmp_path: Path) -> None:
    ws = Workspace(
        tmp_path / "ws", quota_bytes=10_000, max_file_bytes=1_000, write_paths=["docs/", "TODO.md"]
    )
    ws.write_text("docs/a.md", "ok")
    ws.write_text("TODO.md", "ok")
    for bad in ("README.md", "docs", "docsX/a.md", "TODO.md.bak"):
        with pytest.raises(WorkspaceError, match="outside the paths this task may write"):
            ws.write_text(bad, "no")
    ws.write_text("input.txt", "placed by the harness", preparing=True)  # inputs are not agent writes


def test_an_agent_write_outside_write_paths_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    turns = [
        {"tool_calls": [_write_call("README.md", "hacked"), _write_call("docs/CHANGELOG.md", NEW_ENTRY)]},
        {"text": "Done."},
    ]
    folder = _project(tmp_path)
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h, turns)
        assert result.status == "succeeded"
        failed = [e.payload for e in result.events() if e.type == "tool.failed"]
        assert "outside the paths this task may write (docs/)" in failed[0]["error"]
        assert (result.workspace / "README.md").read_text(encoding="utf-8") == "# Demo\n"


# ----------------------------------------------------------------------------------------- the copy


def test_the_copy_skips_secrets_links_tools_and_big_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Outside any git repository (simulated: on some machines every folder is inside one, such as a
    # home folder kept in git).
    monkeypatch.setattr(project, "_inside_git_repository", lambda folder: False)
    folder = _project(
        tmp_path,
        {
            ".env": "API_KEY=x",
            "config/server.pem": "-----BEGIN-----",
            "node_modules/lib/index.js": "x",
            "__pycache__/a.pyc": b"\x00",
            "data/big.bin": b"x" * 2_000,
            "ok/fine.txt": "fine",
        },
    )
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder, max_file_bytes=1_000)) as h:
        result = _run(h)
        assert result.status == "succeeded"
        summary = _started(result)["project"]
    copied = sorted(
        p.relative_to(result.workspace).as_posix() for p in result.workspace.rglob("*") if p.is_file()
    )
    assert "README.md" in copied and "src/app.py" in copied and "ok/fine.txt" in copied
    for gone in (
        ".env",
        "config/server.pem",
        "node_modules/lib/index.js",
        "__pycache__/a.pyc",
        "data/big.bin",
    ):
        assert gone not in copied
    assert summary["listed_by"] == "folder walk" and summary["root"] == "demo"
    assert summary["skipped"] == {
        "larger than the file size limit": 1,
        "name suggests a secret": 2,
        "tool or build folder": 2,
    }


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_in_a_git_repository_gitignore_decides(tmp_path: Path) -> None:
    folder = _project(
        tmp_path,
        {".gitignore": "secrets.txt\nbuild/\n", "secrets.txt": "token", "build/out.js": "x", "new.txt": "n"},
    )
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h)
        assert result.status == "succeeded"
        assert _started(result)["project"]["listed_by"] == "git"
    assert (result.workspace / "new.txt").is_file()  # untracked but not ignored: copied
    assert not (result.workspace / "secrets.txt").exists()
    assert not (result.workspace / "build").exists()
    assert not (result.workspace / ".git").exists()


def test_the_orbis_state_folder_inside_the_project_is_never_copied(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    with Harness(state_dir=folder / ".orbis-state", policy=_policy(folder)) as h:
        result = _run(h)
        assert result.status == "succeeded"
    assert not (result.workspace / ".orbis-state").exists()


@pytest.mark.parametrize(
    "policy, message",
    [
        ({"project_max_files": 2}, "the limit is 2 \\(project_max_files\\)"),
        ({"workspace_quota_bytes": 20}, "the workspace quota is 20 bytes"),
    ],
)
def test_a_project_too_big_to_copy_is_refused_not_cut_short(
    tmp_path: Path, policy: dict[str, Any], message: str
) -> None:
    folder = _project(tmp_path)
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder, **policy)) as h:
        result = _run(h)
    assert result.status == "rejected"
    assert result.reason.startswith("run rejected: the project")
    assert re.search(message, result.reason)


def test_unknown_or_missing_project_roots_are_rejected(tmp_path: Path) -> None:
    with Harness(state_dir=tmp_path / "state", policy=HarnessPolicy()) as h:
        result = _run(h)
    assert result.status == "rejected" and "no project root named 'demo'" in result.reason
    policy = HarnessPolicy.model_validate({"project_roots": {"demo": str(tmp_path / "missing")}})
    with Harness(state_dir=tmp_path / "state2", policy=policy) as h:
        assert "does not exist" in _run(h).reason


def test_a_folder_link_that_leaves_the_root_is_rejected(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    outside = _write(tmp_path / "outside", {"secret.txt": "s"})
    try:
        (folder / "escape").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks is not permitted on this machine")
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h, project={"root": "demo", "folder": "escape"})
    assert result.status == "rejected" and "is not a folder inside project root" in result.reason


def test_the_agent_is_told_where_it_may_write_and_sees_a_capped_file_list(tmp_path: Path) -> None:
    folder = _project(tmp_path, {f"many/f{i:03}.txt": "x" for i in range(305)})
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        adapter = ScriptedAdapter(EDIT)
        h.run(_task(), make_genome(), adapter=adapter)
    text = adapter.requests[0].messages[0].text
    assert "You may write only these folders and files (any other write is refused):\n- docs/" in text
    assert "... and 8 more files" in text


# --------------------------------------------------------------------------------- diff and apply


def test_diff_then_apply_copies_only_the_changes_back(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    before_readme = (folder / "README.md").read_bytes()
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h)
        assert result.status == "succeeded"
        assert (folder / "docs/CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG  # untouched so far

        assert h.diff(result.run_id, stat_only=True) == "M docs/CHANGELOG.md\nA docs/notes/new.md\n"
        full = h.diff(result.run_id)
        assert "--- a/docs/CHANGELOG.md\n+++ b/docs/CHANGELOG.md\n" in full
        assert "+## 0.2.0\n" in full and "+new\n" in full

        plan = h.plan_apply(result.run_id)
        assert [(c.path, c.kind) for c in plan.changes] == [
            ("docs/CHANGELOG.md", "modified"),
            ("docs/notes/new.md", "added"),
        ]
        assert h.apply(plan) == ["modified docs/CHANGELOG.md", "added docs/notes/new.md"]
        assert (folder / "docs/CHANGELOG.md").read_text(encoding="utf-8") == NEW_ENTRY
        assert (folder / "docs/notes/new.md").read_text(encoding="utf-8") == "new\n"
        assert (folder / "README.md").read_bytes() == before_readme
        assert not list(folder.rglob(".orbis-apply-*"))  # no temporary files left behind

        events = h.store.events(result.run_id)
        assert events[-1].type == "run.applied" and h.store.verify_chain(result.run_id).ok
        with pytest.raises(ApplyRefused, match="already applied"):
            h.plan_apply(result.run_id)


def test_apply_refuses_if_your_file_changed_since_the_copy(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h)
        (folder / "docs/CHANGELOG.md").write_text("my own edit\n", encoding="utf-8")
        with pytest.raises(
            ApplyRefused, match=re.escape("docs/CHANGELOG.md: changed in your folder since the copy")
        ):
            h.plan_apply(result.run_id)
    assert (folder / "docs/CHANGELOG.md").read_text(encoding="utf-8") == "my own edit\n"
    assert not (folder / "docs/notes/new.md").exists()  # all or nothing: no other file was touched


def test_apply_refuses_to_overwrite_a_file_that_was_never_copied(tmp_path: Path) -> None:
    # docs/.env was skipped (secret-looking name); an agent creating docs/.env must not overwrite it.
    folder = _project(tmp_path, {"docs/.env": "REAL=secret"})
    turns = [{"tool_calls": [_write_call("docs/.env", "x"), _write_call("docs/CHANGELOG.md", NEW_ENTRY)]}]
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h, [*turns, {"text": "Done."}])
        with pytest.raises(
            ApplyRefused, match=re.escape("docs/.env: a file with this name is in your folder now")
        ):
            h.plan_apply(result.run_id)
    assert (folder / "docs/.env").read_text(encoding="utf-8") == "REAL=secret"


def test_apply_refuses_if_the_workspace_changed_after_the_run(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h)
        (result.workspace / "docs/CHANGELOG.md").write_text("edited later", encoding="utf-8")
        with pytest.raises(ApplyRefused, match="workspace changed after the run ended"):
            h.plan_apply(result.run_id)


def test_apply_needs_a_succeeded_project_run_that_the_policy_still_allows(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    failing = [{"tool_calls": [_write_call("docs/other.md", "x")]}, {"text": "Done."}]
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        failed = _run(h, failing, limits={"max_attempts": 1})
        assert failed.status == "failed"
        with pytest.raises(ApplyRefused, match="ended 'failed'; only a succeeded run"):
            h.plan_apply(failed.run_id)
        ok = _run(h)
    plain = make_task(verification=[{"type": "file_exists", "path": "out.txt"}])
    with Harness(state_dir=tmp_path / "state", policy=HarnessPolicy()) as h:
        with pytest.raises(ApplyRefused, match="no longer allows the folder"):
            h.plan_apply(ok.run_id)
        inline = h.run(
            plain,
            make_genome(),
            adapter=ScriptedAdapter([{"tool_calls": [_write_call("out.txt", "x")]}, {"text": "ok"}]),
        )
        assert inline.status == "succeeded"
        with pytest.raises(ApplyRefused, match="did not start from a project folder"):
            h.plan_apply(inline.run_id)
        assert h.diff(inline.run_id, stat_only=True) == "A out.txt\n"  # diff works for every run


def test_diff_output_cannot_drive_your_terminal(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    turns = [{"tool_calls": [_write_call("docs/CHANGELOG.md", "## 0.2.0 \x1b[2J\x1b]0;pwned\x07\n")]}]
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(h, [*turns, {"text": "Done."}])
        text = h.diff(result.run_id)
    assert "\x1b" not in text and "\x07" not in text and "?[2J" in text


def test_diff_shows_windows_line_endings_normally_but_not_a_lone_carriage_return(tmp_path: Path) -> None:
    folder = _project(tmp_path, {"docs/CHANGELOG.md": b"old\r\n"})
    turns = [{"tool_calls": [_write_call("docs/CHANGELOG.md", "new\r\nfake ok\rREAL\r\n")]}]
    with Harness(state_dir=tmp_path / "state", policy=_policy(folder)) as h:
        result = _run(
            h, [*turns, {"text": "Done."}], verification=[{"type": "file_exists", "path": "README.md"}]
        )
        text = h.diff(result.run_id)
    assert "-old\r\n+new\r\n" in text
    assert "+fake ok?REAL\r\n" in text


def test_files_unchanged_without_paths_checks_everything_outside_write_paths(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws", quota_bytes=10_000, max_file_bytes=1_000, write_paths=["docs/"])
    for rel in ("README.md", "docs/a.md"):
        ws.write_text(rel, "start", preparing=True)
    start = workspace_hashes(ws.root)
    spec = make_task(write_paths=["docs/"], verification=[{"type": "files_unchanged"}]).verification[0]
    ws.write_text("docs/a.md", "changed is fine here")
    assert check_one(spec, ws, start).passed
    (ws.root / "README.md").write_text("changed behind the harness's back", encoding="utf-8")
    (ws.root / "extra.txt").write_text("new", encoding="utf-8")
    result = check_one(spec, ws, start)
    assert not result.passed and result.detail == "README.md was changed; extra.txt was created"


# --------------------------------------------------------------------------------------------- CLI


def test_cli_diff_and_apply(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = _project(tmp_path)
    state = tmp_path / "state"
    policy_file = tmp_path / "policy.yaml"
    policy_file.write_text(
        f"orbis_policy: '1'\nproject_roots:\n  demo: '{folder.as_posix()}'\n", encoding="utf-8"
    )
    with Harness(state_dir=state, policy=load_policy(policy_file)) as h:
        run_id = _run(h).run_id
    args = ["--state-dir", str(state)]
    assert main([*args, "diff", run_id, "--stat"]) == 0
    assert capsys.readouterr().out == "M docs/CHANGELOG.md\nA docs/notes/new.md\n"
    assert main([*args, "apply", run_id, "--policy", str(policy_file)]) == 2  # no terminal, no --yes
    assert "no one to confirm" in capsys.readouterr().err
    assert (folder / "docs/CHANGELOG.md").read_text(encoding="utf-8") == CHANGELOG
    assert main([*args, "apply", run_id, "--policy", str(policy_file), "--yes"]) == 0
    assert "applied 2 change(s)" in capsys.readouterr().out
    assert (folder / "docs/CHANGELOG.md").read_text(encoding="utf-8") == NEW_ENTRY
    assert main([*args, "apply", run_id, "--policy", str(policy_file), "--yes"]) == 2
    assert "already applied" in capsys.readouterr().err


def test_a_resumed_project_run_keeps_its_write_limits_and_can_be_applied(tmp_path: Path) -> None:
    from .test_resume import RUN_ID, Setup

    folder = _project(tmp_path)
    task = {
        "objective": "Add a 0.2.0 entry.",
        "project": {"root": "demo"},
        "write_paths": ["docs/"],
        "verification": [{"type": "file_contains", "path": "docs/CHANGELOG.md", "text": "## 0.2.0"}],
    }
    s = Setup(tmp_path, task=task, policy={"project_roots": {"demo": str(folder)}})
    first = [{"tool_calls": [_write_call("docs/CHANGELOG.md", NEW_ENTRY)]}, {"text": "x"}]
    s.crash(first, "tool.completed", name="write_file")
    after = [{"tool_calls": [_write_call("README.md", "hacked")]}, {"text": "Done."}]
    result, _, h = s.resume(after)
    assert result.status == "succeeded"
    failed = [e.payload["error"] for e in result.events() if e.type == "tool.failed"]
    assert failed and "outside the paths this task may write" in failed[0]
    h.apply(h.plan_apply(RUN_ID))
    assert (folder / "docs/CHANGELOG.md").read_text(encoding="utf-8") == NEW_ENTRY
    assert (folder / "README.md").read_text(encoding="utf-8") == "# Demo\n"
    h.close()
