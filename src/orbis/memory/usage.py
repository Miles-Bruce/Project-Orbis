"""Which runs stored or read a memory item, worked out from the run history's trace.

``orbis memory forget`` deletes an item from ``memory.db`` only. A run that stored or read it keeps its own
copies: the recording and workspace files in ``runs/<run id>/``, and the conversation and trace in
``orbis.db``. This finds those runs so the owner can decide what to do with them; it deletes nothing.

What it can't find: copies the trace doesn't tie to the item, such as a run that saw the same text in a file,
a store that was refused or timed out, exported bundles, and backups.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# How the memory tools name an item in the trace: "<scope> <name> v<version>", and for search results
# followed by ":<start>-<end> sha256:<hash>" (see agent_tools). Scopes and names hold no spaces.
_ITEM_RE = re.compile(r"(\S+) (\S+) v(\d+)(?::\d+-\d+ sha256:[0-9a-f]+)?")


@dataclass
class RunUse:
    run_id: str
    stored: bool = False
    read: bool = False  # by memory_read, or as a memory_search result


def _dict(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("the run history is damaged")
    return value


def runs_that_used(state_dir: Path, scope: str, name: str, versions: Iterable[int]) -> list[RunUse]:
    """The runs whose trace shows them storing or reading any of these versions, oldest first.

    ``scope`` is the stored name (``private:<agent>`` or ``project:<name>``). Raises ``sqlite3.Error`` or
    ``ValueError`` if the run history can't be read. Never creates a run history.
    """
    path = Path(state_dir) / "orbis.db"
    if not path.is_file():
        return []
    wanted = set(versions)
    uses: dict[str, RunUse] = {}
    stored_as: dict[str, dict[str, str]] = {}  # per run: the scope names its agent used
    conn = sqlite3.connect(path, timeout=10)
    try:
        conn.execute("PRAGMA query_only=ON")
        rows = conn.execute(
            "SELECT run_id, type, payload FROM events WHERE type = 'memory.opened' "
            "OR (type = 'tool.completed' AND payload LIKE '%\"name\":\"memory%') ORDER BY run_id, seq"
        )
        for run_id, type_, payload_json in rows:
            payload = _dict(json.loads(payload_json))
            if type_ == "memory.opened":
                stored_as[run_id] = _dict(payload.get("stored_as") or {})
                continue
            data = _dict(payload.get("data") or {})
            op = data.get("op")
            if op not in ("store", "read", "search"):
                continue
            items = data.get("results", []) if op == "search" else [data.get("item")]
            if not isinstance(items, list):
                raise ValueError("the run history is damaged")
            for item in items:
                match = _ITEM_RE.fullmatch(str(item))
                if match is None:
                    continue
                shown = match[1]
                if (
                    stored_as.get(run_id, {}).get(shown, shown) == scope
                    and match[2] == name
                    and int(match[3]) in wanted
                ):
                    use = uses.setdefault(run_id, RunUse(run_id))
                    if op == "store":
                        use.stored = True
                    else:
                        use.read = True
    finally:
        conn.close()
    return list(uses.values())
