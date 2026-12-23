"""Project-folder mode (M2 step 6, decision O3): the agent works on a copy of a real folder.

Changes reach the real folder only through ``orbis apply``, after a person has seen ``orbis diff``:

- The folder is named in the operator policy (``project_roots``); a task refers to it by name only.
- The copy honours ``.gitignore`` (through ``git ls-files``) and always skips version-control folders,
  ORBIS's own state folder, links, files over the size limit, and files whose names suggest secrets. A copy
  over the workspace quota or the file limit is refused, never cut short.
- Writes are limited to the task's ``write_paths`` by the workspace itself.
- ``apply`` copies back only a succeeded run's changes, only inside ``write_paths``, and only if neither the
  run's workspace nor the real files changed since (T31). Otherwise it refuses and explains why.
"""

from __future__ import annotations

import difflib
import fnmatch
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .checkpoint import file_sha256
from .contracts import HarnessPolicy, TaskContract
from .errors import OrbisError, PolicyViolation
from .paths import normalize_relative_path, within_write_paths
from .redaction import show_hidden
from .workspace import Workspace, is_link_like

# Backstop only: in a git repository, .gitignore decides first. These are skipped everywhere.
SECRET_NAME_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.kdbx",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "credentials.json",
)
# Never copied: version-control folders, and tool and build folders (also inside a git repository, where
# a parent repository's .gitignore may not mention them).
VCS_FOLDERS = frozenset({".git", ".hg", ".svn"})
TOOL_FOLDERS = frozenset(
    {
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
    }
)
GIT_TIMEOUT_SECONDS = 60
MAX_DIFF_FILE_BYTES = 1_000_000
# Control characters that could drive a terminal. A carriage return is fine as part of a Windows line
# ending (\r\n); on its own it can overwrite what is already on the screen, so it is replaced too.
_TERMINAL_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r(?!\n)")
_LINES = re.compile(r"[^\n]*\n|[^\n]+\Z")


class ApplyRefused(OrbisError):
    """``orbis apply`` will not copy a run's changes back. Nothing was changed."""


# ---------------------------------------------------------------------------------------- the copy


@dataclass(frozen=True)
class ProjectFile:
    rel: str
    path: Path
    size: int


@dataclass
class ProjectListing:
    folder: Path
    listed_by: Literal["git", "folder walk"]
    files: list[ProjectFile] = field(default_factory=list)
    skipped: dict[str, list[str]] = field(default_factory=dict)

    def skip(self, reason: str, rel: str) -> None:
        self.skipped.setdefault(reason, []).append(rel)

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    def summary(self) -> dict[str, Any]:
        return {
            "path": str(self.folder),
            "listed_by": self.listed_by,
            "files": len(self.files),
            "bytes": self.total_bytes,
            "skipped": {reason: len(rels) for reason, rels in sorted(self.skipped.items())},
            "skipped_examples": {reason: sorted(rels)[:5] for reason, rels in sorted(self.skipped.items())},
        }


def project_folder(task: TaskContract, policy: HarnessPolicy) -> Path:
    """The real folder a project task starts from, checked against the policy's project_roots."""
    assert task.project is not None
    name = task.project.root
    configured = policy.project_roots.get(name)
    if configured is None:
        raise PolicyViolation(f"run rejected: the harness policy has no project root named {name!r}")
    try:
        root = Path(configured).resolve(strict=True)
    except OSError:
        raise PolicyViolation(f"run rejected: project root {name!r} ({configured}) does not exist") from None
    folder = root if task.project.folder is None else root / task.project.folder
    try:
        real = folder.resolve(strict=True)
    except OSError:
        raise PolicyViolation(f"run rejected: project folder {folder} does not exist") from None
    if not real.is_dir() or not real.is_relative_to(root):
        raise PolicyViolation(f"run rejected: {folder} is not a folder inside project root {name!r}")
    return real


def _inside_git_repository(folder: Path) -> bool:
    return any((d / ".git").exists() for d in (folder, *folder.parents))


