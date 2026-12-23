"""Evidence bundles (M2 step 7): ``orbis export`` packages one run so someone else can check it, and
``orbis verify-bundle`` checks a bundle offline, without the original database.

A bundle proves that it is internally consistent: every file matches the manifest, the trace's hash chain
is unbroken and ends at the recorded final hash, the task, agent and policy files are the ones the trace
recorded, and every summary file is exactly what the trace says. It cannot prove on its own that it is the
*original* run: someone could rebuild a whole consistent bundle. For that, compare its final hash with one
kept somewhere else (ORBIS prints it at the end of every run).
"""

from __future__ import annotations

import json
import lzma
import shutil
import tempfile
import zipfile
import zlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from . import __version__
from .checkpoint import file_sha256
from .contracts import hash_document
from .errors import OrbisError
from .paths import normalize_relative_path
from .redaction import Redactor
from .store import GENESIS_HASH, Event, _canonical, event_hash
from .trace import to_jsonl

BUNDLE_FORMAT = 1
DOCUMENTS = {"task": "task.yaml", "agent": "agent.yaml", "policy": "policy.yaml"}
DERIVED = ("plan.json", "verification.json", "environment.json", "workspace-manifest.json")
MAX_UNZIPPED_BYTES = 2_000_000_000  # a bundle that unpacks to more than this is refused
UNFINISHED = frozenset({"created", "running", "verifying"})

README = """ORBIS evidence bundle for run {run_id}

What this is
  Everything needed to check what happened in one ORBIS run: the exact task, agent and policy files,
  every event of the run (its trace), what the verifiers found, and the hashes of the files it produced.

How to check it
  orbis verify-bundle <this folder or zip>
  This works offline and does not need the original computer. It checks that every file matches
  manifest.json, that the trace's hash chain is unbroken, that the task, agent and policy files are the
  ones the trace recorded, and that every summary file agrees with the trace.

What it cannot prove by itself
  That this is the original run: someone could rebuild a whole consistent bundle. Compare the final
  hash below with one you kept elsewhere (ORBIS prints it at the end of every run).

  Final trace hash: {final_hash}

Privacy
  The trace holds the prompts, the model's replies and the file contents the run saw. Values of secret
  variables listed in the policy, and common API key shapes, were removed before storage; nothing else
  was. The policy may contain folder paths from the computer that ran it. Read it before sharing.

Files
  manifest.json            format version, run ID, final hash, and the SHA-256 of every other file
  task.yaml, agent.yaml, policy.yaml   the exact documents the run used
  trace.jsonl              every event, with its hash chain
  plan.json                tools, limits and prices the run was given
  verification.json        each verification attempt and what every check found
  environment.json         ORBIS and Python versions, operating system, and the models that answered
  workspace-manifest.json  hashes of the files at the start, what changed, and the final files
  workspace/               the final files themselves (only with --include-files)
  changes.diff             what the run changed, line by line (runs that started from a project folder)
  recording.jsonl          the run's model traffic, to replay it for free (only if it was recorded)
"""


class BundleError(OrbisError):
    """A bundle could not be written or read. Nothing was changed."""


def sha256_file(path: Path) -> str:
    return file_sha256(path)


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _first(events: list[Event], type_: str) -> Event | None:
    return next((e for e in events if e.type == type_), None)


def derived_files(events: list[Event]) -> dict[str, Any]:
    """The summary files, computed from the trace alone (export writes them; verify recomputes them)."""
    created = _first(events, "run.created")
    started = _first(events, "run.started")
    finished = _first(events, "run.finished")
    c = created.payload if created else {}
    s = started.payload if started else {}
    f = finished.payload if finished else {}

    plan = (
        {k: s.get(k) for k in ("tools", "limits", "autonomy", "notes", "price_per_mtok")}
        if started
        else {"note": "the run never started (it was rejected or stopped before its first step)"}
    )
    verification = {
        "attempts": [e.payload for e in events if e.type == "verification.result"],
        "final_status": f.get("status"),
    }
    environment = {
        "orbis_version": c.get("orbis_version"),
        "recorded_at_run": c.get("environment"),
        "provider": c.get("provider"),
        "model": c.get("model"),
        "models_that_answered": f.get("models_used"),
    }
    start = s.get("start_files")
    changes = f.get("changes")
    final: dict[str, str] | None = None
    if isinstance(start, dict) and isinstance(changes, dict):
        final = dict(start)
        for rel, digest in changes.items():
            if digest is None:
                final.pop(rel, None)
            else:
                final[rel] = digest
    workspace = {
        "start": start,
        "changes": changes,
        "final": final,
        "note": None
        if final is not None
        else "the trace does not record the run's final files (it did not finish, or it was made by an "
        "older ORBIS)",
    }
    return {
        "plan.json": plan,
        "verification.json": verification,
        "environment.json": environment,
        "workspace-manifest.json": workspace,
    }


# ------------------------------------------------------------------------------------------- export


