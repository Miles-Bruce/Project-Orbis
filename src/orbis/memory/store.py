"""The lossless memory store (M3 step 2, docs/memory-store.md §3 to §6, docs/milestone-3.md).

Every item is cut into pieces by the content-defined chunker, each piece is identified by its SHA-256 and
kept once per scope, compressed with zstd when that makes it smaller, and the item is recorded as a
"manifest": the ordered list of its pieces, its length, its whole SHA-256, and where it came from.

The promises, each checked by tests:

- **Exact:** reading an item re-hashes every piece and the whole item; any mismatch raises
  ``MemoryCorruption``. Wrong data is never returned (T42). Decompression is capped (T43).
- **Scopes are separate:** pieces are deduplicated only within one scope, and a missing item gets the same
  answer whether or not its scope exists (T41).
- **Limits:** a cap per item and per scope, checked inside the transaction, so a refused store leaves
  nothing behind.
- **No secrets:** content holding a named secret or an API-key shape is refused before anything is
  written (T44).
- **Forget means gone from this file:** forgetting deletes the manifest and every piece no other item uses,
  with SQLite's ``secure_delete`` on, then ``VACUUM`` rewrites the file. Copies elsewhere (backups,
  snapshots, SSD blocks) are out of reach.

The store is its own SQLite file (``.orbis/memory.db``), separate from the run history. It uses SQLite's
rollback journal rather than WAL, so deleted data doesn't linger in a write-ahead log after a forget.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..contracts import MemorySettings
from ..errors import MemoryCorruption, MemoryNotFound, MemoryQuotaExceeded, MemoryStoreError
from . import codec
from .chunker import ChunkerParams, Chunking, iter_pieces
from .guard import check_no_secrets

FORMAT_VERSION = "1"

# The store's defaults, chosen by the benchmark's fixed rule (docs/milestone-3.md): the setting with the
# smallest total stored size across the text corpora, unless more than 2x slower to ingest than the
# runner-up. Result: evaluations/memory/results/2026-12-22-win11-laptop.json, `cdc-2k-z19-dict`. The
# dictionary part is not on by default yet: the store doesn't train dictionaries by itself (only
# ``train_dictionary``), so that waits for automatic training. A test keeps these equal to the results file.
STORE_CHUNKER = ChunkerParams(min_size=512, avg_size=2 * 1024, max_size=16 * 1024)
STORE_LEVEL = 19
CODEC_RAW = 0
CODEC_ZSTD = 1

# What each row costs against max_scope_bytes, besides the variable-length text in it. These are generous
# estimates of SQLite's row and index sizes (a piece row holds its 32-byte hash twice, in the table and in
# its index), so the counted bytes grow with everything a caller can add, not just with new piece data.
PIECE_ROW_BYTES = 96
ITEM_ROW_BYTES = 128
PIECE_REF_BYTES = 24


def _item_cost(name: str, source_json: str, chunker_json: str, pieces: int) -> int:
    """Counted bytes for one stored version, apart from its new pieces. The name is counted twice: it is
    also in the (scope, name, version) index."""
    text = (
        2 * len(name.encode("utf-8")) + len(source_json.encode("utf-8")) + len(chunker_json.encode("utf-8"))
    )
    return ITEM_ROW_BYTES + text + PIECE_REF_BYTES * pieces


SCOPE_RE = re.compile(r"^(?:private|project):[a-z0-9][a-z0-9-]{0,63}$")
# Item names: letters, digits and . _ - / (so "notes/2026/plan.md" works), starting with a letter or digit.
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS scopes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    used_bytes INTEGER NOT NULL DEFAULT 0,  -- counted bytes (see _item_cost and _piece_cost)
    versions INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS dictionaries (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    sha256 BLOB NOT NULL,
    data BLOB NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    hash BLOB NOT NULL,
    codec INTEGER NOT NULL,
    dict_id INTEGER REFERENCES dictionaries(id),
    raw_len INTEGER NOT NULL,
    refcount INTEGER NOT NULL,
    data BLOB NOT NULL,
    UNIQUE (scope_id, hash)
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    size INTEGER NOT NULL,
    sha256 BLOB NOT NULL,
    chunker TEXT NOT NULL,
    created_at TEXT NOT NULL,
    source TEXT NOT NULL,
    UNIQUE (scope_id, name, version)
);
CREATE TABLE IF NOT EXISTS item_chunks (
    item_id INTEGER NOT NULL REFERENCES items(id),
    seq INTEGER NOT NULL,
    chunk_id INTEGER NOT NULL REFERENCES chunks(id),
    offset INTEGER NOT NULL,
    PRIMARY KEY (item_id, seq)
) WITHOUT ROWID;
"""


