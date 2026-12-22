"""The benchmark corpora (docs/milestone-3.md, "Corpora"). No downloads: everything is read from this
repository's git history, from the Python running the suite, or generated with a fixed seed.

A corpus is a list of ``(name, bytes)`` in the order they are stored. The same name appearing again is a
new version of that item. Content that holds an API-key shape is left out (the store refuses it) and
counted, so the results say how much was left out.
"""

from __future__ import annotations

import contextlib
import io
import json
import math
import random
import re
import shutil
import struct
import subprocess
import sysconfig
import tarfile
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..guard import find_secrets
from ..store import NAME_RE

CORPUS_TAG = "v0.3.0"  # the docs and history are read at this tag, so the corpora don't drift
TEXT_CORPORA = ("orbis-history", "python-stdlib", "edits", "traces", "notes")
ALL_CORPORA = (*TEXT_CORPORA, "random", "precompressed")

Item = tuple[str, bytes]


@dataclass
class Corpus:
    name: str
    description: str
    items: list[Item]
    params: dict[str, Any] = field(default_factory=dict)
    left_out: int = 0  # items left out because they hold a key shape
    groups: dict[str, str] = field(default_factory=dict)  # item name -> group (the notes' size classes)
    subgroups: dict[str, str] = field(default_factory=dict)  # item name -> a narrower class inside a group

    @property
    def logical_bytes(self) -> int:
        return sum(len(data) for _, data in self.items)

    @property
    def names(self) -> int:
        return len({name for name, _ in self.items})

    def summary(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "items": self.names,
            "versions": len(self.items),
            "logical_bytes": self.logical_bytes,
            "left_out_for_key_shapes": self.left_out,
            "params": self.params,
        }


@dataclass(frozen=True)
class Scale:
    """How big to make each corpus. ``full`` is the published run; ``smoke`` is for CI."""

    history_limit: int | None = None  # None: every snapshot up to CORPUS_TAG
    stdlib_files: int | None = None
    edit_rounds: int = 50
    edit_docs: int | None = None
    trace_runs: int = 25
    trace_examples: tuple[str, ...] = ("hello-file", "injection-guard", "changelog")
    random_bytes: int = 32 * 1024 * 1024
    precompressed_files: int | None = None
    notes: int = 2000


FULL = Scale()
SMOKE = Scale(
    history_limit=1,
    stdlib_files=12,
    edit_rounds=3,
    edit_docs=2,
    trace_runs=2,
    trace_examples=("hello-file",),
    random_bytes=128 * 1024,
    precompressed_files=12,
    notes=24,
)


def _safe_name(raw: str, taken: set[str]) -> str:
    name = re.sub(r"[^A-Za-z0-9._/-]", "_", raw).strip("/")
    name = re.sub(r"/+", "/", name)[:190]
    if not name or not name[0].isalnum():
        name = "x" + name
    base, n = name, 1
    while name in taken:
        n += 1
        name = f"{base}~{n}".replace("~", "-")
    if not NAME_RE.fullmatch(name):
        raise ValueError(f"can't make a valid item name from {raw!r}")
    taken.add(name)
    return name


def _drop_secrets(items: Iterable[Item]) -> tuple[list[Item], int]:
    kept, dropped = [], 0
    for name, data in items:
        if find_secrets(data) or find_secrets(name.encode("utf-8")):
            dropped += 1
        else:
            kept.append((name, data))
    return kept, dropped


def git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    """Run git with fixed arguments in ``repo`` and return its output."""
    program = shutil.which("git")
    if program is None:
        raise RuntimeError("the benchmark needs git, to read this repository's history")
    return subprocess.run(  # noqa: S603 - fixed program and arguments
        [program, "-C", str(repo), *args], input=data, capture_output=True, check=True
    ).stdout


def _tar_files(blob: bytes) -> list[tuple[str, bytes]]:
    out = []
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        for member in tar.getmembers():
            if member.isfile():
                handle = tar.extractfile(member)
                if handle is not None:
                    out.append((member.name, handle.read()))
    return out


def history_commits(repo: Path, limit: int | None = None) -> list[str]:
    commits = git(repo, "rev-list", "--reverse", "--first-parent", CORPUS_TAG).decode().split()
    return commits[-limit:] if limit else commits


