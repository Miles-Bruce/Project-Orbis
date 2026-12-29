"""The M2 step 5 verifiers: json_schema, file_contains_all, file_matches and files_unchanged.

Each must pass and fail correctly, and its failure detail (which the agent sees) must never reveal the
expected values. Pattern and schema checks run in a separate process that is stopped after a time limit,
and a schema's references to other schemas are never downloaded.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from orbis import Harness, ScriptedAdapter, verify
from orbis.checkpoint import workspace_hashes
from orbis.contracts import TaskContract, document_data, hash_document, parse_document
from orbis.errors import ContractError
from orbis.verify import check_one
from orbis.workspace import Workspace

from .conftest import SchemaServer, make_genome, make_task


def _ws(tmp_path: Path, **files: str) -> Workspace:
    ws = Workspace(tmp_path / "ws", quota_bytes=10_000_000, max_file_bytes=6_000_000)
    for name, content in files.items():
        ws.write_text(name, content)
    return ws


def _spec(**data: Any) -> Any:
    return make_task(verification=[data]).verification[0]


def _check(ws: Workspace, start: dict[str, str] | None = None, **data: Any) -> verify.CheckResult:
    return check_one(_spec(**data), ws, start)


# ------------------------------------------------------------------------------- file_contains_all


def test_file_contains_all(tmp_path: Path) -> None:
    ws = _ws(tmp_path, **{"log.md": "fixed abc1234 and def5678\n"})
    ok = _check(ws, type="file_contains_all", path="log.md", texts=["abc1234", "def5678"])
    assert ok.passed and ok.detail == "all 2 required texts found"
    bad = _check(ws, type="file_contains_all", path="log.md", texts=["abc1234", "SECRET-9999", "OTHER-0000"])
    assert not bad.passed
    assert bad.detail == "2 of 3 required texts not found"  # how many, never which
    missing = _check(ws, type="file_contains_all", path="nope.md", texts=["x"])
    assert not missing.passed and "not found" in missing.detail


# ------------------------------------------------------------------------------------ file_matches


def test_file_matches(tmp_path: Path) -> None:
    ws = _ws(tmp_path, **{"out.txt": "Title\n## Version 1.2.3\n"})
    ok = _check(ws, type="file_matches", path="out.txt", pattern=r"(?m)^## Version \d+\.\d+\.\d+$")
    assert ok.passed
    bad = _check(ws, type="file_matches", path="out.txt", pattern=r"SECRET-[0-9]{4}")
    assert not bad.passed
    assert bad.detail == "the required pattern does not match"
    assert "SECRET" not in bad.detail


def test_a_pathological_pattern_is_stopped_by_the_time_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # (a+)+$ on "aaaa...!" backtracks for practically forever. The harness must not hang.
    monkeypatch.setattr(verify, "VERIFY_TIMEOUT_SECONDS", 1.0)
    ws = _ws(tmp_path, **{"out.txt": "a" * 40 + "!"})
    started = time.monotonic()
    result = _check(ws, type="file_matches", path="out.txt", pattern=r"(a+)+$")
    assert not result.passed
    assert result.detail == "the check took longer than 1 seconds and was stopped"
    assert time.monotonic() - started < 100


def test_checks_in_a_separate_process_ignore_files_in_the_current_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Isolated mode: a planted re.py or json.py in the current folder is never imported.
    planted = tmp_path / "cwd"
    planted.mkdir()
    for name in ("re.py", "json.py", "jsonschema.py"):
        (planted / name).write_text("raise SystemExit('planted module was imported')\n", encoding="utf-8")
    monkeypatch.chdir(planted)
    ws = _ws(tmp_path, **{"a.json": '{"n": 1}'})
    assert _check(ws, type="file_matches", path="a.json", pattern=r"\d").passed
    assert _check(ws, type="json_schema", path="a.json", schema={"type": "object"}).passed


@pytest.mark.parametrize(
    "data, message",
    [
        ({"pattern": "(unclosed"}, "not a valid regular expression"),
        ({"pattern": "a" * 501}, "at most 500 characters"),
        ({"pattern": ""}, "at least 1 character"),
    ],
)
def test_bad_patterns_are_refused_when_the_task_is_loaded(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ContractError, match=message):
        _spec(type="file_matches", path="out.txt", **data)


# ------------------------------------------------------------------------------------- json_schema

SCHEMA = {
    "type": "object",
    "required": ["name", "hidden_key"],
    "properties": {
        "name": {"type": "string"},
        "hidden_key": {"const": "SECRET-ANSWER"},
        "items": {"type": "array", "items": {"enum": ["SECRET-A", "SECRET-B"]}},
    },
    "additionalProperties": False,
}


def test_json_schema_passes(tmp_path: Path) -> None:
    good = {"name": "x", "hidden_key": "SECRET-ANSWER", "items": ["SECRET-A"]}
    ws = _ws(tmp_path, **{"out.json": json.dumps(good)})
    result = _check(ws, type="json_schema", path="out.json", schema=SCHEMA)
    assert result.passed and result.detail == "the file matches the schema"


def test_json_schema_failures_name_places_and_rules_but_never_expected_values(tmp_path: Path) -> None:
    bad = {"name": 5, "hidden_key": "guess", "items": ["SECRET-A", "nope"], "extra": True}
    ws = _ws(tmp_path, **{"out.json": json.dumps(bad)})
    result = _check(ws, type="json_schema", path="out.json", schema=SCHEMA)
    assert not result.passed
    # Locations come from the agent's own file; the expected values (the const, the enum, the type, the
    # name of the extra key that is not allowed) never appear.
    assert result.detail == (
        "the file breaks the schema in 4 place(s): at $: breaks the 'additionalProperties' rule; "
        "at $.hidden_key: breaks the 'const' rule; at $.items[1]: breaks the 'enum' rule (and 1 more)"
    )
    for secret in ("SECRET", "string", "extra"):
        assert secret not in result.detail
    # A missing required key is reported without its name.
    missing = _ws(tmp_path / "m", **{"out.json": "{}"})
    detail = _check(missing, type="json_schema", path="out.json", schema=SCHEMA).detail
    assert detail == "the file breaks the schema in 1 place(s): at $: breaks the 'required' rule"
    assert "name" not in detail.replace("the file", "")


@pytest.mark.parametrize(
    "text, detail",
    [
        ('{"a": 1,\n  oops}', "the file is not valid JSON (line 2, column 3)"),
        ('{"a": NaN}', "the file is not valid JSON (NaN is not allowed in JSON)"),
    ],
)
def test_json_schema_on_files_that_are_not_json(tmp_path: Path, text: str, detail: str) -> None:
    ws = _ws(tmp_path, **{"out.json": text})
    result = _check(ws, type="json_schema", path="out.json", schema={"type": "object"})
    assert not result.passed and result.detail == detail


def test_json_schema_on_a_very_deeply_nested_file_fails_safely(tmp_path: Path) -> None:
    # Whether Python can read JSON nested 100,000 levels deep depends on the version and the operating
    # system (Python 3.14 on Linux can). Either way the check must fail cleanly, not crash or hang.
    ws = _ws(tmp_path, **{"out.json": "[" * 100_000 + "]" * 100_000})
    result = _check(ws, type="json_schema", path="out.json", schema={"type": "object"})
    assert not result.passed
    assert result.detail in (
        "the file is nested too deeply to check",
        "the file breaks the schema in 1 place(s): at $: breaks the 'type' rule",
    )


def test_json_schema_never_downloads_a_referenced_schema(tmp_path: Path, schema_server: SchemaServer) -> None:
    ws = _ws(tmp_path, **{"out.json": '{"a": 1}'})
    remote = {"type": "object", "properties": {"a": {"$ref": schema_server.url}}}
    result = _check(ws, type="json_schema", path="out.json", schema=remote)
    assert not result.passed
    assert "remote schemas are never downloaded" in result.detail
    assert schema_server.hits == []
    local = {"$defs": {"n": {"type": "integer"}}, "properties": {"a": {"$ref": "#/$defs/n"}}}
    assert _check(ws, type="json_schema", path="out.json", schema=local).passed


@pytest.mark.parametrize(
    "schema, message",
    [
        ({"type": "no-such-type"}, "the verifier's schema is invalid"),
        ({"properties": {"a": {"x": float("nan")}}}, "not plain JSON"),
        ({"description": "x" * 100_001}, "too large"),
    ],
)
def test_bad_schemas_are_refused_when_the_task_is_loaded(schema: dict[str, Any], message: str) -> None:
    with pytest.raises(ContractError, match=message):
        _spec(type="json_schema", path="out.json", schema=schema)


def test_a_task_with_a_schema_survives_being_stored_and_read_back() -> None:
    # Resume reads the task back from the stored run document, so the "schema" field must round-trip.
    task = make_task(verification=[{"type": "json_schema", "path": "out.json", "schema": SCHEMA}])
    stored = document_data(task)
    assert stored["verification"][0]["schema"] == SCHEMA
    again = TaskContract.model_validate_json(json.dumps(stored))
    assert again == task and hash_document(document_data(again)) == hash_document(stored)


# --------------------------------------------------------------------------------- files_unchanged


def test_files_unchanged(tmp_path: Path) -> None:
    ws = _ws(tmp_path, **{"keep.txt": "original", "edit.txt": "original", "gone.txt": "original"})
    start = workspace_hashes(ws.root)
    listed = ["keep.txt", "edit.txt", "gone.txt", "new.txt", "never.txt"]
    spec = {"type": "files_unchanged", "paths": listed}
    first = _check(ws, start, **spec)
    assert first.passed and first.check == "files_unchanged"

    ws.write_text("edit.txt", "changed")
    (ws.root / "gone.txt").unlink()
    ws.write_text("new.txt", "created")
    result = _check(ws, start, **spec)
    assert not result.passed
    assert result.detail == "edit.txt was changed; gone.txt was deleted; new.txt was created"
    assert "original" not in result.detail and "changed" not in result.detail.replace("was changed", "")

    ws.write_text("edit.txt", "original")  # put back exactly: passes again
    (ws.root / "new.txt").unlink()
    ws.write_text("gone.txt", "original")
    assert _check(ws, start, **spec).passed


def test_files_unchanged_without_a_starting_record_fails(tmp_path: Path) -> None:
    result = _check(_ws(tmp_path), None, type="files_unchanged", paths=["a.txt"])
    assert not result.passed and result.detail == "this run has no record of its starting files"


def test_files_unchanged_refuses_duplicate_paths() -> None:
    with pytest.raises(ContractError, match="only once"):
        _spec(type="files_unchanged", paths=["a.txt", "A.txt"])


# --------------------------------------------------------------------------------- through a run

WRITE_OUT = {"name": "write_file", "arguments": {"path": "out.json", "content": '{"name": "x"}'}}
WRITE_DATA = {"name": "write_file", "arguments": {"path": "data.txt", "content": "tampered"}}


def _task(**extra: Any) -> dict[str, Any]:
    return {
        "inputs": [{"path": "data.txt", "content": "keep me"}],
        "deliverables": ["out.json"],
        "verification": [
            {"type": "json_schema", "path": "out.json", "schema": {"required": ["name"]}},
            {"type": "files_unchanged", "paths": ["data.txt"]},
            {"type": "file_contains_all", "path": "out.json", "texts": ["name", "x"]},
            {"type": "file_matches", "path": "out.json", "pattern": r'"name":\s*"x"'},
        ],
        **extra,
    }


def _run(tmp_path: Path, turns: list[dict[str, Any]], **extra: Any) -> tuple[Any, list[Any]]:
    with Harness(state_dir=tmp_path / "state") as h:
        result = h.run(make_task(**_task(**extra)), make_genome(), adapter=ScriptedAdapter(turns))
        return result, result.events()


def test_all_new_verifiers_pass_in_a_real_run(tmp_path: Path) -> None:
    result, events = _run(tmp_path, [{"tool_calls": [WRITE_OUT]}, {"text": "Done."}])
    assert result.status == "succeeded"
    started = next(e for e in events if e.type == "run.started").payload
    assert list(started["start_files"]) == ["data.txt"]
    checks = next(e for e in events if e.type == "verification.result").payload["checks"]
    assert [c["passed"] for c in checks] == [True, True, True, True]


def test_changing_a_protected_file_fails_verification_and_the_agent_is_told_which(tmp_path: Path) -> None:
    turns = [{"tool_calls": [WRITE_OUT, WRITE_DATA]}, {"text": "Done."}]
    result, _ = _run(tmp_path, turns, limits={"max_steps": 5, "max_tool_calls": 5, "max_attempts": 1})
    assert result.status == "failed"
    assert "files_unchanged: data.txt was changed" in result.reason


def test_a_task_file_with_every_new_verifier_loads(tmp_path: Path) -> None:
    doc = parse_document({"orbis_task": "1", "objective": "x", **_task()})
    assert isinstance(doc, TaskContract)
    assert [v.type for v in doc.verification] == [
        "json_schema",
        "files_unchanged",
        "file_contains_all",
        "file_matches",
    ]


def test_run_verifiers_keeps_order_and_failures_when_parallel(tmp_path: Path) -> None:
    ws = _ws(tmp_path, **{"out.txt": "Title\n## Version 1.2.3\n"})
    specs = [
        _spec(type="file_matches", path="out.txt", pattern=r"Version \d+\.\d+\.\d+"),
        _spec(type="file_contains", path="out.txt", text="not there"),
        _spec(type="file_matches", path="missing.txt", pattern="x"),
        _spec(type="file_exists", path="out.txt"),
    ]
    results = verify.run_verifiers(specs, ws)
    assert [r.passed for r in results] == [True, False, False, True]
    assert [r.check for r in results] == [f"{s.type} {s.path}" for s in specs]