def _git_files(folder: Path) -> list[str]:
    git = shutil.which("git")
    if git is None:
        raise PolicyViolation(
            "run rejected: the project folder is in a git repository but git was not found, so .gitignore "
            "cannot be honoured (ignored files often hold secrets)"
        )
    # GIT_* variables could point git at another repository; fsmonitor could start a program.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    cmd = [git, "-c", "core.fsmonitor=false", "-C", str(folder), "ls-files"]
    cmd += ["--cached", "--others", "--exclude-standard", "-z"]
    try:
        done = subprocess.run(  # noqa: S603 - fixed program and arguments
            cmd, capture_output=True, timeout=GIT_TIMEOUT_SECONDS, env=env, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PolicyViolation(f"run rejected: git could not list the project's files ({exc})") from None
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", errors="replace").strip().splitlines()[:1]
        raise PolicyViolation(f"run rejected: git could not list the project's files ({' '.join(detail)})")
    names = done.stdout.decode("utf-8", errors="replace").split("\0")
    return sorted({n for n in names if n})


def _walk_files(folder: Path) -> list[str]:
    """Every file under ``folder``; skipped folders appear once, as 'name/', so they can be reported."""
    found = []
    for dirpath, dirs, files in os.walk(folder, followlinks=False):
        for d in dirs:
            if d in TOOL_FOLDERS:
                found.append((Path(dirpath) / d).relative_to(folder).as_posix() + "/")
        dirs[:] = sorted(d for d in dirs if d not in VCS_FOLDERS | TOOL_FOLDERS)
        for name in files:
            found.append((Path(dirpath) / name).relative_to(folder).as_posix())
    return sorted(found)


def _looks_secret(name: str) -> bool:
    lowered = name.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern) for pattern in SECRET_NAME_PATTERNS)


def _link_on_the_way(folder: Path, rel: str) -> bool:
    current = folder
    for part in rel.split("/"):
        current = current / part
        if is_link_like(current):
            return True
    return False


def list_project(folder: Path, policy: HarnessPolicy, state_dir: Path) -> ProjectListing:
    """Decide which files of ``folder`` go into the copy, and why the others do not."""
    git = _inside_git_repository(folder)
    listing = ProjectListing(folder, "git" if git else "folder walk")
    candidates = _git_files(folder) if git else _walk_files(folder)
    state = state_dir.resolve()
    state_rel = state.relative_to(folder).as_posix() + "/" if state.is_relative_to(folder) else None
    for raw in candidates:
        if state_rel is not None and (raw + "/").startswith(state_rel):
            listing.skip("ORBIS state folder", raw)
            continue
        parts = raw.rstrip("/").split("/")
        if any(part in VCS_FOLDERS for part in parts):
            continue
        tool = next((i for i, part in enumerate(parts) if part in TOOL_FOLDERS), None)
        if tool is not None:
            prefix = "/".join(parts[: tool + 1]) + "/"
            if prefix not in listing.skipped.get("tool or build folder", []):
                listing.skip("tool or build folder", prefix)
            continue
        try:
            rel = normalize_relative_path(raw)
        except ValueError:
            listing.skip("name not allowed in a workspace", raw)
            continue
        if _looks_secret(rel.rsplit("/", 1)[-1]):
            listing.skip("name suggests a secret", rel)
            continue
        if _link_on_the_way(folder, rel):
            listing.skip("link", rel)
            continue
        path = folder / rel
        if not path.is_file():
            continue  # listed by git but deleted, or a sub-repository
        size = path.stat().st_size
        if size > policy.max_file_bytes:
            listing.skip("larger than the file size limit", rel)
            continue
        listing.files.append(ProjectFile(rel, path, size))

    if len(listing.files) > policy.project_max_files:
        raise PolicyViolation(
            f"run rejected: the project has {len(listing.files)} files to copy; the limit is "
            f"{policy.project_max_files} (project_max_files). Use project.folder to pick a smaller part"
        )
    if listing.total_bytes > policy.workspace_quota_bytes:
        raise PolicyViolation(
            f"run rejected: the project is {listing.total_bytes} bytes; the workspace quota is "
            f"{policy.workspace_quota_bytes} bytes. Use project.folder to pick a smaller part"
        )
    return listing


def copy_project(listing: ProjectListing, workspace: Workspace) -> None:
    for f in listing.files:
        workspace.copy_in(f.rel, f.path)
    if workspace.used_bytes() > workspace.quota_bytes:  # a file grew while it was being copied
        raise PolicyViolation("run rejected: the copied project is larger than the workspace quota")


def save_originals(
    start: Mapping[str, str], workspace: Workspace, write_paths: Sequence[str] | None, dest: Path
) -> None:
    """Keep the starting version of every file the agent may change, so ``orbis diff`` can show changes."""
    for rel, digest in start.items():
        if digest != "link" and within_write_paths(rel, write_paths):
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(workspace.root / rel, target)


# ----------------------------------------------------------------------------------------- changes


@dataclass(frozen=True)
class Change:
    path: str
    kind: Literal["added", "modified", "deleted"]
    before: str | None  # sha256 at the start
    after: str | None  # sha256 now


def workspace_changes(start: Mapping[str, str], now: Mapping[str, str]) -> dict[str, str | None]:
    """``{path: sha256 now, or None if deleted}`` for every file that differs from the start."""
    return {k: now.get(k) for k in sorted(set(start) | set(now)) if start.get(k) != now.get(k)}