def orbis_history(repo: Path, scale: Scale) -> Corpus:
    commits = history_commits(repo, scale.history_limit)
    taken: set[str] = set()
    items = []
    for index, commit in enumerate(commits):
        for path, data in _tar_files(git(repo, "archive", "--format=tar", commit)):
            items.append((_safe_name(f"s{index:03d}/{path}", taken), data))
    kept, dropped = _drop_secrets(items)
    return Corpus(
        "orbis-history",
        f"Every committed snapshot of this repository up to {CORPUS_TAG} (first-parent history), oldest "
        "first; each file of each snapshot is one item. The best case for deduplication.",
        kept,
        {
            "tag": CORPUS_TAG,
            "snapshots": len(commits),
            "first": commits[0][:7],
            "last": commits[-1][:7],
            "last_full": commits[-1],
        },
        dropped,
    )


def _stdlib_files(limit: int | None) -> list[tuple[str, bytes]]:
    root = Path(sysconfig.get_paths()["stdlib"])
    files = sorted(
        (p for p in root.rglob("*.py") if "site-packages" not in p.parts and "dist-packages" not in p.parts),
        key=lambda p: p.relative_to(root).as_posix(),
    )
    if limit:
        files = files[:limit]
    return [(p.relative_to(root).as_posix(), p.read_bytes()) for p in files]


def python_stdlib(scale: Scale) -> Corpus:
    taken: set[str] = set()
    items = [(_safe_name(f"lib/{path}", taken), data) for path, data in _stdlib_files(scale.stdlib_files)]
    kept, dropped = _drop_secrets(items)
    return Corpus(
        "python-stdlib",
        "The .py files of the standard library of the Python running the suite, one snapshot: ordinary "
        "unique text and code.",
        kept,
        {"files": len(items), "python_stdlib": Path(sysconfig.get_paths()["stdlib"]).name},
        dropped,
    )


def tag_docs(repo: Path, limit: int | None = None) -> list[tuple[str, bytes]]:
    """README.md and docs/**/*.md at CORPUS_TAG."""
    paths = [
        p
        for p in git(repo, "ls-tree", "-r", "--name-only", CORPUS_TAG, "--", "README.md", "docs/")
        .decode()
        .split()
        if p.endswith(".md")
    ]
    paths = sorted(paths)[:limit] if limit else sorted(paths)
    return [(p, git(repo, "show", f"{CORPUS_TAG}:{p}")) for p in paths]


def _small_edit(rng: random.Random, doc: bytes, words: list[bytes]) -> bytes:
    """One seeded insert, delete or replace of up to 80 bytes. Always changes the document."""
    while True:
        kind = rng.choice(("insert", "delete", "replace"))
        at = rng.randrange(len(doc) + 1)
        span = rng.randint(1, 80)
        text = b" ".join(rng.choice(words) for _ in range(rng.randint(1, 12)))[:80]
        if kind == "insert":
            new = doc[:at] + text + doc[at:]
        elif kind == "delete":
            new = doc[:at] + doc[at + span :]
        else:
            new = doc[:at] + text + doc[at + span :]
        if new != doc:
            return new


def edits(repo: Path, scale: Scale, seed: int = 3) -> Corpus:
    rng = random.Random(seed)
    docs = tag_docs(repo, scale.edit_docs)
    words = sorted({w for _, d in docs for w in d.split() if 2 < len(w) < 15}) or [b"word"]
    current = {path: data for path, data in docs}
    taken: set[str] = set()
    names = {path: _safe_name(f"edits/{path}", taken) for path, _ in docs}
    items = [(names[p], d) for p, d in docs]
    for _ in range(scale.edit_rounds):
        for path, _ in docs:
            doc = current[path]
            for _ in range(rng.randint(1, 3)):
                doc = _small_edit(rng, doc, words)
            current[path] = doc
            items.append((names[path], doc))
    kept, dropped = _drop_secrets(items)
    return Corpus(
        "edits",
        f"{len(docs)} documents (this repository's docs at {CORPUS_TAG}), each put through "
        f"{scale.edit_rounds} rounds of 1 to 3 seeded random edits (insert, delete or replace up to 80 "
        "bytes); every version is stored.",
        kept,
        {"documents": len(docs), "rounds": scale.edit_rounds, "seed": seed},
        dropped,
    )


