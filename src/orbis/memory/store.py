"""The lossless memory store (M3, docs/memory-store.md §3 to §6, docs/milestone-3.md).

Every item is cut into pieces by the content-defined chunker, each piece is identified by its SHA-256 and
kept once per scope, compressed with zstd when that makes it smaller, and the item is recorded as a
"manifest": the ordered list of its pieces, its length, its whole SHA-256, and where it came from.

File format 2 (the store shrink after the first benchmark):

- **Small items are kept inside their own record.** An item that is a single piece of at most
  ``INLINE_MAX`` bytes keeps its (compressed) bytes in its item row: no separate piece row, piece index
  entry or link row. Its SHA-256 is still checked on every read. Two identical small items under different
  names are stored twice; the benchmark showed that almost never happens for notes.
- **Each save's new pieces are packed into one blob** (a *pack*), so a large item wastes at most one
  partly filled page per save instead of one per piece. A read fetches only the bytes of the pieces it
  needs. When forgetting leaves a pack with some live pieces, the pack is rewritten without the dead ones,
  in the same transaction, so deleted bytes don't stay behind inside it.
- **Settings are stored once** (the ``settings`` table) and times are whole seconds.
- **The piece index holds the first 8 bytes of the SHA-256**, not all 32; the full hash is in the row and is
  compared on every lookup, so two pieces whose hashes share those 8 bytes are still kept apart.
- **Dictionaries record what they were trained from** (``dictionary_sources``). Forgetting content a
  dictionary was trained from retires that dictionary: every piece using it is recompressed without it and
  the dictionary is deleted, because a dictionary holds fragments of its training text.
- **Keyword search (M3 step 4).** The latest version of each text item is split into units
  (``orbis.memory.units``) and indexed: ``terms`` (each word once per scope, with the number of units that
  hold it), ``units`` (byte ranges of an item), ``postings`` (one row per word and item, listing the units
  that hold the word and how often, packed as small numbers) and ``item_terms`` (the words of each item, so
  forgetting it finds its rows without a second index). Search ranks units with BM25. The index belongs
  to one scope like everything else, counts against the scope limit, and loses a forgotten item's words:
  a word no other unit uses is deleted from the file.

The promises, each checked by tests:

- **Exact:** reading an item re-hashes every piece and the whole item; any mismatch raises
  ``MemoryCorruption``. Wrong data is never returned (T42). Decompression is capped (T43).
- **Scopes are separate:** pieces, packs and dictionaries belong to one scope, and a missing item gets the
  same answer whether or not its scope exists (T41).
- **Limits:** a cap per item and per scope, checked inside the transaction, so a refused store leaves
  nothing behind. The scope limit counts everything a caller can make grow: pieces, packs, names,
  provenance, manifests, items kept inside their record, dictionaries and their source lists.
- **No secrets:** content, names or provenance holding a named secret or an API-key shape are refused
  before anything is written (T44).
- **Forget means gone from this file:** forgetting deletes the manifest, every piece no other item uses,
  and their bytes inside packs, with SQLite's ``secure_delete`` on, then ``VACUUM`` rewrites the file.
  Copies elsewhere (backups, snapshots, SSD blocks) are out of reach.

The store is its own SQLite file (``.orbis/memory.db``), separate from the run history. It uses SQLite's
rollback journal rather than WAL, so deleted data doesn't linger in a write-ahead log after a forget.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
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
from .units import split_units, terms

FORMAT_VERSION = "2"

# The store's defaults, chosen by the benchmark's fixed rule (docs/milestone-3.md): the setting with the
# smallest total stored size across the text corpora, unless more than 2x slower to ingest than the
# runner-up. Result: evaluations/memory/results/2026-12-22-win11-laptop.json, `cdc-2k-z19-dict`. The
# dictionary part is not on by default yet: the store doesn't train dictionaries by itself (only
# ``train_dictionary``), so that waits for automatic training. A test keeps these equal to the results file.
STORE_CHUNKER = ChunkerParams(min_size=512, avg_size=2 * 1024, max_size=16 * 1024)
STORE_LEVEL = 19
CODEC_RAW = 0
CODEC_ZSTD = 1
INLINE_MAX = 4096  # a single-piece item up to this size is kept inside its item row

# What each row costs against max_scope_bytes, besides the variable-length data in it. Generous estimates
# of SQLite's row and index sizes, so the counted bytes grow with everything a caller can add.
PIECE_ROW_BYTES = 64  # 32-byte hash, 8-byte prefix and small numbers, plus the prefix index entry
PACK_ROW_BYTES = 32
ITEM_ROW_BYTES = 96  # small numbers, 32-byte hash, time, and the (scope, name, version) index entry
PIECE_REF_BYTES = 16  # one row of an item's piece list
SOURCE_ROW_BYTES = 16  # one row of a dictionary's source list

TERM_ROW_BYTES = 24  # a search word's row; its text counts twice (also in the unique index)
UNIT_ROW_BYTES = 16  # a text unit's row
POSTING_ROW_BYTES = 16  # one (word, item) row, plus the length of its packed list of units
ITEM_TERMS_ROW_BYTES = 16  # an item's word list row, plus the length of the packed list
BM25_K1 = 1.2
BM25_B = 0.75
RANKINGS = ("bm25", "count")  # "count": the naive baseline the search benchmark compares against

SOURCE_PIECE = 0  # dictionary_sources.kind: a row of ``chunks``
SOURCE_ITEM = 1  # dictionary_sources.kind: an item kept inside its record


def _item_cost(name: str, source_json: str, refs: int, inline_bytes: int) -> int:
    """Counted bytes for one stored version, apart from its new pieces. The name is counted twice: it is
    also in the (scope, name, version) index."""
    text = 2 * len(name.encode("utf-8")) + len(source_json.encode("utf-8"))
    return ITEM_ROW_BYTES + text + PIECE_REF_BYTES * refs + inline_bytes


def _term_cost(term: str) -> int:
    return TERM_ROW_BYTES + 2 * len(term.encode("utf-8"))


def _pack_numbers(numbers: Iterator[int] | list[int]) -> bytes:
    """Non-negative numbers as LEB128 varints (7 bits a byte)."""
    out = bytearray()
    for n in numbers:
        while n >= 0x80:
            out.append((n & 0x7F) | 0x80)
            n >>= 7
        out.append(n)
    return bytes(out)


def _unpack_numbers(data: bytes) -> list[int]:
    out, n, shift = [], 0, 0
    for byte in data:
        n |= (byte & 0x7F) << shift
        if byte & 0x80:
            shift += 7
        else:
            out.append(n)
            n, shift = 0, 0
    if shift:
        raise MemoryCorruption("a packed list in the search index is cut short")
    return out


def _pack_gaps(sorted_numbers: list[int]) -> bytes:
    return _pack_numbers([n - p for p, n in zip([0, *sorted_numbers], sorted_numbers, strict=False)])


def _unpack_gaps(data: bytes) -> list[int]:
    out, total = [], 0
    for gap in _unpack_numbers(data):
        total += gap
        out.append(total)
    return out


def _pack_postings(pairs: list[tuple[int, int]]) -> bytes:
    """(unit seq, count) pairs, seqs ascending, as (seq gap, count) varints."""
    flat, last = [], 0
    for seq, tf in pairs:
        flat += [seq - last, tf]
        last = seq
    return _pack_numbers(flat)


def _unpack_postings(data: bytes) -> list[tuple[int, int]]:
    flat = _unpack_numbers(data)
    if len(flat) % 2:
        raise MemoryCorruption("a packed list in the search index has an odd length")
    out, seq = [], 0
    for i in range(0, len(flat), 2):
        seq += flat[i]
        out.append((seq, flat[i + 1]))
    return out


def _prefix(digest: bytes) -> int:
    """The first 8 bytes of a SHA-256 as a signed 64-bit number: what the piece index holds."""
    return int.from_bytes(digest[:8], "big", signed=True)


SCOPE_RE = re.compile(r"^(?:private|project):[a-z0-9][a-z0-9-]{0,63}$")
# Item names: letters, digits and . _ - / (so "notes/2026/plan.md" works), starting with a letter or digit.
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS scopes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    used_bytes INTEGER NOT NULL DEFAULT 0,  -- counted bytes (see _item_cost and the *_BYTES constants)
    versions INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS dictionaries (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    sha256 BLOB NOT NULL,
    data BLOB NOT NULL,
    created_at INTEGER NOT NULL,
    origin TEXT NOT NULL  -- how it was made: "manual" now; automatic training can add its own value
);
CREATE TABLE IF NOT EXISTS dictionary_sources (
    dict_id INTEGER NOT NULL REFERENCES dictionaries(id),
    kind INTEGER NOT NULL,  -- 0: a piece (chunks.id); 1: an item kept inside its record (items.id)
    ref_id INTEGER NOT NULL,
    PRIMARY KEY (dict_id, kind, ref_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS dictionary_sources_by_ref ON dictionary_sources (kind, ref_id);
CREATE TABLE IF NOT EXISTS packs (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    data BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    prefix INTEGER NOT NULL,
    hash BLOB NOT NULL,
    codec INTEGER NOT NULL,
    dict_id INTEGER REFERENCES dictionaries(id),
    raw_len INTEGER NOT NULL,
    refcount INTEGER NOT NULL,
    pack_id INTEGER NOT NULL REFERENCES packs(id),
    pack_offset INTEGER NOT NULL,
    stored_len INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_by_prefix ON chunks (scope_id, prefix);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    size INTEGER NOT NULL,
    sha256 BLOB NOT NULL,
    settings_id INTEGER NOT NULL REFERENCES settings(id),
    created_at INTEGER NOT NULL,
    source TEXT NOT NULL,
    inline_codec INTEGER,  -- set only for an item kept inside its record
    inline_dict INTEGER REFERENCES dictionaries(id),
    inline_data BLOB,
    UNIQUE (scope_id, name, version)
);
CREATE TABLE IF NOT EXISTS item_chunks (
    item_id INTEGER NOT NULL REFERENCES items(id),
    seq INTEGER NOT NULL,
    chunk_id INTEGER NOT NULL REFERENCES chunks(id),
    offset INTEGER NOT NULL,
    PRIMARY KEY (item_id, seq)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS terms (
    id INTEGER PRIMARY KEY,
    scope_id INTEGER NOT NULL REFERENCES scopes(id),
    term TEXT NOT NULL,
    df INTEGER NOT NULL,  -- how many units hold the word
    UNIQUE (scope_id, term)
);
CREATE TABLE IF NOT EXISTS units (
    item_id INTEGER NOT NULL REFERENCES items(id),
    seq INTEGER NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    length INTEGER NOT NULL,  -- words indexed for the unit (with its headings)
    PRIMARY KEY (item_id, seq)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS postings (
    term_id INTEGER NOT NULL REFERENCES terms(id),
    item_id INTEGER NOT NULL REFERENCES items(id),
    data BLOB NOT NULL,  -- (unit seq gap, count) pairs as varints
    PRIMARY KEY (term_id, item_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS item_terms (
    item_id INTEGER PRIMARY KEY REFERENCES items(id),
    data BLOB NOT NULL  -- the item's term ids, ascending, as varint gaps
);
"""