def export_bundle(
    *,
    events: list[Event],
    status: str,
    final_hash: str,
    out: Path,
    workspace: Path | None,
    recording: Path | None,
    diff_text: str | None,
    include_files: bool,
    as_zip: bool,
    redactor: Redactor | None = None,
) -> Path:
    """Write a bundle for one run. ``out`` is a new folder (or, with ``as_zip``, a new .zip file).

    The trace, documents and recording were redacted when they were stored. The diff is redacted here. The
    final files (``include_files``) can't be redacted without breaking their recorded hashes, so a bundle
    that would include a file holding a secret or a key shape is refused instead.
    """
    redactor = redactor or Redactor()
    if not events or events[0].type != "run.created":
        raise BundleError("the run's trace does not start with run.created")
    run_id = events[0].run_id
    if status in UNFINISHED:
        raise BundleError(f"run {run_id} is still {status}; export it when it has finished")
    target = out.with_suffix(".zip") if as_zip and out.suffix != ".zip" else out
    if target.exists():
        raise BundleError(f"{target} already exists; choose another --out")
    documents = events[0].payload.get("documents")
    if not isinstance(documents, dict) or set(documents) != set(DOCUMENTS):
        raise BundleError("the trace does not hold the run's task, agent and policy documents")
    derived = derived_files(events)
    final = derived["workspace-manifest.json"]["final"]
    if include_files and final is None:
        raise BundleError("this run's final files are not recorded in its trace, so they cannot be included")

    staging = Path(tempfile.mkdtemp(prefix="orbis-bundle-"))
    try:
        folder = staging / "bundle"
        folder.mkdir()
        for kind, name in DOCUMENTS.items():
            text = yaml.safe_dump(documents[kind], sort_keys=False, allow_unicode=True)
            (folder / name).write_text(text, encoding="utf-8", newline="\n")
        (folder / "trace.jsonl").write_text(to_jsonl(events), encoding="utf-8", newline="\n")
        for name, data in derived.items():
            (folder / name).write_text(_json(data), encoding="utf-8", newline="\n")
        if diff_text is not None:
            (folder / "changes.diff").write_text(redactor.text(diff_text), encoding="utf-8", newline="\n")
        if recording is not None and recording.is_file():
            shutil.copyfile(recording, folder / "recording.jsonl")
        if include_files and final:
            assert workspace is not None
            for rel, digest in sorted(final.items()):
                if digest == "link":
                    continue
                source = workspace / rel
                if not source.is_file() or file_sha256(source) != digest:
                    raise BundleError(
                        f"{rel} in the run's workspace is not the file the run finished with; "
                        "export without --include-files"
                    )
                found = redactor.found(source.read_bytes().decode("utf-8", errors="replace"))
                if found:
                    raise BundleError(
                        f"{rel} contains {', '.join(found)}, and final files can't be redacted without "
                        "breaking their hashes; export without --include-files"
                    )
                dest = folder / "workspace" / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
        (folder / "README.txt").write_text(
            README.format(run_id=run_id, final_hash=final_hash), encoding="utf-8", newline="\n"
        )
        files = {
            p.relative_to(folder).as_posix(): sha256_file(p) for p in sorted(folder.rglob("*")) if p.is_file()
        }
        manifest = {
            "bundle_format": BUNDLE_FORMAT,
            "exported_with_orbis": __version__,
            "run_id": run_id,
            "status": status,
            "events": len(events),
            "final_hash": final_hash,
            "files": files,
        }
        (folder / "manifest.json").write_text(_json(manifest), encoding="utf-8", newline="\n")

        target.parent.mkdir(parents=True, exist_ok=True)
        if as_zip:
            with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as zf:
                for p in sorted(folder.rglob("*")):
                    if p.is_file():
                        zf.write(p, p.relative_to(folder).as_posix())
        else:
            shutil.copytree(folder, target)
        return target
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# ------------------------------------------------------------------------------------------- verify


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class BundleReport:
    run_id: str | None
    final_hash: str | None
    checks: tuple[Check, ...]

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)


