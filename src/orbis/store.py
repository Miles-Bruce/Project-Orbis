"""Persistent run store: runs and their hash-chained trace events, in one SQLite file.

Why SQLite: a single file, no server, and transactional, so state survives crashes and restarts.

Tamper evidence: each event stores ``hash = SHA-256(prev_hash || canonical(event))``. Editing, deleting or
reordering any stored event breaks the chain, which ``verify_chain`` detects. This is tamper-*evident*, not
tamper-*proof*: someone with write access can recompute the whole chain. The final hash is reported at
the end of every run so it can be recorded elsewhere.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import RunNotFound, StoreError
from .procs import pid_alive
from .redaction import Redactor

SCHEMA_VERSION = "1"
BUSY_SECONDS = 30  # how long to wait while others write: a team of agents on a slow disk needs a while
GENESIS_HASH = "0" * 64
ACTIVE_STATUSES = ("created", "running", "verifying", "awaiting_approval")
TERMINAL_STATUSES = (
    "succeeded",
    "failed",
    "rejected",
    "budget_exceeded",
    "timed_out",
    "cancelled",
    "interrupted",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    run_id           TEXT PRIMARY KEY,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL,
    finished_at      REAL,
    status           TEXT NOT NULL,
    task_id          TEXT,
    agent_ref        TEXT,
    provider         TEXT,
    model            TEXT,
    task_hash        TEXT,
    genome_hash      TEXT,
    policy_hash      TEXT,
    orbis_version    TEXT,
    pid              INTEGER,
    host             TEXT,
    workspace        TEXT,
    effective_tools  TEXT NOT NULL DEFAULT '[]',
    limits           TEXT NOT NULL DEFAULT '{}',
    usage            TEXT NOT NULL DEFAULT '{}',
    cost_usd         REAL NOT NULL DEFAULT 0,
    error            TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    last_seq         INTEGER NOT NULL DEFAULT 0,
    last_hash        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    run_id    TEXT NOT NULL REFERENCES runs(run_id),
    seq       INTEGER NOT NULL,
    ts        REAL NOT NULL,
    type      TEXT NOT NULL,
    actor     TEXT NOT NULL,
    payload   TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash      TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS checkpoints (
    run_id   TEXT PRIMARY KEY REFERENCES runs(run_id),
    seq      INTEGER NOT NULL,
    saved_at REAL NOT NULL,
    data     TEXT NOT NULL,
    sha256   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS comparison_log (
    seq       INTEGER PRIMARY KEY,
    ts        REAL NOT NULL,
    type      TEXT NOT NULL,
    comparison_id TEXT NOT NULL,
    payload   TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash      TEXT NOT NULL
);
"""

_UPDATABLE = frozenset(
    {
        "status",
        "finished_at",
        "provider",
        "model",
        "workspace",
        "effective_tools",
        "limits",
        "usage",
        "cost_usd",
        "error",
    }
)
_JSON_COLUMNS = frozenset({"effective_tools", "limits", "usage"})


def new_run_id() -> str:
    """Sortable, readable, unique: 20261211-153012-a1b2c3."""
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(3)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def event_hash(prev_hash: str, run_id: str, seq: int, ts: float, type_: str, actor: str, payload: str) -> str:
    body = _canonical(
        {"run_id": run_id, "seq": seq, "ts": ts, "type": type_, "actor": actor, "payload": payload}
    )
    return hashlib.sha256((prev_hash + "\n" + body).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Event:
    run_id: str
    seq: int
    ts: float
    type: str
    actor: str
    payload: dict[str, Any]
    prev_hash: str
    hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "seq": self.seq,
            "ts": self.ts,
            "type": self.type,
            "actor": self.actor,
            "payload": self.payload,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
        }


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    status: str
    created_at: float
    updated_at: float
    finished_at: float | None
    task_id: str | None
    agent_ref: str | None
    provider: str | None
    model: str | None
    task_hash: str | None
    genome_hash: str | None
    policy_hash: str | None
    orbis_version: str | None
    pid: int | None
    host: str | None
    workspace: str | None
    effective_tools: list[str] = field(default_factory=list)
    limits: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float = 0.0
    error: str | None = None
    cancel_requested: bool = False
    last_seq: int = 0
    last_hash: str = GENESIS_HASH