def traces(repo: Path, scale: Scale) -> Corpus:
    """Trace events from scripted (free, offline) runs of the examples, exported as JSON Lines."""
    from ...cli import main
    from ...store import Store

    examples = repo / "examples"
    items: list[Item] = []
    ran: dict[str, int] = {}
    with tempfile.TemporaryDirectory(prefix="orbis-bench-traces-") as tmp:
        state = Path(tmp) / "state"
        for example in scale.trace_examples:
            job = examples / example
            args = [
                "--state-dir",
                str(state),
                "run",
                str(job / "task.yaml"),
                "--agent",
                str(job / "agent.yaml"),
            ]
            if (job / "policy.yaml").exists():
                args += ["--policy", str(job / "policy.yaml")]
            if example == "changelog":
                args += ["--project-root", "orbis=."]
            args += ["--script", str(job / "script.yaml")]
            ran[example] = 0
            for _ in range(scale.trace_runs):
                quiet_out, quiet_err = io.StringIO(), io.StringIO()
                with (
                    contextlib.chdir(repo),
                    contextlib.redirect_stdout(quiet_out),
                    contextlib.redirect_stderr(quiet_err),
                ):
                    code = main(args)
                if code != 0:
                    raise RuntimeError(f"the scripted {example} example failed (exit {code})")
                ran[example] += 1
        store = Store(state)
        try:
            for index, run in enumerate(reversed(store.list_runs(limit=100_000))):
                events = store.events(run.run_id)
                lines = "".join(json.dumps(e.to_dict(), sort_keys=True) + "\n" for e in events)
                items.append((f"traces/{run.task_id or 'run'}-{index:04d}.jsonl", lines.encode()))
        finally:
            store.close()
    taken: set[str] = set()
    items = [(_safe_name(n, taken), d) for n, d in items]
    kept, dropped = _drop_secrets(items)
    return Corpus(
        "traces",
        "Trace events (JSON Lines) of scripted runs of the examples ("
        + ", ".join(f"{k} x{v}" for k, v in ran.items())
        + "), made fresh for each benchmark run, so timestamps and run IDs differ from run to run.",
        kept,
        {"runs": ran},
        dropped,
    )