_ITEM_COLUMNS = "id, version, size, sha256, created_at, source, inline_codec, inline_dict, inline_data"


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
    dictionaries_retired: int = 0


@dataclass(frozen=True)
class ScopeStats:
    scope: str
    names: int
    versions: int
    logical_bytes: int  # the size of every stored version, added up
    pieces: int  # piece rows plus items kept inside their record
    unique_bytes: int  # the pieces' size before compression
    stored_bytes: int  # the pieces' size as stored (compressed or raw); excludes index and file overhead
    counted_bytes: int  # what counts against max_scope_bytes
    dictionary_bytes: int = 0  # trained compression dictionaries
    units: int = 0  # text units in the search index
    index_bytes: int = 0  # the search index's share of counted_bytes


@dataclass(frozen=True)
class SearchHit:
    scope: str
    name: str
    version: int
    start: int  # the unit's byte range in that version
    end: int
    score: float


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


def _iso(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds")


def _not_found(scope: str, name: str, version: int | None) -> MemoryNotFound:
    which = f"{name!r} version {version}" if version is not None else repr(name)
    return MemoryNotFound(f"no item {which} in {scope}")


def _placeholders(values: Any) -> str:
    return ",".join("?" * len(values))


class MemoryStore:
    """One memory database file. Not safe to share between threads; open one per thread or process.

    ``chunker`` and ``level`` apply to what this connection stores (each manifest records them, so items
    stored with other settings still read). ``level=None`` stores pieces uncompressed (deduplication only,
    a benchmark variant). With ``use_dictionary``, new pieces are compressed with the scope's newest
    trained dictionary, if it has one (see ``train_dictionary``). ``index_text=False`` leaves new items out
    of the search index (only for measuring the index's cost; such items can't be found by ``search``).
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        settings: MemorySettings | None = None,
        *,
        chunker: Chunking = STORE_CHUNKER,
        level: int | None = STORE_LEVEL,
        use_dictionary: bool = False,
        index_text: bool = True,
    ) -> None:
        if level is not None and (type(level) is not int or not 1 <= level <= codec.MAX_LEVEL):
            raise MemoryStoreError(f"zstd level must be 1 to {codec.MAX_LEVEL} (or None), got {level!r}")
        self.path = Path(path)
        self.settings = settings or MemorySettings()
        self.chunker = chunker
        self.level = level
        self.use_dictionary = use_dictionary
        self.index_text = index_text  # False only to measure what the search index costs
        self._settings_ids: dict[str, int] = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=DELETE")  # no write-ahead log keeping deleted data
        self._conn.execute("PRAGMA secure_delete=ON")  # deleted content is overwritten with zeros
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=10000")
        # Check the format before creating anything, so a file of another format is left untouched.
        has_meta = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        if has_meta:
            row = self._conn.execute("SELECT value FROM meta WHERE key = 'format'").fetchone()
            if row is not None and row[0] != FORMAT_VERSION:
                self._conn.close()
                raise MemoryStoreError(
                    f"{self.path} uses memory store format {row[0]}; this ORBIS reads format "
                    f"{FORMAT_VERSION}. The memory store is unreleased, so older files are not converted"
                )
        # One transaction for the whole schema, so a new file costs one wait for the disk, not one per table.
        self._conn.executescript(
            f"BEGIN IMMEDIATE;\n{SCHEMA}\nINSERT OR IGNORE INTO meta (key, value) "
            f"VALUES ('format', '{FORMAT_VERSION}');\nCOMMIT;"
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

    def _settings_id(self, text: str) -> int:
        if text not in self._settings_ids:
            self._conn.execute("INSERT OR IGNORE INTO settings (text) VALUES (?)", (text,))
            row = self._conn.execute("SELECT id FROM settings WHERE text = ?", (text,)).fetchone()
            self._settings_ids[text] = int(row[0])
        return self._settings_ids[text]

    def _item_row(self, scope: str, name: str, version: int | None) -> tuple[Any, ...]:
        scope_id = self._scope_id(check_scope(scope))
        check_name(name)
        row = None
        if scope_id is not None:
            sql = f"SELECT {_ITEM_COLUMNS} FROM items WHERE scope_id = ? AND name = ? "
            if version is None:
                row = self._conn.execute(sql + "ORDER BY version DESC LIMIT 1", (scope_id, name)).fetchone()
            else:
                row = self._conn.execute(sql + "AND version = ?", (scope_id, name, version)).fetchone()
        if row is None:
            raise _not_found(scope, name, version)
        return (scope_id, *row)

    def _info(self, scope: str, name: str, row: tuple[Any, ...], versions: int = 1) -> ItemInfo:
        _scope_id, item_id, version, size, sha, created_at, source, inline_codec = row[:8]
        if inline_codec is not None:
            pieces = 1 if size else 0
        else:
            pieces = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM item_chunks WHERE item_id = ?", (item_id,)
                ).fetchone()[0]
            )
        return ItemInfo(
            scope=scope,
            name=name,
            version=int(version),
            size=int(size),
            sha256=bytes(sha).hex(),
            created_at=_iso(int(created_at)),
            source=json.loads(source),
            pieces=pieces,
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

    def _unpack(
        self, codec_id: int, dict_id: int | None, raw_len: int, data: bytes, cache: dict[int, bytes]
    ) -> bytes:
        """Stored bytes back to the original, checked against the recorded size (not yet the hash)."""
        if codec_id == CODEC_RAW:
            raw = bytes(data)
            if len(raw) != raw_len:
                raise MemoryCorruption(f"a stored piece is {len(raw)} bytes, not its recorded {raw_len}")
            return raw
        if codec_id == CODEC_ZSTD:
            return codec.decompress(bytes(data), raw_len, self._dictionary(dict_id, cache))
        raise MemoryCorruption(f"a stored piece has an unknown codec ({codec_id})")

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
        raw = self._unpack(codec_id, dict_id, raw_len, data, cache)
        if hashlib.sha256(raw).digest() != bytes(expected):
            raise MemoryCorruption(
                "a stored piece does not match its SHA-256 (the data was changed or damaged)"
            )
        return raw

    def _encode(
        self, raw: bytes, dictionary: bytes | None, dict_id: int | None, level: int | None
    ) -> tuple[int, bytes, int | None]:
        """(codec, stored bytes, dictionary used): zstd only if it makes the bytes smaller."""
        if level is not None:
            packed = codec.compress(raw, level, dictionary)
            if len(packed) < len(raw):
                return CODEC_ZSTD, packed, dict_id
        return CODEC_RAW, raw, None

    def _payload(self, pack_id: int, offset: int, length: int) -> bytes:
        """``length`` stored bytes from ``offset`` in a pack, reading only those bytes."""
        try:
            with self._conn.blobopen("packs", "data", pack_id, readonly=True) as blob:
                if offset < 0 or length < 0 or offset + length > len(blob):
                    raise MemoryCorruption(f"a piece points outside its pack ({pack_id})")
                blob.seek(offset)
                data = blob.read(length)
        except sqlite3.Error:
            raise MemoryCorruption(f"pack {pack_id} is missing") from None
        if len(data) != length:
            raise MemoryCorruption(f"pack {pack_id} is shorter than its pieces say")
        return data

    def _find_chunk(self, scope_id: int, digest: bytes) -> int | None:
        for chunk_id, stored_hash in self._conn.execute(
            "SELECT id, hash FROM chunks WHERE scope_id = ? AND prefix = ?", (scope_id, _prefix(digest))
        ):
            if bytes(stored_hash) == digest:  # the prefix narrows the search; the full hash decides
                return int(chunk_id)
        return None

    def _newest_dictionary(self, scope_id: int) -> tuple[int | None, bytes | None]:
        if not self.use_dictionary or self.level is None:
            return None, None
        row = self._conn.execute(
            "SELECT id FROM dictionaries WHERE scope_id = ? ORDER BY id DESC LIMIT 1", (scope_id,)
        ).fetchone()
        if row is None:
            return None, None
        return int(row[0]), self._dictionary(int(row[0]), {})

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
        source_json = json.dumps(dict(source), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        check_no_secrets(name.encode("utf-8"), named_secrets, "the item name")
        check_no_secrets(source_json.encode("utf-8"), named_secrets, "the source information")
        check_no_secrets(data, named_secrets)
        digest = hashlib.sha256(data).digest()
        settings_text = json.dumps(
            {**self.chunker.describe(), "zstd_level": self.level}, sort_keys=True, separators=(",", ":")
        )
        pieces = list(iter_pieces(data, self.chunker))
        inline = len(pieces) <= 1 and len(data) <= INLINE_MAX
        hashes = [] if inline else [hashlib.sha256(p).digest() for p in pieces]
        with self._transaction() as conn:
            scope_id = self._scope_id(scope, create=True)
            assert scope_id is not None
            latest = conn.execute(
                f"SELECT {_ITEM_COLUMNS} FROM items WHERE scope_id = ? AND name = ? "
                "ORDER BY version DESC LIMIT 1",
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
            dict_id, dictionary = self._newest_dictionary(scope_id)
            settings_id = self._settings_id(settings_text)
            created_at = int(time.time())
            if inline:
                codec_id, payload, used_dict = self._encode(data, dictionary, dict_id, self.level)
                conn.execute(
                    "INSERT INTO items (scope_id, name, version, size, sha256, settings_id, created_at, "
                    "source, inline_codec, inline_dict, inline_data) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        scope_id,
                        name,
                        version,
                        len(data),
                        digest,
                        settings_id,
                        created_at,
                        source_json,
                        codec_id,
                        used_dict,
                        payload,
                    ),
                )
                new_pieces, new_bytes = (1 if data else 0), len(payload)
                cost = _item_cost(name, source_json, 0, len(payload))
            else:
                new_pieces, new_bytes, cost = self._store_pieces(
                    conn,
                    scope_id,
                    name,
                    version,
                    data,
                    digest,
                    settings_id,
                    created_at,
                    source_json,
                    pieces,
                    hashes,
                    dict_id,
                    dictionary,
                )
            if self.index_text:
                item_id = conn.execute(
                    "SELECT id FROM items WHERE scope_id = ? AND name = ? AND version = ?",
                    (scope_id, name, version),
                ).fetchone()[0]
                if latest is not None:  # only the latest version of a name is searchable
                    cost -= self._unindex(conn, scope_id, int(latest[0]))
                cost += self._index(conn, scope_id, int(item_id), name, data)
            if used + cost > self.settings.max_scope_bytes:
                raise MemoryQuotaExceeded(
                    f"storing this would put {scope} at {used + cost:,} counted bytes (pieces, names, "
                    "provenance, manifests and the search index); the limit per scope is "
                    f"{self.settings.max_scope_bytes:,}"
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
                created_at=_iso(created_at),
                source=json.loads(source_json),
                pieces=1 if inline and data else len(pieces),
            )
        return AddResult(info, False, new_pieces, new_bytes)

    def _store_pieces(
        self,
        conn: sqlite3.Connection,
        scope_id: int,
        name: str,
        version: int,
        data: bytes,
        digest: bytes,
        settings_id: int,
        created_at: int,
        source_json: str,
        pieces: list[bytes],
        hashes: list[bytes],
        dict_id: int | None,
        dictionary: bytes | None,
    ) -> tuple[int, int, int]:
        """Store a chunked item; its new pieces go into one pack.

        Returns (new pieces, new bytes, counted cost).
        """
        item_id = conn.execute(
            "INSERT INTO items (scope_id, name, version, size, sha256, settings_id, created_at, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (scope_id, name, version, len(data), digest, settings_id, created_at, source_json),
        ).lastrowid
        refs: list[tuple[bool, int]] = []  # (is new, chunk id or index into ``new``)
        existing_uses: dict[int, int] = {}
        pending: dict[bytes, int] = {}
        new: list[tuple[bytes, int, int | None, int, bytes]] = []  # hash, codec, dict, raw_len, payload
        new_uses: list[int] = []
        for piece, piece_hash in zip(pieces, hashes, strict=True):
            chunk_id = self._find_chunk(scope_id, piece_hash)
            if chunk_id is not None:
                refs.append((False, chunk_id))
                existing_uses[chunk_id] = existing_uses.get(chunk_id, 0) + 1
            elif piece_hash in pending:
                refs.append((True, pending[piece_hash]))
                new_uses[pending[piece_hash]] += 1
            else:
                codec_id, payload, used_dict = self._encode(piece, dictionary, dict_id, self.level)
                pending[piece_hash] = len(new)
                refs.append((True, len(new)))
                new.append((piece_hash, codec_id, used_dict, len(piece), payload))
                new_uses.append(1)
        new_ids: list[int] = []
        if new:
            pack_id = conn.execute(
                "INSERT INTO packs (scope_id, data) VALUES (?, ?)", (scope_id, b"".join(n[4] for n in new))
            ).lastrowid
            offset = 0
            for (piece_hash, codec_id, used_dict, raw_len, payload), uses in zip(new, new_uses, strict=True):
                new_ids.append(
                    int(
                        conn.execute(
                            "INSERT INTO chunks (scope_id, prefix, hash, codec, dict_id, raw_len, refcount, "
                            "pack_id, pack_offset, stored_len) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                scope_id,
                                _prefix(piece_hash),
                                piece_hash,
                                codec_id,
                                used_dict,
                                raw_len,
                                uses,
                                pack_id,
                                offset,
                                len(payload),
                            ),
                        ).lastrowid
                        or 0
                    )
                )
                offset += len(payload)
        for chunk_id, uses in existing_uses.items():
            conn.execute("UPDATE chunks SET refcount = refcount + ? WHERE id = ?", (uses, chunk_id))
        offset = 0
        for seq, ((is_new, ref), piece) in enumerate(zip(refs, pieces, strict=True)):
            conn.execute(
                "INSERT INTO item_chunks (item_id, seq, chunk_id, offset) VALUES (?, ?, ?, ?)",
                (item_id, seq, new_ids[ref] if is_new else ref, offset),
            )
            offset += len(piece)
        new_bytes = sum(len(n[4]) for n in new)
        cost = (
            new_bytes
            + PIECE_ROW_BYTES * len(new)
            + (PACK_ROW_BYTES if new else 0)
            + _item_cost(name, source_json, len(pieces), 0)
        )
        return len(new), new_bytes, cost

    def forget(self, scope: str, name: str, version: int | None = None) -> ForgetResult:
        """Delete one version (or every version) of an item, then compact the file. Owner-only.

        Pieces no other item uses are deleted, and packs that still hold live pieces are rewritten without
        the dead ones. A dictionary trained from any forgotten content is retired (the pieces using it are
        recompressed without it), because a dictionary holds fragments of its training text."""
        self._item_row(scope, name, version)  # raises if there is nothing to forget
        scope_id = self._scope_id(scope)
        assert scope_id is not None
        with self._transaction() as conn:
            sql = "SELECT id, version FROM items WHERE scope_id = ? AND name = ?"
            params: tuple[Any, ...] = (scope_id, name)
            if version is not None:
                sql += " AND version = ?"
                params += (version,)
            rows = conn.execute(sql, params).fetchall()
            item_ids = {int(r[0]) for r in rows}
            for item_id in item_ids:
                conn.execute(
                    "UPDATE chunks SET refcount = refcount - "
                    "(SELECT COUNT(*) FROM item_chunks WHERE item_id = ? AND chunk_id = chunks.id) "
                    "WHERE id IN (SELECT chunk_id FROM item_chunks WHERE item_id = ?)",
                    (item_id, item_id),
                )
            dead = conn.execute(
                "SELECT id, pack_id, stored_len FROM chunks WHERE scope_id = ? AND refcount <= 0", (scope_id,)
            ).fetchall()
            dead_ids = {int(r[0]) for r in dead}
            retired = {
                int(dict_id)
                for dict_id, kind, ref_id in conn.execute(
                    "SELECT s.dict_id, s.kind, s.ref_id FROM dictionary_sources s "
                    "JOIN dictionaries d ON d.id = s.dict_id WHERE d.scope_id = ?",
                    (scope_id,),
                )
                if (kind == SOURCE_PIECE and ref_id in dead_ids)
                or (kind == SOURCE_ITEM and ref_id in item_ids)
            }
            # Recompress, without the retired dictionaries, everything that stays and uses one of them.
            cache: dict[int, bytes] = {}
            replacements: dict[int, tuple[int, int | None, bytes]] = {}
            affected_packs = {int(r[1]) for r in dead}
            if retired:
                for chunk_id, codec_id, dict_id, raw_len, pack_id, offset, length, piece_hash in conn.execute(
                    "SELECT id, codec, dict_id, raw_len, pack_id, pack_offset, stored_len, hash FROM chunks "
                    f"WHERE scope_id = ? AND refcount > 0 AND dict_id IN ({_placeholders(retired)})",
                    (scope_id, *retired),
                ).fetchall():
                    raw = self._decode(
                        codec_id, dict_id, raw_len, self._payload(pack_id, offset, length), piece_hash, cache
                    )
                    new_codec, payload, _ = self._encode(raw, None, None, self.level or codec.DEFAULT_LEVEL)
                    replacements[int(chunk_id)] = (new_codec, None, payload)
                    affected_packs.add(int(pack_id))
                for item_id, size, sha, codec_id, dict_id, data in conn.execute(
                    "SELECT id, size, sha256, inline_codec, inline_dict, inline_data FROM items "
                    f"WHERE scope_id = ? AND inline_dict IN ({_placeholders(retired)})",
                    (scope_id, *retired),
                ).fetchall():
                    if item_id in item_ids:
                        continue
                    raw = self._unpack(codec_id, dict_id, size, data, cache)
                    if hashlib.sha256(raw).digest() != bytes(sha):
                        raise MemoryCorruption("an item kept inside its record does not match its SHA-256")
                    new_codec, payload, _ = self._encode(raw, None, None, self.level or codec.DEFAULT_LEVEL)
                    conn.execute(
                        "UPDATE items SET inline_codec = ?, inline_dict = NULL, inline_data = ? WHERE id = ?",
                        (new_codec, payload, item_id),
                    )
            for item_id in item_ids:
                self._unindex(conn, scope_id, item_id)
                conn.execute("DELETE FROM item_chunks WHERE item_id = ?", (item_id,))
                conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            conn.execute("DELETE FROM chunks WHERE scope_id = ? AND refcount <= 0", (scope_id,))
            for pack_id in sorted(affected_packs):
                self._rewrite_pack(pack_id, replacements)
            if retired:
                marks = _placeholders(retired)
                conn.execute(f"DELETE FROM dictionary_sources WHERE dict_id IN ({marks})", tuple(retired))
                conn.execute(f"DELETE FROM dictionaries WHERE id IN ({marks})", tuple(retired))
            newest = conn.execute(
                "SELECT id, version FROM items WHERE scope_id = ? AND name = ? ORDER BY version DESC LIMIT 1",
                (scope_id, name),
            ).fetchone()
            if self.index_text and newest is not None:
                has_units = conn.execute(
                    "SELECT 1 FROM item_terms WHERE item_id = ?", (newest[0],)
                ).fetchone()
                if not has_units:  # an older version is now the latest: make it searchable
                    self._index(conn, scope_id, int(newest[0]), name, self.read(scope, name, int(newest[1])))
            left = conn.execute("SELECT COUNT(*) FROM items WHERE scope_id = ?", (scope_id,)).fetchone()[0]
            if not left:
                conn.execute("DELETE FROM terms WHERE scope_id = ?", (scope_id,))
                conn.execute(
                    "DELETE FROM dictionary_sources WHERE dict_id IN "
                    "(SELECT id FROM dictionaries WHERE scope_id = ?)",
                    (scope_id,),
                )
                conn.execute("DELETE FROM dictionaries WHERE scope_id = ?", (scope_id,))
                conn.execute("DELETE FROM chunks WHERE scope_id = ?", (scope_id,))
                conn.execute("DELETE FROM packs WHERE scope_id = ?", (scope_id,))
                conn.execute("DELETE FROM scopes WHERE id = ?", (scope_id,))
            else:
                used, versions = self._recount(scope_id)
                conn.execute(
                    "UPDATE scopes SET used_bytes = ?, versions = ? WHERE id = ?", (used, versions, scope_id)
                )
        self._conn.execute("VACUUM")
        return ForgetResult(
            scope,
            name,
            sorted(int(r[1]) for r in rows),
            len(dead),
            sum(int(r[2]) for r in dead),
            len(retired),
        )

    # ------------------------------------------------------------------------------- search index

    def _index(self, conn: sqlite3.Connection, scope_id: int, item_id: int, name: str, data: bytes) -> int:
        """Index an item's text units. Returns the counted bytes added."""
        units: list[tuple[int, int, int, int, int]] = []
        per_term: dict[str, list[tuple[int, int]]] = {}
        for unit in split_units(name, data):
            counts = Counter(terms(unit.index_text()))
            if not counts:
                continue
            seq = len(units)
            units.append((item_id, seq, unit.start, unit.end, sum(counts.values())))
            for term, tf in counts.items():
                per_term.setdefault(term, []).append((seq, tf))
        if not units:
            return 0
        conn.executemany(
            "INSERT INTO units (item_id, seq, start_offset, end_offset, length) VALUES (?, ?, ?, ?, ?)", units
        )
        cost = UNIT_ROW_BYTES * len(units)
        term_ids: list[int] = []
        postings = []
        for term, pairs in per_term.items():
            row = conn.execute(
                "SELECT id FROM terms WHERE scope_id = ? AND term = ?", (scope_id, term)
            ).fetchone()
            if row is None:
                cursor = conn.execute(
                    "INSERT INTO terms (scope_id, term, df) VALUES (?, ?, ?)", (scope_id, term, len(pairs))
                )
                assert cursor.lastrowid is not None
                term_id = int(cursor.lastrowid)
                cost += _term_cost(term)
            else:
                term_id = int(row[0])
                conn.execute("UPDATE terms SET df = df + ? WHERE id = ?", (len(pairs), term_id))
            blob = _pack_postings(pairs)
            postings.append((term_id, item_id, blob))
            term_ids.append(term_id)
            cost += POSTING_ROW_BYTES + len(blob)
        conn.executemany("INSERT INTO postings (term_id, item_id, data) VALUES (?, ?, ?)", postings)
        words = _pack_gaps(sorted(term_ids))
        conn.execute("INSERT INTO item_terms (item_id, data) VALUES (?, ?)", (item_id, words))
        return cost + ITEM_TERMS_ROW_BYTES + len(words)

    def _unindex(self, conn: sqlite3.Connection, scope_id: int, item_id: int) -> int:
        """Remove an item's units from the index, and every word no other unit holds. Returns the counted
        bytes removed."""
        row = conn.execute("SELECT data FROM item_terms WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            return 0
        term_ids = _unpack_gaps(bytes(row[0]))
        cost = ITEM_TERMS_ROW_BYTES + len(row[0])
        for start in range(0, len(term_ids), 500):
            batch = term_ids[start : start + 500]
            for term_id, blob in conn.execute(
                "SELECT term_id, data FROM postings "
                f"WHERE item_id = ? AND term_id IN ({_placeholders(batch)})",
                (item_id, *batch),
            ).fetchall():
                conn.execute(
                    "UPDATE terms SET df = df - ? WHERE id = ?", (len(_unpack_postings(bytes(blob))), term_id)
                )
                cost += POSTING_ROW_BYTES + len(blob)
            conn.executemany(
                "DELETE FROM postings WHERE term_id = ? AND item_id = ?", [(t, item_id) for t in batch]
            )
            for (term,) in conn.execute(
                f"SELECT term FROM terms WHERE df <= 0 AND id IN ({_placeholders(batch)})", tuple(batch)
            ).fetchall():
                cost += _term_cost(str(term))
            conn.execute(f"DELETE FROM terms WHERE df <= 0 AND id IN ({_placeholders(batch)})", tuple(batch))
        units = conn.execute("SELECT COUNT(*) FROM units WHERE item_id = ?", (item_id,)).fetchone()[0]
        conn.execute("DELETE FROM units WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM item_terms WHERE item_id = ?", (item_id,))
        return int(cost + UNIT_ROW_BYTES * units)

    def search(
        self, scopes: Sequence[str], query: str, limit: int = 10, ranking: str = "bm25"
    ) -> list[SearchHit]:
        """Text units matching ``query`` in the latest versions of the items in ``scopes``, best first.

        ``ranking="bm25"`` (the default) weighs rare words more and long units less; ``"count"`` just counts
        the query's words in each unit (the naive baseline of the search benchmark). A scope that holds
        nothing gives no results, like an empty one. Units with no query word are never returned.
        """
        if ranking not in RANKINGS:
            raise MemoryStoreError(f"ranking must be one of {', '.join(RANKINGS)}, got {ranking!r}")
        if limit < 1:
            return []
        ids = [i for i in (self._scope_id(check_scope(s)) for s in dict.fromkeys(scopes)) if i is not None]
        words = list(dict.fromkeys(terms(query)))
        if not ids or not words:
            return []
        marks = _placeholders(ids)
        count, total = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(u.length), 0) FROM units u JOIN items i ON i.id = u.item_id "
            f"WHERE i.scope_id IN ({marks})",
            tuple(ids),
        ).fetchone()
        if not count:
            return []
        average = total / count
        term_rows = self._conn.execute(
            f"SELECT id, term, df FROM terms WHERE scope_id IN ({marks}) "
            f"AND term IN ({_placeholders(words)})",
            (*ids, *words),
        ).fetchall()
        if not term_rows:
            return []
        df: Counter[str] = Counter()
        for _id, term, n in term_rows:
            df[term] += int(n)
        idf = {t: math.log(1 + (count - n + 0.5) / (n + 0.5)) for t, n in df.items()}
        term_of = {int(r[0]): str(r[1]) for r in term_rows}
        hits: list[tuple[int, int, int, int]] = []  # term id, item id, unit seq, count
        for term_id, item_id, blob in self._conn.execute(
            f"SELECT term_id, item_id, data FROM postings WHERE term_id IN ({_placeholders(term_of)})",
            tuple(term_of),
        ):
            hits += [(int(term_id), int(item_id), seq, tf) for seq, tf in _unpack_postings(bytes(blob))]
        items = sorted({h[1] for h in hits})
        units: dict[tuple[int, int], tuple[Any, ...]] = {}
        for start in range(0, len(items), 500):
            batch = items[start : start + 500]
            for row in self._conn.execute(
                "SELECT u.item_id, u.seq, u.length, s.name, i.name, i.version, u.start_offset, u.end_offset "
                "FROM units u JOIN items i ON i.id = u.item_id JOIN scopes s ON s.id = i.scope_id "
                f"WHERE u.item_id IN ({_placeholders(batch)})",
                tuple(batch),
            ):
                units[(int(row[0]), int(row[1]))] = row[2:]
        scores: dict[tuple[int, int], float] = {}
        for term_id, item_id, seq, tf in hits:
            key = (item_id, seq)
            if ranking == "count":
                gain = float(tf)
            else:
                norm = BM25_K1 * (1 - BM25_B + BM25_B * units[key][0] / average)
                gain = idf[term_of[term_id]] * tf * (BM25_K1 + 1) / (tf + norm)
            scores[key] = scores.get(key, 0.0) + gain
        best = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        return [
            SearchHit(str(u[1]), str(u[2]), int(u[3]), int(u[4]), int(u[5]), score)
            for key, score in best
            for u in (units[key],)
        ]

    def _rewrite_pack(self, pack_id: int, replacements: Mapping[int, tuple[int, int | None, bytes]]) -> None:
        """Rebuild a pack from its live pieces only (with any recompressed replacements), or delete it if
        none are left. Runs inside forget's transaction, so a crash part-way leaves the old pack intact."""
        live = self._conn.execute(
            "SELECT id, codec, dict_id, pack_offset, stored_len FROM chunks "
            "WHERE pack_id = ? ORDER BY pack_offset",
            (pack_id,),
        ).fetchall()
        if not live:
            self._conn.execute("DELETE FROM packs WHERE id = ?", (pack_id,))
            return
        parts: list[bytes] = []
        offset = 0
        for chunk_id, codec_id, dict_id, old_offset, length in live:
            if chunk_id in replacements:
                codec_id, dict_id, payload = replacements[chunk_id]
            else:
                payload = self._payload(pack_id, old_offset, length)
            self._conn.execute(
                "UPDATE chunks SET codec = ?, dict_id = ?, pack_offset = ?, stored_len = ? WHERE id = ?",
                (codec_id, dict_id, offset, len(payload), chunk_id),
            )
            parts.append(payload)
            offset += len(payload)
        self._write_pack_data(pack_id, b"".join(parts))

    def _write_pack_data(self, pack_id: int, data: bytes) -> None:
        self._conn.execute("UPDATE packs SET data = ? WHERE id = ?", (data, pack_id))

    def _samples(self, scope_id: int) -> tuple[list[bytes], list[tuple[int, int]]]:
        """Every stored piece and small item of a scope, decoded and checked, with their source rows."""
        cache: dict[int, bytes] = {}
        samples: list[bytes] = []
        sources: list[tuple[int, int]] = []
        for chunk_id, codec_id, dict_id, raw_len, pack_id, offset, length, piece_hash in self._conn.execute(
            "SELECT id, codec, dict_id, raw_len, pack_id, pack_offset, stored_len, hash FROM chunks "
            "WHERE scope_id = ? ORDER BY id",
            (scope_id,),
        ).fetchall():
            payload = self._payload(pack_id, offset, length)
            samples.append(self._decode(codec_id, dict_id, raw_len, payload, piece_hash, cache))
            sources.append((SOURCE_PIECE, int(chunk_id)))
        for item_id, size, sha, codec_id, dict_id, data in self._conn.execute(
            "SELECT id, size, sha256, inline_codec, inline_dict, inline_data FROM items "
            "WHERE scope_id = ? AND inline_codec IS NOT NULL AND size > 0 ORDER BY id",
            (scope_id,),
        ).fetchall():
            raw = self._unpack(codec_id, dict_id, size, data, cache)
            if hashlib.sha256(raw).digest() != bytes(sha):
                raise MemoryCorruption("an item kept inside its record does not match its SHA-256")
            samples.append(raw)
            sources.append((SOURCE_ITEM, int(item_id)))
        return samples, sources

    def train_dictionary(self, scope: str, size: int) -> int:
        """Train a zstd dictionary of at most ``size`` bytes from the content ``scope`` already holds, and
        keep it for what is stored after it (by connections opened with ``use_dictionary``). Returns its
        row id. Content stored earlier is not recompressed.

        Only the scope's own content is used, so a dictionary never carries one scope's text into another,
        and nothing reaches it that didn't pass the secret check on the way in. What it was trained from is
        recorded, so forgetting any of that content retires the dictionary. Its bytes and its source list
        count against the scope's limit. Owner-only (the benchmark uses it); agents can't train dictionaries.
        """
        check_scope(scope)
        if isinstance(size, bool) or not 256 <= size <= 1 << 20:
            raise MemoryStoreError(f"dictionary size must be 256 bytes to 1 MiB, got {size!r}")
        scope_id = self._scope_id(scope)
        if scope_id is None:
            raise MemoryStoreError(f"{scope} holds nothing to train a dictionary from")
        samples, sources = self._samples(scope_id)
        try:
            dictionary = codec.train_dictionary(samples, size)
        except Exception as exc:  # zstd refuses when the samples are too few or too small
            raise MemoryStoreError(
                f"{scope} doesn't hold enough data to train a {size:,}-byte dictionary ({exc})"
            ) from None
        cost = len(dictionary) + SOURCE_ROW_BYTES * len(sources)
        with self._transaction() as conn:
            used = conn.execute("SELECT used_bytes FROM scopes WHERE id = ?", (scope_id,)).fetchone()[0]
            if used + cost > self.settings.max_scope_bytes:
                raise MemoryQuotaExceeded(
                    f"a {len(dictionary):,}-byte dictionary would put {scope} at {used + cost:,} counted "
                    f"bytes; the limit per scope is {self.settings.max_scope_bytes:,}"
                )
            dict_row = int(
                conn.execute(
                    "INSERT INTO dictionaries (scope_id, sha256, data, created_at, origin) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (scope_id, hashlib.sha256(dictionary).digest(), dictionary, int(time.time()), "manual"),
                ).lastrowid
                or 0
            )
            conn.executemany(
                "INSERT INTO dictionary_sources (dict_id, kind, ref_id) VALUES (?, ?, ?)",
                [(dict_row, kind, ref) for kind, ref in sources],
            )
            conn.execute("UPDATE scopes SET used_bytes = used_bytes + ? WHERE id = ?", (cost, scope_id))
        return dict_row

    def vacuum(self) -> None:
        """Rewrite the file without free pages, so its size is what the content really takes."""
        self._conn.execute("VACUUM")

    # ------------------------------------------------------------------------------------ reading

    def info(self, scope: str, name: str, version: int | None = None) -> ItemInfo:
        return self._info(scope, name, self._item_row(scope, name, version))

    def _read_inline(self, row: tuple[Any, ...], scope: str, name: str) -> bytes:
        size, sha, inline_codec, inline_dict, inline_data = row[3], row[4], row[7], row[8], row[9]
        raw = self._unpack(inline_codec, inline_dict, int(size), bytes(inline_data), {})
        if hashlib.sha256(raw).digest() != bytes(sha):
            raise MemoryCorruption(f"{scope} {name!r} does not rebuild to its recorded size and SHA-256")
        return raw

    def read(self, scope: str, name: str, version: int | None = None) -> bytes:
        """The item's exact bytes. Every piece and the whole item are checked against their SHA-256."""
        row = self._item_row(scope, name, version)
        if row[7] is not None:
            return self._read_inline(row, scope, name)
        scope_id, item_id, _version, size, sha = row[:5]
        cache: dict[int, bytes] = {}
        parts = [
            self._decode(
                codec_id, dict_id, raw_len, self._payload(pack_id, offset, length), piece_hash, cache
            )
            for codec_id, dict_id, raw_len, pack_id, offset, length, piece_hash in self._conn.execute(
                "SELECT c.codec, c.dict_id, c.raw_len, c.pack_id, c.pack_offset, c.stored_len, c.hash "
                "FROM item_chunks ic JOIN chunks c ON c.id = ic.chunk_id AND c.scope_id = ? "
                "JOIN packs p ON p.id = c.pack_id AND p.scope_id = c.scope_id "
                "WHERE ic.item_id = ? ORDER BY ic.seq",
                (scope_id, item_id),
            ).fetchall()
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
        if row[7] is not None:
            return self._read_inline(row, scope, name)[start:end]
        cache: dict[int, bytes] = {}
        out = bytearray()
        for (
            offset,
            codec_id,
            dict_id,
            raw_len,
            pack_id,
            pack_offset,
            stored_len,
            piece_hash,
        ) in self._conn.execute(
            "SELECT ic.offset, c.codec, c.dict_id, c.raw_len, c.pack_id, c.pack_offset, c.stored_len, c.hash "
            "FROM item_chunks ic JOIN chunks c ON c.id = ic.chunk_id AND c.scope_id = ? "
            "JOIN packs p ON p.id = c.pack_id AND p.scope_id = c.scope_id "
            "WHERE ic.item_id = ? AND ic.offset < ? AND ic.offset + c.raw_len > ? ORDER BY ic.seq",
            (scope_id, item_id, end, start),
        ).fetchall():
            payload = self._payload(pack_id, pack_offset, stored_len)
            raw = self._decode(codec_id, dict_id, raw_len, payload, piece_hash, cache)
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
        """The counted bytes and versions of a scope, worked out again from its rows."""
        pieces, stored = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(stored_len), 0) FROM chunks WHERE scope_id = ?", (scope_id,)
        ).fetchone()
        packs = self._conn.execute("SELECT COUNT(*) FROM packs WHERE scope_id = ?", (scope_id,)).fetchone()[0]
        items = self._conn.execute(
            "SELECT name, source, (SELECT COUNT(*) FROM item_chunks WHERE item_id = items.id), "
            "COALESCE(LENGTH(inline_data), 0) FROM items WHERE scope_id = ?",
            (scope_id,),
        ).fetchall()
        dictionaries = self._conn.execute(
            "SELECT COALESCE(SUM(LENGTH(data)), 0) FROM dictionaries WHERE scope_id = ?", (scope_id,)
        ).fetchone()[0]
        sources = self._conn.execute(
            "SELECT COUNT(*) FROM dictionary_sources s JOIN dictionaries d ON d.id = s.dict_id "
            "WHERE d.scope_id = ?",
            (scope_id,),
        ).fetchone()[0]
        used = (
            self._index_cost(scope_id)
            + stored
            + PIECE_ROW_BYTES * pieces
            + PACK_ROW_BYTES * packs
            + sum(_item_cost(*row) for row in items)
            + dictionaries
            + SOURCE_ROW_BYTES * sources
        )
        return used, len(items)

    def _index_cost(self, scope_id: int) -> int:
        words, text = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(CAST(term AS BLOB))), 0) FROM terms WHERE scope_id = ?",
            (scope_id,),
        ).fetchone()
        units = self._unit_count(scope_id)
        postings, posting_bytes = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(p.data)), 0) FROM postings p "
            "JOIN items i ON i.id = p.item_id WHERE i.scope_id = ?",
            (scope_id,),
        ).fetchone()
        lists, list_bytes = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(t.data)), 0) FROM item_terms t "
            "JOIN items i ON i.id = t.item_id WHERE i.scope_id = ?",
            (scope_id,),
        ).fetchone()
        return int(
            TERM_ROW_BYTES * words
            + 2 * text
            + UNIT_ROW_BYTES * units
            + POSTING_ROW_BYTES * postings
            + posting_bytes
            + ITEM_TERMS_ROW_BYTES * lists
            + list_bytes
        )

    def _unit_count(self, scope_id: int) -> int:
        return int(
            self._conn.execute(
                "SELECT COUNT(*) FROM units u JOIN items i ON i.id = u.item_id WHERE i.scope_id = ?",
                (scope_id,),
            ).fetchone()[0]
        )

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
                "SELECT COUNT(*), COALESCE(SUM(raw_len), 0), COALESCE(SUM(stored_len), 0) FROM chunks "
                "WHERE scope_id = ?",
                (scope_id,),
            ).fetchone()
            inline_count, inline_raw, inline_stored = self._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0), COALESCE(SUM(LENGTH(inline_data)), 0) FROM items "
                "WHERE scope_id = ? AND inline_codec IS NOT NULL AND size > 0",
                (scope_id,),
            ).fetchone()
            dictionaries = self._conn.execute(
                "SELECT COALESCE(SUM(LENGTH(data)), 0) FROM dictionaries WHERE scope_id = ?", (scope_id,)
            ).fetchone()[0]
            units = self._unit_count(scope_id)
            scopes.append(
                ScopeStats(
                    scope,
                    names,
                    versions,
                    logical,
                    pieces + inline_count,
                    unique + inline_raw,
                    stored + inline_stored,
                    counted,
                    dictionaries,
                    units,
                    self._index_cost(scope_id),
                )
            )
        return StoreStats(scopes, self.path.stat().st_size)

    def _verify_index(self) -> list[str]:
        """The search index points only at real units of real items in the same scope, and each word's
        unit count is right."""
        problems = []
        unit_seqs: dict[int, set[int]] = {}
        for item_id, seq, start, end, size in self._conn.execute(
            "SELECT u.item_id, u.seq, u.start_offset, u.end_offset, i.size FROM units u "
            "LEFT JOIN items i ON i.id = u.item_id ORDER BY u.item_id, u.seq"
        ):
            unit_seqs.setdefault(int(item_id), set()).add(int(seq))
            if size is None:
                problems.append(f"search unit {item_id}/{seq}: its item does not exist")
            elif not 0 <= start < end <= size:
                problems.append(f"search unit {item_id}/{seq}: bytes {start} to {end} are outside its item")
        df: Counter[int] = Counter()
        words_of: dict[int, set[int]] = {}
        bad = 0
        for term_id, item_id, blob, same_scope in self._conn.execute(
            "SELECT p.term_id, p.item_id, p.data, "
            "EXISTS (SELECT 1 FROM terms t JOIN items i ON i.id = p.item_id "
            "WHERE t.id = p.term_id AND t.scope_id = i.scope_id) FROM postings p"
        ):
            try:
                pairs = _unpack_postings(bytes(blob))
            except MemoryCorruption:
                bad += 1
                continue
            if not same_scope or not pairs or any(s not in unit_seqs.get(int(item_id), ()) for s, _ in pairs):
                bad += 1
            df[int(term_id)] += len(pairs)
            words_of.setdefault(int(item_id), set()).add(int(term_id))
        if bad:
            problems.append(f"search index: {bad} entries point at a missing word or unit, or across scopes")
        wrong = sum(
            1 for term_id, n in self._conn.execute("SELECT id, df FROM terms") if n <= 0 or df[term_id] != n
        )
        if wrong:
            problems.append(f"search index: {wrong} words have the wrong number of units")
        lists = {
            int(i): set(_unpack_gaps(bytes(d)))
            for i, d in self._conn.execute("SELECT item_id, data FROM item_terms")
        }
        if lists != words_of:
            problems.append("search index: the word lists of some items don't match their entries")
        return problems

    def verify(self) -> VerifyReport:
        """Check every piece, pack, reference count and item. Reports problems; changes nothing."""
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
            pack_id,
            offset,
            length,
            piece_hash,
            refcount,
            used,
            pack_scope_ok,
        ) in self._conn.execute(
            "SELECT c.id, s.name, c.codec, c.dict_id, c.raw_len, c.pack_id, c.pack_offset, c.stored_len, "
            "c.hash, c.refcount, (SELECT COUNT(*) FROM item_chunks ic WHERE ic.chunk_id = c.id), "
            "EXISTS (SELECT 1 FROM packs p WHERE p.id = c.pack_id AND p.scope_id = c.scope_id) "
            "FROM chunks c JOIN scopes s ON s.id = c.scope_id ORDER BY c.id"
        ).fetchall():
            report.pieces_checked += 1
            try:
                if not pack_scope_ok:
                    raise MemoryCorruption(f"its pack {pack_id} is missing or belongs to another scope")
                self._decode(
                    codec_id, dict_id, raw_len, self._payload(pack_id, offset, length), piece_hash, cache
                )
            except MemoryCorruption as exc:
                report.problems.append(f"{scope} piece {chunk_id}: {exc}")
            if refcount != used:
                report.problems.append(
                    f"{scope} piece {chunk_id}: reference count {refcount}, but used {used} times"
                )
        # Every byte of every pack must belong to exactly one live piece: no gaps (dead bytes left behind),
        # no overlaps.
        spans: dict[int, list[tuple[int, int]]] = {}
        for pack_id, offset, length in self._conn.execute(
            "SELECT pack_id, pack_offset, stored_len FROM chunks ORDER BY pack_id, pack_offset"
        ):
            spans.setdefault(int(pack_id), []).append((int(offset), int(length)))
        for pack_id, scope, pack_len in self._conn.execute(
            "SELECT p.id, s.name, LENGTH(p.data) FROM packs p "
            "JOIN scopes s ON s.id = p.scope_id ORDER BY p.id"
        ).fetchall():
            covered = 0
            for offset, length in spans.get(int(pack_id), []):
                if offset != covered:
                    report.problems.append(
                        f"{scope} pack {pack_id}: bytes {covered} to {offset} belong to no piece"
                        if offset > covered
                        else f"{scope} pack {pack_id}: pieces overlap at byte {offset}"
                    )
                covered = max(covered, offset + length)
            if covered != pack_len:
                report.problems.append(
                    f"{scope} pack {pack_id}: {pack_len - covered} bytes at the end belong to no piece"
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
        report.problems += self._verify_index()
        for scope, name, version in self._conn.execute(
            "SELECT s.name, i.name, i.version FROM items i JOIN scopes s ON s.id = i.scope_id ORDER BY i.id"
        ).fetchall():
            report.items_checked += 1
            try:
                self.read(scope, name, version)
            except MemoryCorruption as exc:
                report.problems.append(f"{scope} {name!r} version {version}: {exc}")
        return report
