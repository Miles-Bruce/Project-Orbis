"""The box: runs a Python program that nobody checked, without giving it your computer (M9).

The program is read by a Python that was compiled to WebAssembly and runs under Wasmtime. Such a program can
only do what it is handed, and it is handed a copy of the task's files and nothing else (see
``sandbox_worker.py``). Around that is a second wall: the box runs in a process of its own without your
environment variables, and ORBIS ends that process when a limit is reached.

What comes out is data from an untrusted source: text, and files under names the program chose. ``Box.run``
returns them; it never writes into your folders.

Honest limits: this is a strong wall for mistakes and ordinary attacks, not a promise against somebody with
an unknown hole in Wasmtime (threat model T25). The program never chooses the WebAssembly itself, only the
text that the same, known Python reads. How much it writes is watched from outside, so it can go over the
limit for a moment.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import importlib.metadata
import importlib.util
import io
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import OrbisError

WASM = "python.wasm"
LIBRARY = "python314.zip"
PYTHON_VERSION = "3.14.11"
# Built from Python's own source by .github/workflows/sandbox-python.yml. A box with other content is refused.
FINGERPRINTS = {
    WASM: "c6eda077a0ec8014f0260c911e2835137e930f8ab0b599c94802599a8c11589e",
    LIBRARY: "453bea073a79932b1fd6f7ba082358fdebbe79f345db61b7e3b311e9846bb7d9",
}
RELEASE = f"sandbox-python-{PYTHON_VERSION}"
ARCHIVE = f"orbis-python-{PYTHON_VERSION}-wasi.zip"
SOURCE = f"https://github.com/Miles-Bruce/Project-Orbis/releases/download/{RELEASE}/{ARCHIVE}"
WASMTIME = 51  # the version this was tested with; newer ones may have another interface

# All that the box's process gets from the environment, and the program not even that. Windows needs the
# first; from the others wasmtime learns the kind of processor.
PASSED_ON = ("SYSTEMROOT", "PROCESSOR_ARCHITECTURE", "PROCESSOR_ARCHITEW6432")
POLL_SECONDS = 0.02
MAX_PATH_BYTES = 500  # of a folder below the program's own; systems refuse paths somewhere above 1,000
LOOKS = 20  # so many looks in a row can't all meet a folder that an honest program is just deleting
START_SECONDS = 60.0  # the very first start prepares the Python; a slow computer needs its time
MAX_BOX_FILE = 100 << 20
WINDOWS = sys.platform == "win32"
_WORKER = Path(__file__).with_name("sandbox_worker.py")


class SandboxError(OrbisError):
    """The box isn't installed, is damaged, or could not be used. Nothing ran outside of it instead."""


@dataclass(frozen=True)
class BoxLimits:
    seconds: float = 10.0
    memory_bytes: int = 256 << 20
    output_bytes: int = 100_000  # for each of the two outputs
    files_bytes: int = 10_000_000  # everything in its folders, the copied files included
    max_files: int = 1000  # more than were copied in


@dataclass(frozen=True)
class BoxResult:
    ended: str  # "exit", or why it was stopped: "time", "output", "files", "crash"
    code: int | None = None  # with "exit"
    stdout: str = ""
    stderr: str = ""
    why: str = ""
    # New and changed files, only if the program ended by itself: a stopped one may have left half a file.
    files: dict[str, bytes] = field(default_factory=dict)
    left_out: tuple[str, ...] = ()  # what it left that is no ordinary file: links, folders too deep, ...
    seconds: float = 0.0

    def describe(self) -> str:
        """How it ended, in a few words."""
        if self.ended == "exit":
            return f"it ended with exit code {self.code}"
        return {
            "time": "it was stopped: it used all its time",
            "output": "it was stopped: it printed too much",
            "files": "it was stopped: it wrote too much",
        }.get(self.ended, f"it broke down ({self.why})")


