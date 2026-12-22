"""One list of credential shapes, used everywhere a key could leak (fix after v0.3.0).

v0.3.0 hid only Anthropic- and OpenAI-shaped keys from traces, so a GitHub, AWS or Slack key that reached a
prompt, a tool result or an error was stored in the clear. Every place below now uses the same list.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from orbis import Harness, HarnessPolicy, ScriptedAdapter
from orbis.bundle import BundleError
from orbis.cli import main
from orbis.redaction import Redactor

from .conftest import make_genome, make_task
from .fake_keys import FAKE_KEYS

KINDS = sorted(FAKE_KEYS)


def leaked(key: str, text: str) -> bool:
    """True if the key, or any long line of it (a private key spans lines, escaped in JSON), is in text."""
    return key in text or any(part in text for part in key.split() if len(part) >= 16)


def test_traces_redaction_and_memory_share_one_list() -> None:
    from orbis import redaction, secret_shapes
    from orbis.memory import guard

    assert [d for d, _ in secret_shapes.SHAPES] == [d for d, _ in guard.CREDENTIAL_SHAPES]
    assert tuple(p for _, p in secret_shapes.TEXT_PATTERNS) == redaction.DEFAULT_PATTERNS
    assert set(FAKE_KEYS) == {d for d, _ in secret_shapes.SHAPES}  # a test key for every shape


@pytest.mark.parametrize("kind", KINDS)
def test_the_redactor_hides_every_shape(kind: str) -> None:
    key = FAKE_KEYS[kind]
    out = Redactor().text(f"before {key} after")
    assert not leaked(key, out) and "[REDACTED]" in out  # a private key goes as a whole block
    assert out.startswith("before ") and out.endswith(" after")


def _db_text(state: Path) -> str:
    with sqlite3.connect(state / "orbis.db") as db:
        rows = db.execute("SELECT payload FROM events").fetchall()
        rows += db.execute("SELECT COALESCE(error, '') FROM runs").fetchall()
    return "\n".join(str(r[0]) for r in rows)


@pytest.mark.parametrize("kind", ["a GitHub token", "an AWS access key ID", "a Slack token", "a private key"])
def test_keys_read_by_an_agent_are_hidden_in_the_trace_and_the_recording(tmp_path: Path, kind: str) -> None:
    key = FAKE_KEYS[kind]
    task = make_task(inputs=[{"path": "config.txt", "content": f"token = {key}\n"}])
    read = {"tool_calls": [{"name": "read_file", "arguments": {"path": "config.txt"}}]}
    with Harness(state_dir=tmp_path / "state") as h:
        result = h.run(task, make_genome(), adapter=ScriptedAdapter([read, {"text": "Done."}]), record=True)
    assert result.recording is not None
    assert not leaked(key, result.recording.read_text(encoding="utf-8"))
    assert not leaked(key, _db_text(tmp_path / "state"))


def _project_run(tmp_path: Path, content: str) -> tuple[Harness, str]:
    project = tmp_path / "proj"
    (project / "docs").mkdir(parents=True)
    (project / "docs" / "a.md").write_text("old\n", encoding="utf-8")
    policy = HarnessPolicy.model_validate({"project_roots": {"p": str(project)}})
    task = make_task(
        project={"root": "p"},
        write_paths=["docs/"],
        verification=[{"type": "file_exists", "path": "docs/a.md"}],
    )
    write = {"tool_calls": [{"name": "write_file", "arguments": {"path": "docs/a.md", "content": content}}]}
    h = Harness(state_dir=tmp_path / "state", policy=policy)
    result = h.run(task, make_genome(), adapter=ScriptedAdapter([write, {"text": "ok"}]))
    assert result.status == "succeeded"
    return h, result.run_id


def test_an_evidence_bundle_hides_keys_in_the_diff_and_refuses_to_include_key_files(tmp_path: Path) -> None:
    key = FAKE_KEYS["an AWS access key ID"]
    h, run_id = _project_run(tmp_path, f"aws_access_key_id = {key}\n")
    with h:
        folder = h.export(run_id, tmp_path / "bundle")
        for path in folder.rglob("*"):
            if path.is_file():
                assert key not in path.read_text(encoding="utf-8", errors="ignore"), path.name
        with pytest.raises(BundleError, match="an AWS access key ID") as refused:
            h.export(run_id, tmp_path / "bundle-with-files", include_files=True)
        assert key not in str(refused.value)


def test_errors_on_screen_hide_keys(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key = FAKE_KEYS["a GitHub token"]
    assert main(["--state-dir", str(tmp_path), "memory", "get", "project:docs", key]) == 1
    err = capsys.readouterr().err
    assert "no item" in err and key not in err