def random_bytes(scale: Scale, seed: int = 5) -> Corpus:
    rng = random.Random(seed)
    piece = min(1 << 20, scale.random_bytes)
    items = [(f"random/{i:03d}.bin", rng.randbytes(piece)) for i in range(scale.random_bytes // piece)]
    return Corpus(
        "random",
        f"{scale.random_bytes / (1 << 20):g} MiB of seeded random bytes in items of {piece / (1 << 20):g} "
        "MiB: "
        "the worst case.",
        items,
        {"bytes": scale.random_bytes, "seed": seed},
    )


def _png(data: bytes, width: int = 256) -> bytes:
    """A greyscale PNG whose pixels are ``data`` (padded to whole rows), compressed with zlib level 6."""
    height = max(1, -(-len(data) // width))
    data = data.ljust(width * height, b"\0")
    rows = b"".join(b"\0" + data[r * width : (r + 1) * width] for r in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 6))
        + chunk(b"IEND", b"")
    )


def precompressed(scale: Scale) -> Corpus:
    """Zip files and PNG images made from the stdlib corpus: data that is already compressed."""
    files = _stdlib_files(scale.precompressed_files)
    group = 64
    items: list[Item] = []
    for start in range(0, len(files), group):
        batch = files[start : start + group]
        index = start // group
        if index % 2 == 0:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for path, data in batch:
                    info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
                    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
            items.append((f"zip/{index:03d}.zip", buffer.getvalue()))
        else:
            items.append((f"png/{index:03d}.png", _png(b"".join(d for _, d in batch))))
    kept, dropped = _drop_secrets(items)
    return Corpus(
        "precompressed",
        "Zip files (deflate) and greyscale PNG images that the suite makes from the stdlib corpus, "
        "alternating, 64 source files each: data that is already compressed.",
        kept,
        {"files": len(files), "per_archive": group},
        dropped,
    )


_MARKUP = re.compile(rb"^\s*(?:[#>|*-]+|\d+\.)\s*")


def tag_sentences(repo: Path) -> list[bytes]:
    """Sentences from the docs at CORPUS_TAG, without Markdown markup or code blocks."""
    sentences: list[bytes] = []
    for _, doc in tag_docs(repo):
        in_code = False
        for line in doc.splitlines():
            if line.strip().startswith(b"```"):
                in_code = not in_code
                continue
            if in_code or b"|" in line:
                continue
            text = _MARKUP.sub(b"", line).strip()
            for sentence in re.split(rb"(?<=[.!?])\s+", text):
                if 20 <= len(sentence) <= 400:
                    sentences.append(sentence)
    return sentences


def _cut_utf8(data: bytes, size: int) -> bytes:
    return data[:size].decode("utf-8", errors="ignore").encode("utf-8")


def _note_edit(rng: random.Random, note: bytes, sentences: list[bytes], words: list[bytes]) -> bytes:
    """A word changed, a sentence added or a line removed. Always changes the note."""
    while True:
        kind = rng.choice(("word", "sentence", "line"))
        if kind == "word":
            parts = note.split(b" ")
            parts[rng.randrange(len(parts))] = rng.choice(words)
            new = b" ".join(parts)
        elif kind == "sentence":
            lines = note.split(b"\n")
            at = rng.randrange(len(lines) + 1)
            new = b"\n".join([*lines[:at], rng.choice(sentences), *lines[at:]])
        else:
            lines = note.split(b"\n")
            if len(lines) < 2:
                continue
            del lines[rng.randrange(len(lines))]
            new = b"\n".join(lines)
        if new != note and len(new) >= 1:
            return new


NOTE_GROUPS = (("200 B to 1 KB", 0, 1024), ("1 to 4 KB", 1024, 4096), ("4 to 8 KB", 4096, 8193))
# Narrower classes reported as well (added for the shrink round). Each lies inside one of NOTE_GROUPS, so a
# note can be in a group and a subgroup; the groups themselves, and the expectations about them, are as
# they were before the first run.
NOTE_SUBGROUPS = (("200 to 300 B", 0, 300),)


def notes(repo: Path, scale: Scale, seed: int = 7) -> Corpus:
    """Short notes of 200 B to 8 KB (log-uniform sizes) built from the docs' sentences, each saved in 1 to
    5 versions with small edits. Versions are stored in rounds: every note's first version, then every
    second version, and so on."""
    rng = random.Random(seed)
    sentences = tag_sentences(repo)
    words = sorted({w for s in sentences for w in s.split() if 2 < len(w) < 15})
    versions: list[list[bytes]] = []
    groups: dict[str, str] = {}
    subgroups: dict[str, str] = {}
    for _ in range(scale.notes):
        size = int(math.exp(rng.uniform(math.log(200), math.log(8192))))
        parts: list[bytes] = []
        length = 0
        while length < size:
            sentence = rng.choice(sentences)
            parts.append(sentence + (b"\n" if rng.random() < 0.3 else b" "))
            length += len(parts[-1])
        note = _cut_utf8(b"".join(parts), size)
        chain = [note]
        for _ in range(rng.randint(1, 5) - 1):
            chain.append(_note_edit(rng, chain[-1], sentences, words))
        versions.append(chain)
    names = [f"notes/n{i:05d}" for i in range(len(versions))]
    for name, chain in zip(names, versions, strict=True):
        groups[name] = next(g for g, low, high in NOTE_GROUPS if low <= len(chain[0]) < high)
        for g, low, high in NOTE_SUBGROUPS:
            if low <= len(chain[0]) < high:
                subgroups[name] = g
    items: list[Item] = []
    for round_ in range(5):
        items += [
            (name, chain[round_]) for name, chain in zip(names, versions, strict=True) if round_ < len(chain)
        ]
    kept, dropped = _drop_secrets(items)
    return Corpus(
        "notes",
        f"{len(versions)} short notes of 200 B to 8 KB (sizes spread evenly on a log scale) made from "
        f"sentences of this repository's docs at {CORPUS_TAG}, each saved in 1 to 5 versions with a small "
        "edit between versions (a word changed, a sentence added, a line removed).",
        kept,
        {"notes": len(versions), "seed": seed, "groups": [g for g, _, _ in NOTE_GROUPS]},
        dropped,
        groups,
        subgroups,
    )


BUILDERS: dict[str, Callable[[Path, Scale], Corpus]] = {
    "orbis-history": orbis_history,
    "python-stdlib": lambda repo, scale: python_stdlib(scale),
    "edits": edits,
    "traces": traces,
    "notes": notes,
    "random": lambda repo, scale: random_bytes(scale),
    "precompressed": lambda repo, scale: precompressed(scale),
}


def build(name: str, repo: Path, scale: Scale) -> Corpus:
    return BUILDERS[name](repo, scale)
