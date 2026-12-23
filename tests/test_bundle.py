"""Evidence bundles (M2 step 7): `orbis export` and `orbis verify-bundle`.

A fresh bundle verifies offline. Altering any file, event or document makes it fail, including when the
manifest is updated to match (a smarter attacker). A bundle rebuilt to be fully consistent ends at a
different final hash, which is why the final hash should be kept elsewhere.
"""

from __future__ import annotations

import contextlib
import json
import socket
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from orbis import Harness, HarnessPolicy, ScriptedAdapter, bundle
from orbis.bundle import BundleError, export_bundle, verify_bundle
from orbis.checkpoint import file_sha256
from orbis.cli import main
from orbis.store import GENESIS_HASH, _canonical, event_hash

from .conftest import make_genome, make_task

WRITE = {"name": "write_file", "arguments": {"path": "out.txt", "content": "hello"}}
TURNS = [{"text": "Writing.", "tool_calls": [WRITE]}, {"text": "Done."}]


def _run(tmp_path: Path, **kw: Any) -> tuple[Harness, Any]:
    h = Harness(state_dir=tmp_path / "state", **kw)
    return h, h.run(make_task(), make_genome(), adapter=ScriptedAdapter(TURNS))


@pytest.fixture
def exported(tmp_path: Path) -> tuple[Path, Any]:
    h, result = _run(tmp_path)
    with h:
        path = h.export(result.run_id, tmp_path / "bundle", include_files=True)
    return path, result