def default_folder() -> Path:
    """One box for all projects of this user."""
    return Path(os.environ.get("ORBIS_SANDBOX_DIR") or Path.home() / ".orbis" / "sandbox")


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check_wasmtime() -> tuple[str, str]:
    """Its version, and the folder it is installed in."""
    spec = importlib.util.find_spec("wasmtime")
    if spec is None or spec.origin is None:
        raise SandboxError('the package wasmtime is missing: pip install "project-orbis[sandbox]"')
    version = importlib.metadata.version("wasmtime")
    if version.split(".")[0] != str(WASMTIME):
        raise SandboxError(
            f"wasmtime {version} is installed, and this ORBIS was tested with {WASMTIME}: "
            'pip install "project-orbis[sandbox]"'
        )
    return version, str(Path(spec.origin).parent.parent)


class Box:
    """An installed box. ``Box.open`` checks that it is the one ORBIS knows."""

    def __init__(self, folder: Path, wasmtime: str, packages: str) -> None:
        self.folder, self.wasmtime, self._packages = folder, wasmtime, packages

    @classmethod
    def open(cls, folder: Path | None = None) -> Box:
        folder = folder or default_folder()
        version, packages = check_wasmtime()
        for name, expected in FINGERPRINTS.items():
            path = folder / "python" / name
            if not path.is_file():
                raise SandboxError(f"the box isn't installed in {folder}: run `orbis sandbox install`")
            if _sha256(path) != expected:
                raise SandboxError(
                    f"{path} is not the file ORBIS installs; run `orbis sandbox install` to replace it"
                )
        return cls(folder, version, packages)

    def about(self) -> dict[str, str]:
        """For the trace: what exactly read the program."""
        return {"python": PYTHON_VERSION, "python_sha256": FINGERPRINTS[WASM], "wasmtime": self.wasmtime}

    def prepare(self) -> None:
        """Compile the Python for this computer now, so that the first program doesn't wait for it."""
        with _temporary_folder() as base:
            answer = self._job(base, {"program": None}, START_SECONDS, lambda: None)[0]
        if not isinstance(answer, dict) or answer.get("ended") != "exit":
            raise SandboxError(f"the box could not be prepared: {answer}")

    def run(
        self,
        program: str,
        files: Path | Mapping[str, bytes],
        *,
        stdin: str = "",
        limits: BoxLimits | None = None,
    ) -> BoxResult:
        """Run ``program`` (a relative path with forward slashes) on a copy of ``files``."""
        limits = limits or BoxLimits()
        with _temporary_folder() as base:
            work = base / "work"
            before = _copy(files, work)
            (base / "tmp").mkdir()
            for name in ("stdout", "stderr"):
                (base / name).touch()
            (base / "stdin").write_bytes(stdin.encode("utf-8", "replace"))

            def too_much() -> str | None:
                if any((base / n).stat().st_size > limits.output_bytes for n in ("stdout", "stderr")):
                    return "output"
                size, count = _usage(work, base / "tmp")
                too_many = count > len(before) + limits.max_files
                return "files" if size > limits.files_bytes or too_many else None

            job = {
                "program": program,
                "seconds": limits.seconds,
                "memory_bytes": limits.memory_bytes,
                "files_bytes": limits.files_bytes,
                "work": str(work),
                "temporary": str(base / "tmp"),
                **{name: str(base / name) for name in ("stdin", "stdout", "stderr")},
            }
            started = time.monotonic()
            answer, stopped = self._job(base, job, limits.seconds + START_SECONDS, too_much)
            seconds = round(time.monotonic() - started, 3)
            # A fast program can go over a limit and end between two looks.
            stopped = stopped or too_much()
            out, err = (_text(base / n, limits.output_bytes) for n in ("stdout", "stderr"))
            if stopped:
                return BoxResult(stopped, stdout=out, stderr=err, seconds=seconds)
            if not isinstance(answer, dict) or answer.get("ended") not in ("exit", "time", "crash", "files"):
                raise SandboxError(f"the box itself failed: {(answer or {}).get('why')}")
            ended = str(answer["ended"])
            changed, left_out = _changes(work, before, limits) if ended == "exit" else ({}, ())
            return BoxResult(
                ended,
                stdout=out,
                stderr=err,
                code=answer.get("code"),
                why=str(answer.get("why", "")),
                files=changed,
                left_out=left_out,
                seconds=seconds,
            )

    def _job(
        self, base: Path, job: dict[str, Any], seconds: float, too_much: Any
    ) -> tuple[dict[str, Any] | None, str | None]:
        """One worker process: its answer, or which limit made ORBIS end it."""
        settings = base / "cache.toml"
        # A JSON string is also a TOML string.
        settings.write_text(
            f"[cache]\ndirectory = {json.dumps(str(self.folder / 'cache'))}\n", encoding="utf-8"
        )
        job |= {
            "packages": self._packages,
            "cache": str(settings),
            "wasm": str(self.folder / "python" / WASM),
            "library": str(self.folder / "python"),
        }
        with (base / "answer").open("wb") as answer:
            process = subprocess.Popen(  # noqa: S603 - fixed program and arguments; the job goes in on stdin
                [sys.executable, "-I", str(_WORKER)],
                stdin=subprocess.PIPE,
                stdout=answer,
                stderr=subprocess.DEVNULL,
                cwd=base,
                env={k: v for k, v in os.environ.items() if k.upper() in PASSED_ON},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
            )
        assert process.stdin is not None
        try:
            with contextlib.suppress(OSError):  # it ended already; the missing answer says so
                process.stdin.write(json.dumps(job).encode("utf-8") + b"\n")
                process.stdin.flush()  # and it stays open: if ORBIS is killed, the worker sees it close
            deadline = time.monotonic() + seconds
            while True:
                looked = time.monotonic()
                if stopped := too_much():
                    return None, stopped
                if looked > deadline:
                    return None, "time"
                # Looking at many files takes time itself; most of it is left to the program.
                pause = max(POLL_SECONDS, 3 * (time.monotonic() - looked))
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(pause)
                    break
        finally:
            process.kill()
            process.wait()
            with contextlib.suppress(OSError):
                process.stdin.close()
        written = (base / "answer").read_bytes()
        try:
            found = json.loads(written)
        except ValueError:
            found = None
        if not isinstance(found, dict):
            code = process.returncode & 0xFFFFFFFF  # as Windows writes it: 0xc0000005 is a crash
            found = {"ended": "failed", "why": f"no answer, exit code {code:#x}, it wrote {written[:200]!r}"}
        return found, None


