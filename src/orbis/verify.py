"""Verification (harness layer 6): independent checks of the agent's result.

Verifiers run in harness code with read-only access to the workspace. They never ask the agent whether it
succeeded. Failure details tell the agent *what* is wrong without revealing the expected answer.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .contracts import FileAbsent, FileContains, FileEquals, FileExists, VerifierSpec
from .errors import WorkspaceError
from .workspace import Workspace

MAX_VERIFY_BYTES = 5_000_000


@dataclass(frozen=True)
class CheckResult:
    check: str
    passed: bool
    detail: str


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


def check_one(spec: VerifierSpec, ws: Workspace) -> CheckResult:
    label = f"{spec.type} {spec.path}"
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
    except WorkspaceError as exc:
        return CheckResult(label, False, str(exc))
    return CheckResult(label, False, f"unsupported verifier {spec.type!r}")


def run_verifiers(specs: Sequence[VerifierSpec], ws: Workspace) -> list[CheckResult]:
    return [check_one(spec, ws) for spec in specs]
