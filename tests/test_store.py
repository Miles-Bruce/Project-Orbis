from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from orbis.errors import RunNotFound, StoreError
from orbis.redaction import Redactor
from orbis.store import Store, new_run_id
from orbis.trace import render, safe, to_jsonl

# Built at runtime so secret scanners do not flag this obviously fake key.
FAKE_KEY = "sk-" + "ant-api03-" + "ABCDEFGHIJKLMNOP"


def _store(tmp_path: Path, **kw: object) -> Store:
    return Store(tmp_path / "state", **kw)  # type: ignore[arg-type]


def _run_with_events(store: Store, n: int = 3) -> str:
    rid = new_run_id()
    store.create_run(rid, task_id="t", agent_ref="a@0.1.0")
    for i in range(n):
        store.append_event(rid, "test.event", "harness", {"i": i, "text": f"event {i}"})
    return rid


def all_state_bytes(state_dir: Path) -> bytes:
    return b"".join(p.read_bytes() for p in state_dir.iterdir() if p.name.startswith("orbis.db"))


def test_run_lifecycle_and_lookup(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store)
        store.update_run(rid, status="running", usage={"tokens": 5}, cost_usd=0.01)
        rec = store.get_run(rid)
        assert rec.status == "running"
        assert rec.usage == {"tokens": 5}
        assert rec.last_seq == 3
        assert store.find_run(rid[-6:]).run_id == rid  # suffix (the random part)
        assert store.find_run(rid[:-3]).run_id == rid  # prefix
        assert [r.run_id for r in store.list_runs()] == [rid]
        with pytest.raises(RunNotFound):
            store.find_run("does-not-exist")
        with pytest.raises(StoreError):
            store.update_run(rid, last_hash="0")  # not an updatable field


def test_state_survives_a_new_process(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 4)
    code = (
        "import sys; from orbis.store import Store; "
        "s = Store(sys.argv[1]); r = s.get_run(sys.argv[2]); "
        "print(r.last_seq, len(s.events(sys.argv[2])), s.verify_chain(sys.argv[2]).ok)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path / "state"), rid],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.split() == ["4", "4", "True"]


def test_chain_verifies_when_untouched(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 5)
        report = store.verify_chain(rid)
        assert report.ok and report.checked == 5


def _raw(tmp_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(tmp_path / "state" / "orbis.db", isolation_level=None)


def test_chain_detects_modified_payload(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 5)
    with _raw(tmp_path) as raw:
        raw.execute("UPDATE events SET payload=? WHERE run_id=? AND seq=3", ('{"i":99,"text":"forged"}', rid))
    with _store(tmp_path) as store:
        report = store.verify_chain(rid)
        assert not report.ok and report.first_bad_seq == 3 and "modified" in report.reason


def test_chain_detects_deleted_middle_event(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 5)
    with _raw(tmp_path) as raw:
        raw.execute("DELETE FROM events WHERE run_id=? AND seq=2", (rid,))
    with _store(tmp_path) as store:
        assert not store.verify_chain(rid).ok


def test_chain_detects_truncated_tail(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 5)
    with _raw(tmp_path) as raw:
        raw.execute("DELETE FROM events WHERE run_id=? AND seq=5", (rid,))
    with _store(tmp_path) as store:
        report = store.verify_chain(rid)
        assert not report.ok and "final hash" in report.reason


def test_chain_detects_reordering(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 3)
    with _raw(tmp_path) as raw:
        raw.execute("UPDATE events SET type='swapped' WHERE run_id=? AND seq=1", (rid,))
    with _store(tmp_path) as store:
        assert not store.verify_chain(rid).ok


def test_secrets_never_reach_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "super-secret-value-123456"
    monkeypatch.setenv("MY_API_KEY", secret)
    redactor = Redactor.from_env(["MY_API_KEY"])
    with _store(tmp_path, redactor=redactor) as store:
        rid = new_run_id()
        store.create_run(rid, task_id="t")
        store.append_event(
            rid,
            "test",
            "agent",
            {"nested": {"list": [f"key is {secret}", FAKE_KEY]}},
        )
        store.update_run(rid, error=f"boom {secret}")
        ev = store.events(rid)[0]
        assert "[REDACTED:MY_API_KEY]" in ev.payload["nested"]["list"][0]
        assert "sk-ant-api03" not in ev.payload["nested"]["list"][1]
    data = all_state_bytes(tmp_path / "state")
    assert secret.encode() not in data
    assert FAKE_KEY.encode() not in data


def test_dead_process_runs_are_marked_interrupted(tmp_path: Path) -> None:
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 1)
        store.update_run(rid, status="running")
        with _raw(tmp_path) as raw:
            raw.execute("UPDATE runs SET pid=? WHERE run_id=?", (dead.pid, rid))
        alive = _run_with_events(store, 1)  # owned by this (live) process
        store.update_run(alive, status="running")
        assert store.mark_interrupted_runs() == [rid]
        assert store.get_run(rid).status == "interrupted"
        assert store.events(rid)[-1].type == "run.interrupted"
        assert store.get_run(alive).status == "running"
        assert store.verify_chain(rid).ok


def test_cancel_only_affects_active_runs(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = _run_with_events(store, 1)
        assert store.request_cancel(rid)
        assert store.is_cancel_requested(rid)
        store.update_run(rid, status="succeeded")
        other = _run_with_events(store, 1)
        store.update_run(other, status="failed")
        assert not store.request_cancel(other)


def test_schema_version_mismatch_is_reported(tmp_path: Path) -> None:
    _store(tmp_path).close()
    with _raw(tmp_path) as raw:
        raw.execute("UPDATE meta SET value='999' WHERE key='schema_version'")
    with pytest.raises(StoreError, match="schema version"):
        _store(tmp_path)


def test_rendering_strips_terminal_escapes(tmp_path: Path) -> None:
    with _store(tmp_path) as store:
        rid = new_run_id()
        store.create_run(rid, task_id="t")
        store.append_event(
            rid, "agent.claimed_done", "agent", {"attempt": 1, "text": "done\x1b[2J\x1b]0;pwned\x07"}
        )
        out = render(store.get_run(rid), store.events(rid))
        assert "\x1b" not in out and "\x07" not in out
        assert "final trace hash" in out
        assert len(to_jsonl(store.events(rid)).splitlines()) == 1
    assert safe("a\nb" * 100, 20).endswith("...")


def test_opening_does_not_wait_for_those_who_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("orbis.store.BUSY_SECONDS", 0)
    with Store(tmp_path) as writer:
        writer._conn.execute("BEGIN IMMEDIATE")
        with Store(tmp_path) as other:
            assert other.list_runs() == []
        writer._conn.execute("ROLLBACK")


def test_many_programs_may_open_a_new_database_at_once(tmp_path: Path) -> None:
    for n in range(10):
        folder = tmp_path / str(n)
        together = threading.Barrier(8)

        def open_it(folder: Path, together: threading.Barrier) -> None:
            together.wait()
            Store(folder).close()

        with ThreadPoolExecutor(8) as pool:
            for done in [pool.submit(open_it, folder, together) for _ in range(8)]:
                done.result()