# --------------------------------------------------------------------------------------- its folders


def _long(path: Path) -> str:
    """On Windows, names such as ``x.`` can only be reached, and deleted, in this form."""
    return f"\\\\?\\{path}" if sys.platform == "win32" else str(path)


@contextlib.contextmanager
def _temporary_folder() -> Iterator[Path]:
    base = Path(tempfile.mkdtemp(prefix="orbis-box-")).resolve()
    try:
        yield base
    finally:
        shutil.rmtree(_long(base), ignore_errors=True)


def _copy(files: Path | Mapping[str, bytes], work: Path) -> dict[str, str]:
    """Copy the task's files in, and return their hashes. Links are left out."""
    work.mkdir()
    hashes: dict[str, str] = {}
    if isinstance(files, Path):
        found: Iterator[tuple[str, bytes]] = (
            (path.relative_to(files).as_posix(), path.read_bytes())
            for folder, _, names in os.walk(files)
            for path in (Path(folder) / name for name in names)
            if not path.is_symlink()
        )
    else:
        found = iter(files.items())
    for rel, data in found:
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        hashes[rel] = hashlib.sha256(data).hexdigest()
    return hashes


def _usage(*folders: Path) -> tuple[float, int]:
    """Bytes and entries. What a program hides from this look counts as endless: a path so long that it can't
    be opened from outside, or a folder that moves whenever ORBIS looks."""
    for _ in range(LOOKS):
        size = count = 0
        missed = False
        for folder in folders:
            for here, _, files, entries, whole in _walk(folder):
                if len(os.fsencode(here)) > MAX_PATH_BYTES:
                    return math.inf, count
                missed |= not whole
                count += entries
                size += sum(files.values())
        if not missed:
            return size, count
    return math.inf, count