@dataclass(frozen=True)
class ItemInfo:
    scope: str
    name: str
    version: int
    size: int
    sha256: str
    created_at: str
    source: dict[str, Any]
    pieces: int
    versions: int = 1  # how many versions of this name exist (filled in by list_items)


@dataclass(frozen=True)
class AddResult:
    item: ItemInfo
    already_stored: bool  # the latest version already had exactly this content, so nothing changed
    new_pieces: int
    new_stored_bytes: int


@dataclass(frozen=True)
class ForgetResult:
    scope: str
    name: str
    versions: list[int]
    pieces_deleted: int
    bytes_freed: int


@dataclass(frozen=True)
class ScopeStats:
    scope: str
    names: int
    versions: int
    logical_bytes: int  # the size of every stored version, added up
    pieces: int
    unique_bytes: int  # the pieces' size before compression
    stored_bytes: int  # the pieces' size as stored (compressed or raw); excludes index and file overhead
    counted_bytes: int  # what counts against max_scope_bytes: pieces plus names, provenance and manifests
    dictionary_bytes: int = 0  # trained compression dictionaries


@dataclass(frozen=True)
class StoreStats:
    scopes: list[ScopeStats]
    file_bytes: int  # the whole database file: pieces, manifests, indexes, free pages

    @property
    def logical_bytes(self) -> int:
        return sum(s.logical_bytes for s in self.scopes)

    @property
    def savings(self) -> float | None:
        """1 - file size / logical size, counting all overhead. None when nothing is stored."""
        return 1 - self.file_bytes / self.logical_bytes if self.logical_bytes else None


@dataclass
class VerifyReport:
    pieces_checked: int = 0
    items_checked: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def check_scope(scope: str) -> str:
    if not isinstance(scope, str) or not SCOPE_RE.fullmatch(scope):
        raise MemoryStoreError(
            f"invalid memory scope {scope!r}: use private:<agent> or project:<name> "
            "(lower-case letters, digits and dashes)"
        )
    return scope


def check_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or "//" in name or name.endswith("/"):
        raise MemoryStoreError(
            f"invalid item name {name!r}: use up to 200 letters, digits and . _ - /, starting with a letter "
            "or digit"
        )
    return name


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _not_found(scope: str, name: str, version: int | None) -> MemoryNotFound:
    which = f"{name!r} version {version}" if version is not None else repr(name)
    return MemoryNotFound(f"no item {which} in {scope}")