def _rehash(folder: Path) -> None:
    """What an attacker who edits a file would also do: update the manifest to match."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["files"] = {
        p.relative_to(folder).as_posix(): file_sha256(p)
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p.name != "manifest.json"
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _failed(folder: Path) -> list[str]:
    return [c.name for c in verify_bundle(folder).checks if not c.ok]


# ------------------------------------------------------------------------------------- fresh bundle


def test_a_fresh_bundle_verifies(exported: tuple[Path, Any]) -> None:
    folder, result = exported
    report = verify_bundle(folder)
    assert report.ok, report.checks
    assert report.run_id == result.run_id and report.final_hash == result.final_hash
    assert [c.name for c in report.checks] == [
        "manifest",
        "files",
        "trace chain",
        "documents",
        "summaries",
        "workspace files",
    ]
    names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    assert names == [
        "README.txt",
        "agent.yaml",
        "environment.json",
        "manifest.json",
        "plan.json",
        "policy.yaml",
        "task.yaml",
        "trace.jsonl",
        "verification.json",
        "workspace-manifest.json",
        "workspace/out.txt",
    ]
    assert result.final_hash in (folder / "README.txt").read_text(encoding="utf-8")
    verification = json.loads((folder / "verification.json").read_text(encoding="utf-8"))
    assert verification["final_status"] == "succeeded" and verification["attempts"][0]["passed"]


def test_the_bundle_records_versions_but_not_the_computer_name(exported: tuple[Path, Any]) -> None:
    folder, _ = exported
    env = json.loads((folder / "environment.json").read_text(encoding="utf-8"))
    assert set(env["recorded_at_run"]) == {"python", "os", "machine"}
    assert env["provider"] == "scripted" and isinstance(env["models_that_answered"], dict)
    host = socket.gethostname()
    for p in folder.rglob("*"):
        if p.is_file():
            assert host not in p.read_text(encoding="utf-8", errors="replace")


def test_a_zip_bundle_verifies(tmp_path: Path) -> None:
    h, result = _run(tmp_path)
    with h:
        path = h.export(result.run_id, tmp_path / "b", as_zip=True)
    assert path.suffix == ".zip" and verify_bundle(path).ok


# ------------------------------------------------------------------------------------------ tamper


def _edit_text(name: str, old: str, new: str) -> Callable[[Path], None]:
    def edit(folder: Path) -> None:
        p = folder / name
        text = p.read_text(encoding="utf-8")
        assert old in text
        p.write_text(text.replace(old, new, 1), encoding="utf-8")

    return edit


def _drop_event(folder: Path) -> None:
    p = folder / "trace.jsonl"
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    p.write_text("".join(lines[:3] + lines[4:]), encoding="utf-8")


def _edit_event(folder: Path) -> None:
    p = folder / "trace.jsonl"
    lines = p.read_text(encoding="utf-8").splitlines()
    event = json.loads(lines[-1])
    event["payload"]["status"] = "failed"
    lines[-1] = json.dumps(event)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _edit_task(folder: Path) -> None:
    p = folder / "task.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    data["objective"] = "Something easier."
    p.write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.mark.parametrize(
    "tamper, rehash, failing",
    [
        (_edit_text("README.txt", "What this is", "What that is"), False, ["files"]),
        (lambda f: (f / "extra.txt").write_text("x", encoding="utf-8"), False, ["files"]),
        (lambda f: (f / "plan.json").unlink(), False, ["files", "summaries"]),
        (_drop_event, True, ["trace chain"]),
        (_edit_event, True, ["trace chain", "summaries"]),
        (_edit_task, True, ["documents"]),
        (_edit_text("verification.json", '"passed": true', '"passed": false'), True, ["summaries"]),
        (_edit_text("workspace/out.txt", "hello", "HELLO"), True, ["workspace files"]),
    ],
    ids=[
        "readme-edited",
        "file-added",
        "summary-deleted",
        "event-removed",
        "event-edited",
        "task-edited",
        "verdict-edited",
        "result-file-edited",
    ],
)
def test_any_change_to_a_bundle_is_detected(
    exported: tuple[Path, Any], tamper: Callable[[Path], None], rehash: bool, failing: list[str]
) -> None:
    folder, _ = exported
    tamper(folder)
    if rehash:
        _rehash(folder)
    assert _failed(folder) == failing


def test_a_fully_rebuilt_bundle_ends_at_a_different_final_hash(exported: tuple[Path, Any]) -> None:
    # Someone rewrites the last event and recomputes the whole chain and the manifest. The bundle is
    # consistent again, but its final hash is not the one ORBIS printed when the run finished.
    folder, result = exported
    p = folder / "trace.jsonl"
    events = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
    events[-1]["payload"]["reason"] = "nothing to see"
    prev = GENESIS_HASH
    for e in events:
        e["prev_hash"] = prev
        e["hash"] = prev = event_hash(
            prev, e["run_id"], e["seq"], e["ts"], e["type"], e["actor"], _canonical(e["payload"])
        )
    p.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["final_hash"] = prev
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _rehash(folder)
    report = verify_bundle(folder)
    assert report.ok
    assert report.final_hash != result.final_hash  # only a hash kept elsewhere reveals the rebuild


def test_unsafe_or_oversized_zips_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("manifest.json", "{}")
        zf.writestr("../outside.txt", "x")
    with pytest.raises(BundleError, match="unsafe name"):
        verify_bundle(evil)
    assert not (tmp_path / "outside.txt").exists()
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.txt", "x" * 10_000)
    monkeypatch.setattr(bundle, "MAX_UNZIPPED_BYTES", 1_000)
    with pytest.raises(BundleError, match="more than 2 GB"):
        verify_bundle(big)
    with pytest.raises(BundleError, match="neither a bundle folder nor a zip"):
        verify_bundle(tmp_path / "evil.zip.missing")


# ------------------------------------------------------------------------------------------- export


def test_export_refuses_unfinished_runs_and_existing_targets(tmp_path: Path) -> None:
    h, result = _run(tmp_path)
    with h:
        events = h.store.events(result.run_id)
        with pytest.raises(BundleError, match="still running"):
            export_bundle(
                events=events,
                status="running",
                final_hash="x",
                out=tmp_path / "b",
                workspace=None,
                recording=None,
                diff_text=None,
                include_files=False,
                as_zip=False,
            )
        (tmp_path / "taken").mkdir()
        with pytest.raises(BundleError, match="already exists"):
            h.export(result.run_id, tmp_path / "taken")
        (result.workspace / "out.txt").write_text("edited after the run", encoding="utf-8")
        with pytest.raises(BundleError, match="not the file the run finished with"):
            h.export(result.run_id, tmp_path / "b2", include_files=True)
        assert verify_bundle(h.export(result.run_id, tmp_path / "b3")).ok  # without the files it is fine
    assert not (tmp_path / "b").exists() and not (tmp_path / "b2").exists()


def test_a_rejected_run_can_be_exported(tmp_path: Path) -> None:
    with Harness(state_dir=tmp_path / "state") as h:
        task = make_task(allowed_tools=["no_such_tool"])
        result = h.run(task, make_genome(), adapter=ScriptedAdapter(TURNS))
        assert result.status == "rejected"
        folder = h.export(result.run_id, tmp_path / "b")
    assert verify_bundle(folder).ok
    assert "never started" in json.loads((folder / "plan.json").read_text(encoding="utf-8"))["note"]


def test_recorded_and_project_runs_carry_their_recording_and_diff(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    (project / "docs").mkdir(parents=True)
    (project / "docs" / "a.md").write_text("old\n", encoding="utf-8")
    policy = HarnessPolicy.model_validate({"project_roots": {"p": str(project)}})
    task = make_task(
        project={"root": "p"},
        write_paths=["docs/"],
        verification=[{"type": "file_contains", "path": "docs/a.md", "text": "new"}],
    )
    turns = [{"tool_calls": [{"name": "write_file", "arguments": {"path": "docs/a.md", "content": "new\n"}}]}]
    with Harness(state_dir=tmp_path / "state", policy=policy) as h:
        result = h.run(task, make_genome(), adapter=ScriptedAdapter([*turns, {"text": "ok"}]), record=True)
        assert result.status == "succeeded"
        folder = h.export(result.run_id, tmp_path / "b")
    assert verify_bundle(folder).ok
    assert "-old\n+new\n" in (folder / "changes.diff").read_text(encoding="utf-8")
    assert (folder / "recording.jsonl").is_file()


def test_cli_export_and_verify(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    h, result = _run(tmp_path)
    h.close()
    state = ["--state-dir", str(tmp_path / "state")]
    out = tmp_path / "b"
    assert main([*state, "export", result.run_id, "--out", str(out)]) == 0
    captured = capsys.readouterr()
    assert "Read it before sharing" in captured.err and "bundle written" in captured.out
    assert main(["verify-bundle", str(out), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["final_hash"] == result.final_hash
    (out / "task.yaml").write_text("orbis_task: '1'\n", encoding="utf-8")
    assert main(["verify-bundle", str(out)]) == 1
    assert "FAIL  files" in capsys.readouterr().out


# ------------------------------------------------------------------ a bundle can hold anything


def _rechain(folder: Path, change: Callable[[list[dict[str, Any]]], None]) -> None:
    """Change the trace, then make its chain and the manifest fit again, as far as that is possible."""
    file = folder / "trace.jsonl"
    events = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
    change(events)
    prev = GENESIS_HASH
    for e in events:
        body = _canonical(e["payload"]).encode("utf-8", "replace").decode("utf-8")
        e["prev_hash"] = prev
        e["hash"] = prev = event_hash(prev, e["run_id"], e["seq"], e["ts"], e["type"], e["actor"], body)
    file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["final_hash"] = prev
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _rehash(folder)


@pytest.mark.parametrize("payload", [None, 5, "text", [], {"documents": 3}, {"tools": "\ud800"}])
@pytest.mark.parametrize("which", [0, 1, -1])
def test_a_trace_in_an_odd_form_fails_the_check_without_a_crash(
    exported: tuple[Path, Any], payload: Any, which: int, capsys: pytest.CaptureFixture[str]
) -> None:
    path, _ = exported
    _rechain(path, lambda events: events[which].update(payload=payload))
    assert not verify_bundle(path).ok
    assert main(["verify-bundle", str(path)]) == 1


def test_a_damaged_zip_is_refused_without_a_crash(tmp_path: Path) -> None:
    h, result = _run(tmp_path)
    with h:
        good = h.export(result.run_id, tmp_path / "good.zip", as_zip=True).read_bytes()
    bad = tmp_path / "bad.zip"
    for position in range(0, len(good), 97):
        bad.write_bytes(good[:position] + bytes([good[position] ^ 0x55]) + good[position + 1 :])
        with contextlib.suppress(BundleError):
            verify_bundle(bad)