def as_changes(start: Mapping[str, str], changed: Mapping[str, str | None]) -> list[Change]:
    out = []
    for rel, after in sorted(changed.items()):
        before = start.get(rel)
        kind: Literal["added", "modified", "deleted"] = (
            "added" if before is None else "deleted" if after is None else "modified"
        )
        out.append(Change(rel, kind, before, after))
    return out


def _safe(text: str) -> str:
    """Text from the agent, made safe to print: terminal control sequences become '?', and invisible
    characters that could make code look different from what it is are shown."""
    return show_hidden(_TERMINAL_CONTROL.sub("?", text))


def _text_of(path: Path) -> list[str] | None:
    if not path.is_file() or path.stat().st_size > MAX_DIFF_FILE_BYTES:
        return None
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return None
    # Split only at "\n": str.splitlines would also split at a lone "\r" (and other separators), turning
    # it into a line ending the diff then prints raw.
    return _LINES.findall(text)


def render_diff(changes: Sequence[Change], originals: Path, workspace: Path, *, stat_only: bool) -> str:
    marks = {"added": "A", "modified": "M", "deleted": "D"}
    lines = [f"{marks[c.kind]} {_safe(c.path)}" for c in changes]
    if not changes:
        lines = ["no changes"]
    if stat_only:
        return "\n".join(lines) + "\n"
    out = ["\n".join(lines), ""]
    for c in changes:
        before = [] if c.kind == "added" else _text_of(originals / c.path)
        after = [] if c.kind == "deleted" else _text_of(workspace / c.path)
        if before is None or after is None:
            what = (
                "the original was not kept"
                if c.kind != "added" and not (originals / c.path).exists()
                else ("binary or very large file")
            )
            out.append(f"--- {_safe(c.path)}: {c.kind} ({what}; no line-by-line view)\n")
            continue
        old_name = "/dev/null" if c.kind == "added" else f"a/{c.path}"
        new_name = "/dev/null" if c.kind == "deleted" else f"b/{c.path}"
        diff = difflib.unified_diff(before, after, fromfile=old_name, tofile=new_name)
        text = "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in diff
        )
        out.append(_safe(text))
    return "\n".join(out)


# ------------------------------------------------------------------------------------------- apply


@dataclass(frozen=True)
class ApplyPlan:
    run_id: str
    folder: Path
    workspace: Path
    changes: tuple[Change, ...]


def check_apply(
    *,
    run_id: str,
    folder: Path,
    workspace: Path,
    start: Mapping[str, str],
    recorded: Mapping[str, str | None],
    now: Mapping[str, str],
    write_paths: Sequence[str] | None,
) -> ApplyPlan:
    """Every reason not to apply, checked before anything is touched."""
    if dict(workspace_changes(start, now)) != dict(recorded):
        raise ApplyRefused(
            "the run's workspace changed after the run ended, so it no longer holds what was verified"
        )
    changes = as_changes(start, recorded)
    outside = [c.path for c in changes if not within_write_paths(c.path, write_paths)]
    if outside:
        raise ApplyRefused(f"changes outside the task's write_paths: {', '.join(outside[:10])}")
    problems = []
    for c in changes:
        target = folder / c.path
        if _link_on_the_way(folder, c.path) or not target.resolve().is_relative_to(folder):
            problems.append(f"{c.path}: the path goes through a link in your folder")
        elif c.kind == "added":
            if os.path.lexists(target):
                problems.append(
                    f"{c.path}: a file with this name is in your folder now (it was not copied, or "
                    "was created since)"
                )
        elif not target.is_file():
            problems.append(f"{c.path}: deleted from your folder since the copy")
        elif file_sha256(target) != c.before:
            problems.append(f"{c.path}: changed in your folder since the copy")
    if problems:
        shown = "; ".join(problems[:10]) + (f"; and {len(problems) - 10} more" if len(problems) > 10 else "")
        raise ApplyRefused(f"your folder changed, so applying could overwrite your own work: {shown}")
    return ApplyPlan(run_id, folder, workspace, tuple(changes))


def apply_changes(plan: ApplyPlan, done: list[str]) -> None:
    """Copy the changes into the real folder, adding each finished one to ``done`` (so a failure part-way
    still shows exactly what was changed). Each file is replaced in one step (write a temporary file next to
    it, then rename), so a crash never leaves a half-written file."""
    for c in plan.changes:
        target = plan.folder / c.path
        if c.kind == "deleted":
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".orbis-apply-")
            os.close(fd)
            try:
                shutil.copyfile(plan.workspace / c.path, tmp)
                os.replace(tmp, target)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        done.append(f"{c.kind} {c.path}")
