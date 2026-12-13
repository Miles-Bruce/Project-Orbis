"""Runs one verifier check in a separate, short-lived process, so a check that takes too long can be stopped.

The patterns in a ``file_matches`` verifier (and any ``pattern`` inside a ``json_schema`` verifier) are
applied to text the agent wrote. Python's regular expressions have no time limit of their own, and some
patterns take practically forever on the wrong text, so the harness runs these checks here, in a process
it kills when the time is up.

Started as ``python -I verify_worker.py``. Isolated mode means nothing next to this file or in the current
folder can be imported by accident. Reads one JSON job on stdin and writes one JSON result on stdout. It
imports only the standard library, plus jsonschema for schema checks (through ``schemas.py``, loaded by
file path so the rest of ORBIS is not imported).
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any


def _schemas() -> Any:
    spec = importlib.util.spec_from_file_location("_orbis_schemas", Path(__file__).with_name("schemas.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _no_constants(name: str) -> Any:
    raise ValueError(f"{name} is not allowed in JSON")


def _json_schema(schema: Any, text: str, max_schema_bytes: int) -> dict[str, Any]:
    try:
        instance = json.loads(text, parse_constant=_no_constants)
    except json.JSONDecodeError as exc:
        return {
            "passed": False,
            "detail": f"the file is not valid JSON (line {exc.lineno}, column {exc.colno})",
        }
    except ValueError as exc:
        return {"passed": False, "detail": f"the file is not valid JSON ({exc})"}
    except RecursionError:
        return {"passed": False, "detail": "the file is nested too deeply to check"}
    schemas = _schemas()
    validator = schemas.compile_schema(schema, max_bytes=max_schema_bytes, what="the verifier's schema")
    try:
        count, described = schemas.failures(validator, instance)
    except RecursionError:
        return {"passed": False, "detail": "the file is nested too deeply to check"}
    except Exception:  # an unresolvable reference: remote schemas are never fetched
        return {
            "passed": False,
            "detail": "the verifier's schema refers to another schema that is not included "
            "(remote schemas are never downloaded)",
        }
    if count == 0:
        return {"passed": True, "detail": "the file matches the schema"}
    shown = "; ".join(described[:3])
    more = f" (and {count - 3} more)" if count > 3 else ""
    total = f"{count}+" if count >= 1000 else str(count)
    return {"passed": False, "detail": f"the file breaks the schema in {total} place(s): {shown}{more}"}


def run_job(job: dict[str, Any]) -> dict[str, Any]:
    kind = job["kind"]
    if kind == "regex":
        return {"passed": re.search(job["pattern"], job["text"]) is not None}
    if kind == "json_schema":
        return _json_schema(job["schema"], job["text"], int(job["max_schema_bytes"]))
    raise ValueError(f"unknown job kind {kind!r}")


def main() -> int:
    try:
        result = run_job(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    except Exception as exc:  # reported by type only: a message could quote the agent's text
        result = {"error": type(exc).__name__}
    sys.stdout.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