def _unpack(path: Path, root: Path) -> None:
    with zipfile.ZipFile(path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if sum(i.file_size for i in infos) > MAX_UNZIPPED_BYTES:
            raise BundleError("the zip would unpack to more than 2 GB; refused")
        for info in infos:
            try:
                rel = normalize_relative_path(info.filename)
            except ValueError as exc:
                raise BundleError(f"the zip contains an unsafe name {info.filename!r}: {exc}") from None
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as fh:
                shutil.copyfileobj(src, fh)


@contextmanager
def _opened(path: Path) -> Iterator[Path]:
    """A bundle folder, or a zip unpacked safely into a temporary folder."""
    if path.is_dir():
        yield path
        return
    if not zipfile.is_zipfile(path):
        raise BundleError(f"{path} is neither a bundle folder nor a zip file")
    with tempfile.TemporaryDirectory(prefix="orbis-verify-") as tmp:
        root = Path(tmp)
        try:
            _unpack(path, root)
        except (
            zipfile.BadZipFile,
            zlib.error,
            lzma.LZMAError,
            EOFError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            # RuntimeError: a password is needed, or (NotImplementedError) an unknown compression method.
            raise BundleError(f"the zip is damaged or can't be read: {exc}") from None
        yield root


def _read_events(path: Path) -> list[Event]:
    events = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line:
            continue
        d = json.loads(line)
        events.append(
            Event(
                d["run_id"], d["seq"], d["ts"], d["type"], d["actor"], d["payload"], d["prev_hash"], d["hash"]
            )
        )
    return events


def _chain(events: list[Event], final_hash: str) -> Check:
    prev = GENESIS_HASH
    run_id = events[0].run_id if events else None
    for expected, e in enumerate(events, start=1):
        if e.run_id != run_id:
            return Check("trace chain", False, f"event {e.seq} belongs to another run")
        if e.seq != expected:
            return Check("trace chain", False, f"event {expected} is missing")
        if e.prev_hash != prev:
            return Check("trace chain", False, f"event {e.seq}: link to the previous event is broken")
        digest = event_hash(prev, e.run_id, e.seq, e.ts, e.type, e.actor, _canonical(e.payload))
        if digest != e.hash:
            return Check("trace chain", False, f"event {e.seq} was modified")
        prev = digest
    if prev != final_hash:
        return Check("trace chain", False, "the chain does not end at the final hash in manifest.json")
    return Check("trace chain", True, f"{len(events)} events, unbroken, ending at the final hash")


def verify_bundle(path: Path) -> BundleReport:
    with _opened(path) as root:
        try:
            return _verify(root)
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            # A bundle comes from someone else: a trace or manifest can hold anything, in any shape.
            what = f"the bundle's files are not in the form ORBIS writes ({type(exc).__name__}: {exc})"
            return BundleReport(None, None, (Check("content", False, what),))


def _verify(root: Path) -> BundleReport:
    checks: list[Check] = []
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        files: Mapping[str, str] = manifest["files"]
        final_hash = str(manifest["final_hash"])
        run_id = str(manifest["run_id"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return BundleReport(None, None, (Check("manifest", False, f"manifest.json is unreadable ({exc})"),))
    if manifest.get("bundle_format") != BUNDLE_FORMAT:
        return BundleReport(
            run_id,
            final_hash,
            (Check("manifest", False, f"unknown bundle format {manifest.get('bundle_format')}"),),
        )
    checks.append(Check("manifest", True, f"bundle format {BUNDLE_FORMAT}, run {run_id}"))

    present = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} - {"manifest.json"}
    wrong = sorted(n for n in files if n not in present or sha256_file(root / n) != files[n])
    extra = sorted(present - set(files))
    problems = [f"{n} differs from the manifest or is missing" for n in wrong]
    problems += [f"{n} is not in the manifest" for n in extra]
    checks.append(
        Check("files", not problems, "; ".join(problems[:10]) or f"all {len(files)} files match the manifest")
    )

    try:
        events = _read_events(root / "trace.jsonl")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        checks.append(Check("trace chain", False, f"trace.jsonl is unreadable ({exc})"))
        return BundleReport(run_id, final_hash, tuple(checks))
    chain = _chain(events, final_hash)
    if chain.ok and (events[0].run_id != run_id or len(events) != manifest.get("events")):
        chain = Check(
            "trace chain", False, "the trace is for another run, or has a different number of events"
        )
    checks.append(chain)

    created = events[0].payload if events and events[0].type == "run.created" else {}
    hashes = created.get("document_hashes") or {}
    stored = created.get("documents") or {}
    bad = []
    for kind, name in DOCUMENTS.items():
        try:
            data = yaml.safe_load((root / name).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            bad.append(f"{name} is unreadable")
            continue
        if hash_document(data) != hashes.get(kind) or data != stored.get(kind):
            bad.append(f"{name} is not the document the run recorded")
    checks.append(
        Check("documents", not bad, "; ".join(bad) or "task, agent and policy match the hashes in the trace")
    )

    mismatched = []
    for name, data in derived_files(events).items():
        try:
            if json.loads((root / name).read_text(encoding="utf-8")) != data:
                mismatched.append(name)
        except (OSError, ValueError):
            mismatched.append(name)
    checks.append(
        Check(
            "summaries",
            not mismatched,
            f"{', '.join(mismatched)} disagree with the trace"
            if mismatched
            else "all summaries agree with the trace",
        )
    )

    final = derived_files(events)["workspace-manifest.json"]["final"] or {}
    included = sorted(n[len("workspace/") :] for n in files if n.startswith("workspace/"))
    if included:
        off = [rel for rel in included if final.get(rel) != files[f"workspace/{rel}"]]
        missing = [rel for rel, d in final.items() if d != "link" and rel not in included]
        detail = "; ".join([f"{r} is not the file the run finished with" for r in off][:10])
        detail = detail or ("; ".join(f"{r} is missing" for r in missing[:10]))
        checks.append(
            Check(
                "workspace files",
                not (off or missing),
                detail or f"{len(included)} file(s) match the run's final hashes",
            )
        )
    return BundleReport(run_id, final_hash, tuple(checks))
