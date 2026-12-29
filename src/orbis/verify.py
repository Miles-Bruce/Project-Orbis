"""Verification (harness layer 6): independent checks of the agent's result.

Verifiers run in harness code with read-only access to the workspace. They never ask the agent whether it
succeeded. Failure details tell the agent *what* is wrong without revealing the expected answer.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .checkpoint import file_sha256, workspace_hashes
from .contracts import (
    MAX_VERIFIER_SCHEMA_BYTES,
    AgentReview,
    FileAbsent,
    FileContains,
    FileContainsAll,
    FileEquals,
    FileExists,
    FileMatches,
    FilesUnchanged,
    JsonMatchesSchema,
    ProgramOutput,
    VerifierSpec,
)
from .errors import WorkspaceError
from .paths import within_write_paths
from .programs import ProgramRunner
from .sandbox import SandboxError
from .trace import safe
from .workspace import Workspace

MAX_VERIFY_BYTES = 5_000_000
VERIFY_TIMEOUT_SECONDS = 10.0  # for one pattern or schema check, run in its own process
_WORKER = Path(__file__).with_name("verify_worker.py")


@dataclass(frozen=True)
class CheckResult:
    check: str
    passed: bool
    detail: str
    findings: tuple[str, ...] = ()  # a reviewer's own words: untrusted data


def _read_text(ws: Workspace, path: str) -> str:
    data, size = ws.read_bytes(path, max_bytes=MAX_VERIFY_BYTES + 1)
    if size > MAX_VERIFY_BYTES:
        raise WorkspaceError(f"{path} is too large to verify ({size} bytes)")
    return data.decode("utf-8", errors="replace")


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").rstrip()


def _first_difference(actual: str, expected: str) -> str:
    a, e = actual.split("\n"), expected.split("\n")
    for i, (x, y) in enumerate(zip(a, e, strict=False), start=1):
        if x != y:
            return f"content differs from the expected result, first at line {i}"
    return f"content has {len(a)} line(s); the expected result has {len(e)}"


class _CheckError(Exception):
    """A check that could not be completed; its message becomes the failure detail."""


def _isolated(job: dict[str, Any]) -> dict[str, Any]:
    """Run one job in ``verify_worker.py`` and stop it after VERIFY_TIMEOUT_SECONDS."""
    limit = VERIFY_TIMEOUT_SECONDS
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        done = subprocess.run(  # noqa: S603 - fixed program and arguments; the job goes in on stdin
            [sys.executable, "-I", str(_WORKER)],
            input=json.dumps(job).encode("utf-8"),
            capture_output=True,
            timeout=limit,
            creationflags=flags,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise _CheckError(f"the check took longer than {limit:g} seconds and was stopped") from None
    try:
        result = json.loads(done.stdout)
    except ValueError:
        result = None
    if done.returncode != 0 or not isinstance(result, dict) or "error" in result:
        problem = result.get("error") if isinstance(result, dict) else f"exit code {done.returncode}"
        raise _CheckError(f"the check could not be run ({problem})")
    return result


def _unchanged(spec: FilesUnchanged, ws: Workspace, start: Mapping[str, str] | None) -> CheckResult:
    label = spec.type
    if start is None:
        return CheckResult(label, False, "this run has no record of its starting files")
    if spec.paths is None:  # everything outside write_paths
        now = workspace_hashes(ws.root)
        problems = [
            f"{rel} was {'created' if rel not in start else 'deleted' if rel not in now else 'changed'}"
            for rel in sorted(set(start) | set(now))
            if start.get(rel) != now.get(rel) and not within_write_paths(rel, ws.write_paths)
        ]
        if not problems:
            return CheckResult(label, True, "no file outside write_paths changed")
        shown = "; ".join(problems[:10]) + (f"; and {len(problems) - 10} more" if len(problems) > 10 else "")
        return CheckResult(label, False, shown)
    before = {os.path.normcase(k): v for k, v in start.items()}
    problems = []
    for rel in spec.paths:
        was = before.get(os.path.normcase(rel))
        path = ws.resolve(rel)
        if path.is_dir():
            problems.append(f"{rel} is a folder")
        elif not path.is_file():
            if was is not None:
                problems.append(f"{rel} was deleted")
        elif was is None:
            problems.append(f"{rel} was created")
        elif file_sha256(path) != was:
            problems.append(f"{rel} was changed")
    if not problems:
        return CheckResult(label, True, "all listed files are as they were at the start")
    shown = "; ".join(problems[:10]) + (f"; and {len(problems) - 10} more" if len(problems) > 10 else "")
    return CheckResult(label, False, shown)


def _program_output(spec: ProgramOutput, ws: Workspace, programs: ProgramRunner | None) -> CheckResult:
    """Each case in a fresh box, until one is wrong. The program never sees what it should print, and the
    detail names only the input."""
    label = f"{spec.type} {spec.path}"
    if programs is None:
        return CheckResult(label, False, "this run may not run programs")
    if not ws.resolve(spec.path).is_file():
        return CheckResult(label, False, "file does not exist")
    for n, case in enumerate(spec.cases, 1):
        given = f" (input: {safe(case.input, 200)})" if case.input else ""
        which = f"case {n} of {len(spec.cases)}{given}"
        if programs.is_cancelled():
            return CheckResult(label, False, f"{which}: not run, because the run was cancelled")
        result = programs.run(spec.path, ws, case.input)
        if result.ended != "exit" or result.code != 0:
            said = result.stderr.strip().splitlines()[-1:]
            return CheckResult(
                label, False, f"{which}: {result.describe()}", tuple(safe(line, 500) for line in said)
            )
        actual, expected = _normalize(result.stdout), _normalize(case.output)
        if actual != expected:
            return CheckResult(label, False, f"{which}: {_first_difference(actual, expected)}")
    return CheckResult(label, True, f"it prints what it should in all {len(spec.cases)} case(s)")


def check_one(
    spec: VerifierSpec,
    ws: Workspace,
    start: Mapping[str, str] | None = None,
    programs: ProgramRunner | None = None,
) -> CheckResult:
    """Run one verifier. ``start`` is ``{path: sha256}`` of the workspace when the run began. ``programs``
    runs the agent's programs in the sandbox, if this run may do that."""
    if isinstance(spec, AgentReview):  # needs a model, so only the harness can run it; never passes here
        return CheckResult(f"{spec.type} {spec.agent}", False, "the review did not run")
    label = spec.type if isinstance(spec, FilesUnchanged) else f"{spec.type} {spec.path}"
    try:
        if isinstance(spec, FileExists):
            ok = ws.resolve(spec.path).is_file()
            return CheckResult(label, ok, "file exists" if ok else "file does not exist")
        if isinstance(spec, FileAbsent):
            ok = not ws.exists(spec.path)
            return CheckResult(label, ok, "file is absent" if ok else "file exists but must not")
        if isinstance(spec, FileContains):
            ok = spec.text in _read_text(ws, spec.path)
            return CheckResult(label, ok, "required text found" if ok else "required text not found")
        if isinstance(spec, FileEquals):
            actual = _read_text(ws, spec.path)
            expected = spec.expected
            if spec.normalize:
                actual, expected = _normalize(actual), _normalize(expected)
            if actual == expected:
                return CheckResult(label, True, "content matches exactly")
            return CheckResult(label, False, _first_difference(actual, expected))
        if isinstance(spec, FileContainsAll):
            text = _read_text(ws, spec.path)
            missing = sum(1 for t in spec.texts if t not in text)
            if missing == 0:
                return CheckResult(label, True, f"all {len(spec.texts)} required texts found")
            # How many, never which: naming them would hand the agent the expected answer.
            return CheckResult(label, False, f"{missing} of {len(spec.texts)} required texts not found")
        if isinstance(spec, FileMatches):
            job = {"kind": "regex", "pattern": spec.pattern, "text": _read_text(ws, spec.path)}
            ok = bool(_isolated(job)["passed"])
            return CheckResult(
                label, ok, "the required pattern matches" if ok else "the required pattern does not match"
            )
        if isinstance(spec, JsonMatchesSchema):
            result = _isolated(
                {
                    "kind": "json_schema",
                    "schema": spec.schema_,
                    "text": _read_text(ws, spec.path),
                    "max_schema_bytes": MAX_VERIFIER_SCHEMA_BYTES,
                }
            )
            return CheckResult(label, bool(result["passed"]), str(result["detail"]))
        if isinstance(spec, FilesUnchanged):
            return _unchanged(spec, ws, start)
        if isinstance(spec, ProgramOutput):
            return _program_output(spec, ws, programs)
    except (WorkspaceError, _CheckError, SandboxError) as exc:
        return CheckResult(label, False, str(exc))
    return CheckResult(label, False, f"unsupported verifier {spec.type!r}")


def run_verifiers(
    specs: Sequence[VerifierSpec],
    ws: Workspace,
    start: Mapping[str, str] | None = None,
    programs: ProgramRunner | None = None,
) -> list[CheckResult]:
    """Run every verifier, in the order given. Pattern and schema checks each spawn an
    isolated worker process, so those run in a bounded thread pool instead of paying
    that process-start cost one after another. Everything else stays sequential:
    cheap in-process checks gain nothing from threads, and program output runs the
    agent's code in the sandbox while agent review needs a model."""
    results: list[CheckResult | None] = [None] * len(specs)
    parallel = [i for i, spec in enumerate(specs) if isinstance(spec, FileMatches | JsonMatchesSchema)]
    if len(parallel) > 1:
        with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1, len(parallel))) as pool:
            done = pool.map(lambda i: check_one(specs[i], ws, start, programs), parallel)
            for i, result in zip(parallel, done, strict=True):
                results[i] = result
    elif parallel:
        i = parallel[0]
        results[i] = check_one(specs[i], ws, start, programs)
    for i, spec in enumerate(specs):
        if results[i] is None:
            results[i] = check_one(spec, ws, start, programs)
    return [r for r in results if r is not None]