class MemoryStore:
    """One memory database file. Not safe to share between threads; open one per thread or process.

    ``chunker`` and ``level`` apply to what this connection stores (each manifest records them, so items
    stored with other settings still read). ``level=None`` stores pieces uncompressed (deduplication only,
    a benchmark variant). With ``use_dictionary``, new pieces are compressed with the scope's newest
    trained dictionary, if it has one (see ``train_dictionary``).
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        settings: MemorySettings | None = None,
        *,
        chunker: Chunking = STORE_CHUNKER,
        level: int | None = STORE_LEVEL,
        use_dictionary: bool = False,
    ) -> None:
        if level is not None and (type(level) is not int or not 1 <= level <= codec.MAX_LEVEL):
            raise MemoryStoreError(f"zstd level must be 1 to {codec.MAX_LEVEL} (or None), got {level!r}")
        self.path = Path(path)
        self.settings = settings or MemorySettings()
        self.chunker = chunker
        self.level = level
        self.use_dictionary = use_dictionary
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=DELETE")  # no write-ahead log keeping deleted data
        self._conn.execute("PRAGMA secure_delete=ON")  # deleted content is overwritten with zeros
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=10000")
        # One transaction for the whole schema, so a new file costs one wait for the disk, not one per table.
        self._conn.executescript(
            f"BEGIN IMMEDIATE;\n{SCHEMA}\nINSERT OR IGNORE INTO meta (key, value) "
            f"VALUES ('format', '{FORMAT_VERSION}');\nCOMMIT;"
        )
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'format'").fetchone()
        if row[0] != FORMAT_VERSION:
            self._conn.close()
            raise MemoryStoreError(
                f"{self.path} uses memory store format {row[0]}; this ORBIS reads format {FORMAT_VERSION}"
            )

    # ----------------------------------------------------------------------------------- plumbing

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> MemoryStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def _scope_id(self, scope: str, create: bool = False) -> int | None:
        row = self._conn.execute("SELECT id FROM scopes WHERE name = ?", (scope,)).fetchone()
        if row is not None:
            return int(row[0])
        if not create:
            return None
        return int(self._conn.execute("INSERT INTO scopes (name) VALUES (?)", (scope,)).lastrowid or 0)

    def _item_row(self, scope: str, name: str, version: int | None) -> tuple[Any, ...]:
        scope_id = self._scope_id(check_scope(scope))
        check_name(name)
        row = None
        if scope_id is not None:
            sql = (
                "SELECT id, version, size, sha256, created_at, source, chunker FROM items "
                "WHERE scope_id = ? AND name = ? "
            )
            if version is None:
                row = self._conn.execute(sql + "ORDER BY version DESC LIMIT 1", (scope_id, name)).fetchone()
            else:
                row = self._conn.execute(sql + "AND version = ?", (scope_id, name, version)).fetchone()
        if row is None:
            raise _not_found(scope, name, version)
        return (scope_id, *row)

    def _info(self, scope: str, name: str, row: tuple[Any, ...], versions: int = 1) -> ItemInfo:
        _scope_id, item_id, version, size, sha, created_at, source, _chunker = row
        pieces = self._conn.execute(
            "SELECT COUNT(*) FROM item_chunks WHERE item_id = ?", (item_id,)
        ).fetchone()
        return ItemInfo(
            scope=scope,
            name=name,
            version=int(version),
            size=int(size),
            sha256=bytes(sha).hex(),
            created_at=created_at,
            source=json.loads(source),
            pieces=int(pieces[0]),
            versions=versions,
        )

    def _dictionary(self, dict_id: int | None, cache: dict[int, bytes]) -> bytes | None:
        if dict_id is None:
            return None
        if dict_id not in cache:
            row = self._conn.execute(
                "SELECT data, sha256 FROM dictionaries WHERE id = ?", (dict_id,)
            ).fetchone()
            if row is None or hashlib.sha256(row[0]).digest() != bytes(row[1]):
                raise MemoryCorruption(f"compression dictionary {dict_id} is missing or damaged")
            cache[dict_id] = bytes(row[0])
        return cache[dict_id]

    def _decode(
        self,
        codec_id: int,
        dict_id: int | None,
        raw_len: int,
        data: bytes,
        expected: bytes,
        cache: dict[int, bytes],
    ) -> bytes:
        """One piece's original bytes, checked against its recorded size and SHA-256."""
        if codec_id == CODEC_RAW:
            raw = bytes(data)
            if len(raw) != raw_len:
                raise MemoryCorruption(f"a stored piece is {len(raw)} bytes, not its recorded {raw_len}")
        elif codec_id == CODEC_ZSTD:
            raw = codec.decompress(bytes(data), raw_len, self._dictionary(dict_id, cache))
        else:
            raise MemoryCorruption(f"a stored piece has an unknown codec ({codec_id})")
        if hashlib.sha256(raw).digest() != bytes(expected):
            raise MemoryCorruption(
                "a stored piece does not match its SHA-256 (the data was changed or damaged)"
            )
        return raw

    # ------------------------------------------------------------------------------------ writing

    def add(
        self,
        scope: str,
        name: str,
        data: bytes,
        *,
        source: Mapping[str, Any],
        named_secrets: Mapping[str, str] | None = None,
    ) -> AddResult:
        """Store ``data`` as the next version of ``name`` in ``scope``.

        If the latest version already holds exactly this content, nothing changes and that version is
        returned (so storing twice, for example after a resumed run, is harmless).
        """
        check_scope(scope)
        check_name(name)
        data = bytes(data)
        if len(data) > self.settings.max_item_bytes:
            raise MemoryQuotaExceeded(
                f"the item is {len(data):,} bytes; the limit per item is {self.settings.max_item_bytes:,}"
            )
        source_json = json.dumps(dict(source), sort_keys=True, ensure_ascii=False)
        check_no_secrets(name.encode("utf-8"), named_secrets, "the item name")
        check_no_secrets(source_json.encode("utf-8"), named_secrets, "the source information")
        check_no_secrets(data, named_secrets)
        digest = hashlib.sha256(data).digest()
        chunker_json = json.dumps({**self.chunker.describe(), "zstd_level": self.level}, sort_keys=True)
        with self._transaction() as conn:
            scope_id = self._scope_id(scope, create=True)
            latest = conn.execute(
                "SELECT id, version, size, sha256, created_at, source, chunker FROM items "
                "WHERE scope_id = ? AND name = ? ORDER BY version DESC LIMIT 1",
                (scope_id, name),
            ).fetchone()
            if latest is not None and bytes(latest[3]) == digest:
                return AddResult(self._info(scope, name, (scope_id, *latest)), True, 0, 0)
            used, versions = conn.execute(
                "SELECT used_bytes, versions FROM scopes WHERE id = ?", (scope_id,)
            ).fetchone()
            if versions >= self.settings.max_scope_items:
                raise MemoryQuotaExceeded(
                    f"{scope} already holds {versions:,} stored versions; the limit per scope is "
                    f"{self.settings.max_scope_items:,}"
                )
            version = int(latest[1]) + 1 if latest is not None else 1
            dict_id: int | None = None
            dictionary: bytes | None = None
            if self.use_dictionary and self.level is not None:
                row = conn.execute(
                    "SELECT id FROM dictionaries WHERE scope_id = ? ORDER BY id DESC LIMIT 1", (scope_id,)
                ).fetchone()
                if row is not None:
                    dict_id = int(row[0])
                    dictionary = self._dictionary(dict_id, {})
            created_at = _now()
            item_id = conn.execute(
                "INSERT INTO items (scope_id, name, version, size, sha256, chunker, created_at, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (scope_id, name, version, len(data), digest, chunker_json, created_at, source_json),
            ).lastrowid
            new_pieces = new_bytes = offset = pieces = 0
            for seq, piece in enumerate(iter_pieces(data, self.chunker)):
                pieces += 1
                piece_hash = hashlib.sha256(piece).digest()
                row = conn.execute(
                    "SELECT id FROM chunks WHERE scope_id = ? AND hash = ?", (scope_id, piece_hash)
                ).fetchone()
                if row is not None:
                    chunk_id = int(row[0])
                    conn.execute("UPDATE chunks SET refcount = refcount + 1 WHERE id = ?", (chunk_id,))
                else:
                    codec_id, payload, used_dict = CODEC_RAW, piece, None
                    if self.level is not None:
                        packed = codec.compress(piece, self.level, dictionary)
                        if len(packed) < len(piece):
                            codec_id, payload, used_dict = CODEC_ZSTD, packed, dict_id
                    chunk_id = int(
                        conn.execute(
                            "INSERT INTO chunks (scope_id, hash, codec, dict_id, raw_len, refcount, data) "
                            "VALUES (?, ?, ?, ?, ?, 1, ?)",
                            (scope_id, piece_hash, codec_id, used_dict, len(piece), payload),
                        ).lastrowid
                        or 0
                    )
                    new_pieces += 1
                    new_bytes += len(payload)
                conn.execute(
                    "INSERT INTO item_chunks (item_id, seq, chunk_id, offset) VALUES (?, ?, ?, ?)",
                    (item_id, seq, chunk_id, offset),
                )
                offset += len(piece)
            cost = (
                new_bytes + PIECE_ROW_BYTES * new_pieces + _item_cost(name, source_json, chunker_json, pieces)
            )
            if used + cost > self.settings.max_scope_bytes:
                raise MemoryQuotaExceeded(
                    f"storing this would put {scope} at {used + cost:,} counted bytes (pieces, names, "
                    f"provenance and manifests); the limit per scope is {self.settings.max_scope_bytes:,}"
                )
            conn.execute(
                "UPDATE scopes SET used_bytes = used_bytes + ?, versions = versions + 1 WHERE id = ?",
                (cost, scope_id),
            )
            info = ItemInfo(
                scope=scope,
                name=name,
                version=version,
                size=len(data),
                sha256=digest.hex(),
                created_at=created_at,
                source=json.loads(source_json),
                pieces=pieces,
            )
        return AddResult(info, False, new_pieces, new_bytes)

    def forget(self, scope: str, name: str, version: int | None = None) -> ForgetResult:
        """Delete one version (or every version) of an item, then compact the file. Owner-only."""
        if version is None:
            self._item_row(scope, name, None)  # raises if there is nothing to forget
        else:
            self._item_row(scope, name, version)
        scope_id = self._scope_id(scope)
        with self._transaction() as conn:
            sql = "SELECT id, version FROM items WHERE scope_id = ? AND name = ?"
            params: tuple[Any, ...] = (scope_id, name)
            if version is not None:
                sql += " AND version = ?"
                params += (version,)
            rows = conn.execute(sql, params).fetchall()
            item_cost = 0
            for item_id, _version in rows:
                name_, source_, chunker_, refs = conn.execute(
                    "SELECT name, source, chunker, "
                    "(SELECT COUNT(*) FROM item_chunks WHERE item_id = items.id) FROM items WHERE id = ?",
                    (item_id,),
                ).fetchone()
                item_cost += _item_cost(name_, source_, chunker_, refs)
                conn.execute(
                    "UPDATE chunks SET refcount = refcount - "
                    "(SELECT COUNT(*) FROM item_chunks WHERE item_id = ? AND chunk_id = chunks.id) "
                    "WHERE id IN (SELECT chunk_id FROM item_chunks WHERE item_id = ?)",
                    (item_id, item_id),
                )
                conn.execute("DELETE FROM item_chunks WHERE item_id = ?", (item_id,))
                conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            freed = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM chunks "
                "WHERE scope_id = ? AND refcount <= 0",
                (scope_id,),
            ).fetchone()
            conn.execute("DELETE FROM chunks WHERE scope_id = ? AND refcount <= 0", (scope_id,))
            conn.execute(
                "UPDATE scopes SET used_bytes = used_bytes - ?, versions = versions - ? WHERE id = ?",
                (item_cost + int(freed[1]) + PIECE_ROW_BYTES * int(freed[0]), len(rows), scope_id),
            )
            left = conn.execute("SELECT COUNT(*) FROM items WHERE scope_id = ?", (scope_id,)).fetchone()[0]
            if not left:
                conn.execute("DELETE FROM dictionaries WHERE scope_id = ?", (scope_id,))
                conn.execute("DELETE FROM scopes WHERE id = ?", (scope_id,))
        self._conn.execute("VACUUM")
        return ForgetResult(scope, name, sorted(int(r[1]) for r in rows), int(freed[0]), int(freed[1]))

    def train_dictionary(self, scope: str, size: int) -> int:
        """Train a zstd dictionary of at most ``size`` bytes from the pieces ``scope`` already holds, and
        keep it for the pieces stored after it (by connections opened with ``use_dictionary``). Returns its
        row id. Pieces stored earlier are not recompressed.

        Only the scope's own content is used, so a dictionary never carries one scope's text into another,
        and nothing reaches it that didn't pass the secret check on the way in. Its bytes count against the
        scope's limit. Owner-only (the benchmark uses it); agents can't train dictionaries.
        """
        check_scope(scope)
        if isinstance(size, bool) or not 256 <= size <= 1 << 20:
            raise MemoryStoreError(f"dictionary size must be 256 bytes to 1 MiB, got {size!r}")
        scope_id = self._scope_id(scope)
        if scope_id is None:
            raise MemoryStoreError(f"{scope} holds nothing to train a dictionary from")
        cache: dict[int, bytes] = {}
        samples = [
            self._decode(codec_id, dict_id, raw_len, data, piece_hash, cache)
            for codec_id, dict_id, raw_len, data, piece_hash in self._conn.execute(
                "SELECT codec, dict_id, raw_len, data, hash FROM chunks WHERE scope_id = ? ORDER BY id",
                (scope_id,),
            )
        ]
        try:
            dictionary = codec.train_dictionary(samples, size)
        except Exception as exc:  # zstd refuses when the samples are too few or too small
            raise MemoryStoreError(
                f"{scope} doesn't hold enough data to train a {size:,}-byte dictionary ({exc})"
            ) from None
        with self._transaction() as conn:
            used = conn.execute("SELECT used_bytes FROM scopes WHERE id = ?", (scope_id,)).fetchone()[0]
            if used + len(dictionary) > self.settings.max_scope_bytes:
                raise MemoryQuotaExceeded(
                    f"a {len(dictionary):,}-byte dictionary would put {scope} at {used + len(dictionary):,} "
                    f"counted bytes; the limit per scope is {self.settings.max_scope_bytes:,}"
                )
            dict_row = conn.execute(
                "INSERT INTO dictionaries (scope_id, sha256, data, created_at) VALUES (?, ?, ?, ?)",
                (scope_id, hashlib.sha256(dictionary).digest(), dictionary, _now()),
            ).lastrowid
            conn.execute(
                "UPDATE scopes SET used_bytes = used_bytes + ? WHERE id = ?", (len(dictionary), scope_id)
            )
        return int(dict_row or 0)

    def vacuum(self) -> None:
        """Rewrite the file without free pages, so its size is what the content really takes."""
        self._conn.execute("VACUUM")

    # ------------------------------------------------------------------------------------ reading

    def info(self, scope: str, name: str, version: int | None = None) -> ItemInfo:
        return self._info(scope, name, self._item_row(scope, name, version))

    def read(self, scope: str, name: str, version: int | None = None) -> bytes:
        """The item's exact bytes. Every piece and the whole item are checked against their SHA-256."""
        row = self._item_row(scope, name, version)
        scope_id, item_id, _version, size, sha = row[:5]
        cache: dict[int, bytes] = {}
        parts = [
            self._decode(codec_id, dict_id, raw_len, data, piece_hash, cache)
            for codec_id, dict_id, raw_len, data, piece_hash in self._conn.execute(
                "SELECT c.codec, c.dict_id, c.raw_len, c.data, c.hash FROM item_chunks ic "
                "JOIN chunks c ON c.id = ic.chunk_id AND c.scope_id = ? WHERE ic.item_id = ? ORDER BY ic.seq",
                (scope_id, item_id),
            )
        ]
        out = b"".join(parts)
        if len(out) != size or hashlib.sha256(out).digest() != bytes(sha):
            raise MemoryCorruption(f"{scope} {name!r} does not rebuild to its recorded size and SHA-256")
        return out

    def read_range(self, scope: str, name: str, start: int, length: int, version: int | None = None) -> bytes:
        """``length`` bytes from ``start``, checking the SHA-256 of each piece it touches (not the whole)."""
        if start < 0 or length < 0:
            raise MemoryStoreError("start and length must not be negative")
        row = self._item_row(scope, name, version)
        scope_id, item_id, _version, size = row[:4]
        end = min(start + length, int(size))
        if start >= end:
            return b""
        cache: dict[int, bytes] = {}
        out = bytearray()
        for offset, codec_id, dict_id, raw_len, data, piece_hash in self._conn.execute(
            "SELECT ic.offset, c.codec, c.dict_id, c.raw_len, c.data, c.hash FROM item_chunks ic "
            "JOIN chunks c ON c.id = ic.chunk_id AND c.scope_id = ? "
            "WHERE ic.item_id = ? AND ic.offset < ? AND ic.offset + c.raw_len > ? ORDER BY ic.seq",
            (scope_id, item_id, end, start),
        ):
            raw = self._decode(codec_id, dict_id, raw_len, data, piece_hash, cache)
            out += raw[max(start - offset, 0) : end - offset]
        if len(out) != end - start:
            raise MemoryCorruption(f"{scope} {name!r} is missing pieces in bytes {start} to {end}")
        return bytes(out)

    def list_items(self, scope: str) -> list[ItemInfo]:
        """The latest version of every item in ``scope``, by name. An unknown scope is simply empty."""
        scope_id = self._scope_id(check_scope(scope))
        if scope_id is None:
            return []
        result = []
        for name, versions in self._conn.execute(
            "SELECT name, COUNT(*) FROM items WHERE scope_id = ? GROUP BY name ORDER BY name", (scope_id,)
        ).fetchall():
            result.append(self._info(scope, name, self._item_row(scope, name, None), int(versions)))
        return result

    def scopes(self) -> list[str]:
        """Every scope that holds something. For the owner; agents never see this list."""
        return [r[0] for r in self._conn.execute("SELECT name FROM scopes ORDER BY name")]

    # ------------------------------------------------------------------------------------ checking

    def _recount(self, scope_id: int) -> tuple[int, int]:
        """The counted bytes and versions of a scope, worked out again from its rows (for verify)."""
        pieces, stored = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM chunks WHERE scope_id = ?", (scope_id,)
        ).fetchone()
        items = self._conn.execute(
            "SELECT name, source, chunker, (SELECT COUNT(*) FROM item_chunks WHERE item_id = items.id) "
            "FROM items WHERE scope_id = ?",
            (scope_id,),
        ).fetchall()
        dictionaries = self._conn.execute(
            "SELECT COALESCE(SUM(LENGTH(data)), 0) FROM dictionaries WHERE scope_id = ?", (scope_id,)
        ).fetchone()[0]
        used = stored + PIECE_ROW_BYTES * pieces + sum(_item_cost(*row) for row in items) + dictionaries
        return used, len(items)

    def stats(self) -> StoreStats:
        scopes = []
        for scope_id, scope, counted in self._conn.execute(
            "SELECT id, name, used_bytes FROM scopes ORDER BY name"
        ).fetchall():
            names, versions, logical = self._conn.execute(
                "SELECT COUNT(DISTINCT name), COUNT(*), COALESCE(SUM(size), 0) FROM items WHERE scope_id = ?",
                (scope_id,),
            ).fetchone()
            pieces, unique, stored = self._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(raw_len), 0), COALESCE(SUM(LENGTH(data)), 0) FROM chunks "
                "WHERE scope_id = ?",
                (scope_id,),
            ).fetchone()
            dictionaries = self._conn.execute(
                "SELECT COALESCE(SUM(LENGTH(data)), 0) FROM dictionaries WHERE scope_id = ?", (scope_id,)
            ).fetchone()[0]
            scopes.append(
                ScopeStats(scope, names, versions, logical, pieces, unique, stored, counted, dictionaries)
            )
        return StoreStats(scopes, self.path.stat().st_size)

    def verify(self) -> VerifyReport:
        """Check every piece, every reference count and every item. Reports problems; changes nothing."""
        report = VerifyReport()
        integrity = self._conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            report.problems.append(f"SQLite integrity check: {integrity}")
        cache: dict[int, bytes] = {}
        for (
            chunk_id,
            scope,
            codec_id,
            dict_id,
            raw_len,
            data,
            piece_hash,
            refcount,
            used,
        ) in self._conn.execute(
            "SELECT c.id, s.name, c.codec, c.dict_id, c.raw_len, c.data, c.hash, c.refcount, "
            "(SELECT COUNT(*) FROM item_chunks ic WHERE ic.chunk_id = c.id) "
            "FROM chunks c JOIN scopes s ON s.id = c.scope_id ORDER BY c.id"
        ).fetchall():
            report.pieces_checked += 1
            try:
                self._decode(codec_id, dict_id, raw_len, data, piece_hash, cache)
            except MemoryCorruption as exc:
                report.problems.append(f"{scope} piece {chunk_id}: {exc}")
            if refcount != used:
                report.problems.append(
                    f"{scope} piece {chunk_id}: reference count {refcount}, but used {used} times"
                )
        for scope_id, scope, used, versions in self._conn.execute(
            "SELECT id, name, used_bytes, versions FROM scopes ORDER BY name"
        ).fetchall():
            real_used, real_versions = self._recount(scope_id)
            if (used, versions) != (real_used, real_versions):
                report.problems.append(
                    f"{scope}: {used:,} counted bytes and {versions} versions recorded, but its rows add up "
                    f"to {real_used:,} and {real_versions}"
                )
        for scope, name, version in self._conn.execute(
            "SELECT s.name, i.name, i.version FROM items i JOIN scopes s ON s.id = i.scope_id ORDER BY i.id"
        ).fetchall():
            report.items_checked += 1
            try:
                self.read(scope, name, version)
            except MemoryCorruption as exc:
                report.problems.append(f"{scope} {name!r} version {version}: {exc}")
        return report