def _walk(folder: Path) -> Iterator[tuple[str, list[str], dict[str, int], int, bool]]:
    """(path below ``folder``, links and other odd things, ordinary files with their sizes, entries, and
    whether this is all: something may be deleted or moved between two steps)."""
    left = [""]
    while left:
        here = left.pop()
        odd: list[str] = []
        files: dict[str, int] = {}
        count, whole = 0, True
        try:
            with os.scandir(_long(folder / here) if here else _long(folder)) as entries:
                for entry in entries:
                    count += 1
                    rel = f"{here}/{entry.name}" if here else entry.name
                    try:
                        # Windows keeps the size in the folder's list as it was when the file was last closed.
                        info = os.lstat(entry.path) if WINDOWS else entry.stat(follow_symlinks=False)
                    except OSError:
                        odd.append(rel)
                        whole = False
                        continue
                    if stat.S_ISREG(info.st_mode) and not _is_link(info):
                        files[rel] = info.st_size
                    elif stat.S_ISDIR(info.st_mode) and not _is_link(info):
                        left.append(rel)
                    else:
                        odd.append(rel)
        except OSError:
            odd.append(here)
            whole = False
        yield here, odd, files, count, whole


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _changes(
    work: Path, before: Mapping[str, str], limits: BoxLimits
) -> tuple[dict[str, bytes], tuple[str, ...]]:
    changed: dict[str, bytes] = {}
    odd: list[str] = []
    for _, strange, files, _, _ in _walk(work):
        odd += strange
        for rel, size in files.items():
            try:
                if size > limits.files_bytes:
                    raise OSError
                rel.encode("utf-8")  # Linux allows names that are no text; nobody could write them down
                data = Path(_long(work) + os.sep + rel.replace("/", os.sep)).read_bytes()
            except (OSError, UnicodeEncodeError):
                odd.append(rel)
                continue
            if hashlib.sha256(data).hexdigest() != before.get(rel):
                changed[rel] = data
    return dict(sorted(changed.items())), tuple(
        sorted(name.encode("utf-8", "replace").decode("utf-8") for name in odd)
    )


def _text(path: Path, limit: int) -> str:
    with path.open("rb") as file:
        return file.read(limit).decode("utf-8", "replace").replace("\r\n", "\n")


# ------------------------------------------------------------------------------------------ installing


def download(url: str = SOURCE) -> bytes:
    """The archive for ``install``, which checks it: a wrong file can't get further than that."""
    try:
        with urllib.request.urlopen(url, timeout=60) as answer:  # noqa: S310 - the fixed https address above
            data: bytes = answer.read(MAX_BOX_FILE)
    except (OSError, http.client.HTTPException) as exc:
        raise SandboxError(f"could not download {url}: {exc}") from None
    return data


def install(archive: bytes, folder: Path | None = None) -> Box:
    """Put the box's Python in its place. Only the exact files that this ORBIS knows are accepted."""
    folder = folder or default_folder()
    found: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as packed:
            for name in FINGERPRINTS:
                with packed.open(name) as file:
                    found[name] = file.read(MAX_BOX_FILE)
    except (zipfile.BadZipFile, KeyError, OSError, EOFError, NotImplementedError, RuntimeError):
        raise SandboxError("this is not the file with the box's Python") from None
    for name, data in found.items():
        if hashlib.sha256(data).hexdigest() != FINGERPRINTS[name]:
            raise SandboxError(f"{name} is not the file this ORBIS knows, so nothing was installed")
    target = folder / "python"
    target.mkdir(parents=True, exist_ok=True)
    for name, data in found.items():
        new = target / f"{name}.new"
        new.write_bytes(data)
        os.replace(new, target / name)
    box = Box.open(folder)
    box.prepare()
    return box
