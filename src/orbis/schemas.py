"""JSON Schema handling that never touches the network.

Left to its defaults, jsonschema fetches a ``$ref`` that points at a web address (a deprecated fallback
that it still performs). Every validator built here gets an empty registry instead, so a reference to
anything outside the schema itself fails as unresolvable and nothing is fetched.

Used for MCP tool input schemas and for the ``json_schema`` verifier. This module imports only the
standard library, jsonschema and referencing: the verifier worker loads it by file path in a separate
process, without importing the rest of ORBIS.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from itertools import islice
from typing import Any

_MAX_COUNTED = 1000  # errors counted before giving up (a huge wrong file could have millions)
_PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")


def compile_schema(schema: Any, *, max_bytes: int, what: str = "the schema") -> Any:
    """A validator for ``schema`` (dialect from its ``$schema``, else 2020-12). Raises ValueError if the
    schema is not plain JSON, is too large, or is not a valid schema."""
    # Imported here, because loading them takes longer than most commands need, and few tasks have a schema.
    from jsonschema import Draft202012Validator
    from jsonschema.validators import validator_for
    from referencing import Registry

    offline: Registry[Any] = Registry()  # no retrieval: an unknown reference is an error, never a download
    try:
        text = json.dumps(schema, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError(f"{what} is not plain JSON data") from None
    if not isinstance(schema, dict) or len(text) > max_bytes:
        raise ValueError(f"{what} is not an object or is too large")
    try:
        cls = validator_for(schema, default=Draft202012Validator)
        cls.check_schema(schema)
        return cls(schema, registry=offline)
    except Exception as exc:
        raise ValueError(f"{what} is invalid: {str(exc).splitlines()[0][:200]}") from None


def location(path: Sequence[Any]) -> str:
    """``$.items[2].name`` style location of a value inside a JSON document."""
    out = "$"
    for part in path:
        if isinstance(part, int):
            out += f"[{part}]"
        elif _PLAIN_KEY.match(str(part)):
            out += f".{part}"
        else:
            out += f"[{json.dumps(str(part)[:40])}]"
    return out


def failures(validator: Any, instance: Any) -> tuple[int, list[str]]:
    """How many ways ``instance`` breaks the schema (counting stops at 1000), and where each one is.

    Each failure names only the location and the rule that failed, never the expected value: the
    verifier's feedback must not hand the agent the answer (``'x' is not one of [...]`` would)."""
    errors = list(islice(validator.iter_errors(instance), _MAX_COUNTED))
    errors.sort(key=lambda e: [str(p) for p in e.absolute_path])
    described: list[str] = []
    for err in errors:
        rule = f"the '{err.validator}' rule" if isinstance(err.validator, str) else "the schema"
        line = f"at {location(list(err.absolute_path))}: breaks {rule}"
        if line not in described:  # two missing keys are one place breaking one rule
            described.append(line)
    return len(described), described