@dataclass(frozen=True)
class Checkpoint:
    """The latest saved state of a run (see harness: resume). ``seq`` is the trace event that announced it."""

    run_id: str
    seq: int
    saved_at: float
    data: dict[str, Any]
    sha256: str  # SHA-256 of the stored (redacted, canonical) JSON


def checkpoint_digest(data_json: str) -> str:
    return hashlib.sha256(data_json.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    checked: int
    first_bad_seq: int | None = None
    reason: str = ""


class Store:
    def __init__(
        self, state_dir: str | Path, redactor: Redactor | None = None, *, read_only: bool = False
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state_dir / "orbis.db"
        self.redactor = redactor or Redactor()
        self._conn = sqlite3.connect(self.db_path, timeout=BUSY_SECONDS, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._use_wal()
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute(f"PRAGMA busy_timeout={BUSY_SECONDS * 1000}")
        self._conn.executescript(_SCHEMA)
        version = "SELECT value FROM meta WHERE key='schema_version'"
        row = self._conn.execute(version).fetchone()
        if row is None:  # only then, because writing has to wait for everyone else who writes
            # "OR IGNORE": two programs may open a new database at the same moment.
            self._conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,)
            )
            row = self._conn.execute(version).fetchone()
        if row["value"] != SCHEMA_VERSION:
            raise StoreError(
                f"{self.db_path} uses schema version {row['value']}; this ORBIS expects {SCHEMA_VERSION}"
            )
        if read_only:  # for those who only show things: the database itself refuses any change
            self._conn.execute("PRAGMA query_only=ON")

    def _use_wal(self) -> None:
        """Only the first program to open a new database really changes something here. SQLite then doesn't
        wait for others, whatever the timeout says, so this does."""
        end = time.monotonic() + BUSY_SECONDS
        while True:
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or time.monotonic() > end:
                    raise
                time.sleep(0.01)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    # ----------------------------------------------------------------------------------------- runs

    def create_run(self, run_id: str, **fields: Any) -> None:
        now = time.time()
        allowed = {
            "task_id",
            "agent_ref",
            "provider",
            "model",
            "task_hash",
            "genome_hash",
            "policy_hash",
            "orbis_version",
            "workspace",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise StoreError(f"unknown run fields: {sorted(unknown)}")
        cols = ["run_id", "created_at", "updated_at", "status", "pid", "host", "last_hash", *fields]
        values = [run_id, now, now, "created", os.getpid(), socket.gethostname(), GENESIS_HASH]
        values += [self.redactor.value(v) for v in fields.values()]
        placeholders = ",".join("?" for _ in cols)
        with self._tx() as c:
            c.execute(f"INSERT INTO runs ({','.join(cols)}) VALUES ({placeholders})", values)

    def update_run(self, run_id: str, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise StoreError(f"cannot update run fields: {sorted(unknown)}")
        if not fields:
            return
        sets = []
        values: list[Any] = []
        for key, value in fields.items():
            sets.append(f"{key}=?")
            value = self.redactor.value(value)
            values.append(_canonical(value) if key in _JSON_COLUMNS else value)
        sets.append("updated_at=?")
        values.append(time.time())
        values.append(run_id)
        with self._tx() as c:
            cur = c.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id=?", values)
            if cur.rowcount == 0:
                raise RunNotFound(run_id)

    def get_run(self, run_id: str) -> RunRecord:
        row = self._conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFound(f"no run with id {run_id!r}")
        return _record(row)

    def find_run(self, id_or_prefix: str) -> RunRecord:
        """Exact id, or a unique prefix / suffix (e.g. the random part at the end)."""
        try:
            return self.get_run(id_or_prefix)
        except RunNotFound:
            pass
        pattern = id_or_prefix.replace("\\", "").replace("%", "").replace("_", "")
        if not pattern:
            raise RunNotFound("empty run id")
        rows = self._conn.execute(
            "SELECT * FROM runs WHERE run_id LIKE ? OR run_id LIKE ? LIMIT 3",
            (pattern + "%", "%" + pattern),
        ).fetchall()
        if not rows:
            raise RunNotFound(f"no run matches {id_or_prefix!r}")
        if len(rows) > 1:
            raise RunNotFound(f"{id_or_prefix!r} matches more than one run; use more characters")
        return _record(rows[0])

    def list_runs(self, limit: int = 20) -> list[RunRecord]:
        rows = self._conn.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [_record(r) for r in rows]

    def list_tasks(self, limit: int = 20) -> list[RunRecord]:
        """The newest runs that no other agent started, so a team counts once."""
        rows = self._conn.execute(
            "SELECT runs.* FROM runs LEFT JOIN events e ON e.run_id=runs.run_id AND e.seq=1 "
            "WHERE json_extract(e.payload, '$.parent') IS NULL ORDER BY runs.created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [_record(r) for r in rows]

    def request_cancel(self, run_id: str) -> bool:
        """Ask a run to stop before its next step. Returns False if the run already finished."""
        with self._tx() as c:
            cur = c.execute(
                f"UPDATE runs SET cancel_requested=1, updated_at=? WHERE run_id=? "
                f"AND status IN ({','.join('?' for _ in ACTIVE_STATUSES)})",
                (time.time(), run_id, *ACTIVE_STATUSES),
            )
            return cur.rowcount > 0

    def is_cancel_requested(self, run_id: str) -> bool:
        row = self._conn.execute("SELECT cancel_requested FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def reopen_interrupted_run(self, run_id: str) -> bool:
        """Claim an interrupted run for this process so it can continue. Atomic: of two processes trying to
        resume the same run at once, only one succeeds. Returns False if the run is not interrupted."""
        with self._tx() as c:
            cur = c.execute(
                "UPDATE runs SET status='running', pid=?, host=?, finished_at=NULL, error=NULL, "
                "cancel_requested=0, updated_at=? WHERE run_id=? AND status='interrupted'",
                (os.getpid(), socket.gethostname(), time.time(), run_id),
            )
            return cur.rowcount > 0

    def mark_interrupted_runs(self) -> list[str]:
        """Runs still 'active' whose process on this machine has died are marked 'interrupted'."""
        host = socket.gethostname()
        me = os.getpid()
        rows = self._conn.execute(
            f"SELECT run_id, pid FROM runs WHERE host=? AND status IN "
            f"({','.join('?' for _ in ACTIVE_STATUSES)})",
            (host, *ACTIVE_STATUSES),
        ).fetchall()
        marked: list[str] = []
        for row in rows:
            pid = row["pid"] or 0
            if pid == me or pid_alive(pid):
                continue
            self.append_event(
                row["run_id"],
                "run.interrupted",
                "harness",
                {"reason": f"process {pid} is no longer running; the run did not finish"},
            )
            self.update_run(row["run_id"], status="interrupted", finished_at=time.time())
            marked.append(row["run_id"])
        return marked

    # --------------------------------------------------------------------------------------- events

    def append_event(self, run_id: str, type_: str, actor: str, payload: dict[str, Any]) -> Event:
        with self._tx() as c:
            return self._append(c, run_id, type_, actor, payload)

    def _append(
        self, c: sqlite3.Connection, run_id: str, type_: str, actor: str, payload: dict[str, Any]
    ) -> Event:
        safe_payload = self.redactor.value(payload)
        payload_json = _canonical(safe_payload)
        row = c.execute("SELECT last_seq, last_hash FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFound(run_id)
        seq = int(row["last_seq"]) + 1
        prev = str(row["last_hash"])
        ts = time.time()
        digest = event_hash(prev, run_id, seq, ts, type_, actor, payload_json)
        c.execute(
            "INSERT INTO events (run_id, seq, ts, type, actor, payload, prev_hash, hash) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (run_id, seq, ts, type_, actor, payload_json, prev, digest),
        )
        c.execute(
            "UPDATE runs SET last_seq=?, last_hash=?, updated_at=? WHERE run_id=?",
            (seq, digest, ts, run_id),
        )
        return Event(run_id, seq, ts, type_, actor, safe_payload, prev, digest)

    # ---------------------------------------------------------------------------------- checkpoints

    def save_checkpoint(self, run_id: str, data: dict[str, Any], payload: dict[str, Any]) -> Event:
        """Replace the run's checkpoint with ``data`` (redacted first) and append a ``checkpoint.saved``
        event carrying ``payload`` plus the checkpoint's SHA-256, in one transaction: a crash can never
        leave a checkpoint without its event, or the other way round."""
        data_json = _canonical(self.redactor.value(data))
        digest = checkpoint_digest(data_json)
        with self._tx() as c:
            event = self._append(
                c, run_id, "checkpoint.saved", "harness", {**payload, "checkpoint_sha256": digest}
            )
            c.execute(
                "INSERT INTO checkpoints (run_id, seq, saved_at, data, sha256) VALUES (?,?,?,?,?) "
                "ON CONFLICT(run_id) DO UPDATE SET seq=excluded.seq, saved_at=excluded.saved_at, "
                "data=excluded.data, sha256=excluded.sha256",
                (run_id, event.seq, event.ts, data_json, digest),
            )
        return event

    def load_checkpoint(self, run_id: str) -> Checkpoint | None:
        """The latest checkpoint, or None. Its digest is recomputed from the stored text, so a checkpoint
        edited after it was saved no longer matches the hash in its (hash-chained) trace event."""
        row = self._conn.execute("SELECT * FROM checkpoints WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        return Checkpoint(
            run_id=row["run_id"],
            seq=row["seq"],
            saved_at=row["saved_at"],
            data=json.loads(row["data"]),
            sha256=checkpoint_digest(row["data"]),
        )

    def events(self, run_id: str) -> list[Event]:
        rows = self._conn.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
        return [_event(r) for r in rows]

    def latest_events(self, type_: str, limit: int) -> list[Event]:
        """The newest events of one type, over all runs, newest first."""
        rows = self._conn.execute(
            "SELECT * FROM events WHERE type=? ORDER BY ts DESC, seq DESC LIMIT ?", (type_, limit)
        ).fetchall()
        return [_event(r) for r in rows]

    def verify_chain(self, run_id: str) -> ChainReport:
        run = self.get_run(run_id)
        rows = self._conn.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
        prev = GENESIS_HASH
        for expected_seq, r in enumerate(rows, start=1):
            if r["seq"] != expected_seq:
                return ChainReport(False, expected_seq - 1, expected_seq, "an event is missing")
            if r["prev_hash"] != prev:
                return ChainReport(False, expected_seq - 1, r["seq"], "link to previous event broken")
            digest = event_hash(prev, run_id, r["seq"], r["ts"], r["type"], r["actor"], r["payload"])
            if digest != r["hash"]:
                return ChainReport(False, expected_seq - 1, r["seq"], "event content was modified")
            prev = digest
        if len(rows) != run.last_seq or prev != run.last_hash:
            return ChainReport(
                False, len(rows), len(rows) + 1, "chain does not end at the run's recorded final hash"
            )
        return ChainReport(True, len(rows))

    # --------------------------------------------------------------------------------- comparisons (M7)
    # One chain for all of them, so a comparison that was left out later would show. The chain's end is kept
    # in ``meta``: without it, cutting off the latest entries would go unnoticed.

    def log_comparison(self, comparison_id: str, type_: str, payload: dict[str, Any]) -> Event:
        safe_payload = self.redactor.value(payload)
        payload_json = _canonical(safe_payload)
        with self._tx() as c:
            head = self._comparison_head(c)
            last = c.execute("SELECT max(seq) AS seq FROM comparison_log").fetchone()["seq"] or 0
            if head is None or last > head[0]:
                raise StoreError(
                    f"the record of comparisons in {self.db_path} is damaged, so nothing can be added to it. "
                    "Look at it with `orbis comparisons list`; another --state-dir starts a new record"
                )
            (seq, prev), ts = (head[0] + 1, head[1]), time.time()
            digest = event_hash(prev, comparison_id, seq, ts, type_, "harness", payload_json)
            c.execute(
                "INSERT INTO comparison_log (seq, ts, type, comparison_id, payload, prev_hash, hash) "
                "VALUES (?,?,?,?,?,?,?)",
                (seq, ts, type_, comparison_id, payload_json, prev, digest),
            )
            c.execute(
                "INSERT INTO meta(key, value) VALUES ('comparison_head', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (f"{seq} {digest}",),
            )
        return Event(comparison_id, seq, ts, type_, "harness", safe_payload, prev, digest)

    def _comparison_head(self, c: sqlite3.Connection) -> tuple[int, str] | None:
        """The last entry's number and hash; None if that note itself can't be read."""
        row = c.execute("SELECT value FROM meta WHERE key='comparison_head'").fetchone()
        if row is None:
            return 0, GENESIS_HASH
        found = re.fullmatch(r"([0-9]{1,18}) ([0-9a-f]{64})", str(row["value"]))
        return (int(found[1]), found[2]) if found else None

    def comparison_log(self) -> list[Event]:
        """All entries. An unreadable one has an empty payload; ``verify_comparison_log`` tells."""
        rows = self._conn.execute("SELECT * FROM comparison_log ORDER BY seq").fetchall()
        return [
            Event(
                r["comparison_id"],
                r["seq"],
                r["ts"],
                r["type"],
                "harness",
                _payload(r["payload"]),
                r["prev_hash"],
                r["hash"],
            )
            for r in rows
        ]

    def verify_comparison_log(self) -> ChainReport:
        prev, count = GENESIS_HASH, 0
        for r in self._conn.execute("SELECT * FROM comparison_log ORDER BY seq"):
            count += 1
            if r["seq"] != count:
                return ChainReport(False, count - 1, count, "an entry is missing")
            digest = event_hash(
                prev, r["comparison_id"], r["seq"], r["ts"], r["type"], "harness", r["payload"]
            )
            if r["prev_hash"] != prev or digest != r["hash"]:
                return ChainReport(False, count - 1, r["seq"], "an entry was modified")
            prev = digest
        if (count, prev) != self._comparison_head(self._conn):
            return ChainReport(False, count, count + 1, "entries at the end are missing")
        return ChainReport(True, count)


def _event(r: sqlite3.Row) -> Event:
    return Event(
        r["run_id"],
        r["seq"],
        r["ts"],
        r["type"],
        r["actor"],
        _payload(r["payload"]),
        r["prev_hash"],
        r["hash"],
    )


def _payload(text: Any) -> dict[str, Any]:
    try:
        found = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def _record(row: sqlite3.Row) -> RunRecord:
    return RunRecord(
        run_id=row["run_id"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        finished_at=row["finished_at"],
        task_id=row["task_id"],
        agent_ref=row["agent_ref"],
        provider=row["provider"],
        model=row["model"],
        task_hash=row["task_hash"],
        genome_hash=row["genome_hash"],
        policy_hash=row["policy_hash"],
        orbis_version=row["orbis_version"],
        pid=row["pid"],
        host=row["host"],
        workspace=row["workspace"],
        effective_tools=json.loads(row["effective_tools"]),
        limits=json.loads(row["limits"]),
        usage=json.loads(row["usage"]),
        cost_usd=row["cost_usd"],
        error=row["error"],
        cancel_requested=bool(row["cancel_requested"]),
        last_seq=row["last_seq"],
        last_hash=row["last_hash"],
    )
