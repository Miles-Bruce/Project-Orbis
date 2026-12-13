"""A tiny MCP server with one tool that CHANGES something: add_note appends a line to a notes file.
Standard library only. It exists so you can try ORBIS's approval prompt safely.

The notes file is chosen by the operator with --file (see policy.yaml), never by the agent. The text is one
line of at most 200 characters. Speaks MCP 2026-07-28 and the 2025-11-25 handshake for older clients.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SERVER_INFO = {"name": "orbis-example-notes", "version": "0.1.0"}
VERSIONS = ["2026-07-28", "2025-11-25"]
ABOUT = {"capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}

ADD_NOTE = {
    "name": "add_note",
    "description": "Append one line of text to the notes file. This changes a file on disk.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": 200, "pattern": "^[^\\r\\n]*$"},
        },
        "required": ["text"],
        "additionalProperties": False,
    },
}


def add_note(notes: Path, args: dict[str, Any]) -> dict[str, Any]:
    text = args.get("text")
    if not isinstance(text, str) or not 0 < len(text) <= 200 or "\n" in text or "\r" in text:
        return {
            "content": [{"type": "text", "text": "text must be one line of 1 to 200 characters"}],
            "isError": True,
        }
    notes.parent.mkdir(parents=True, exist_ok=True)
    with notes.open("a", encoding="utf-8") as f:
        f.write(text + "\n")
    return {"content": [{"type": "text", "text": f"Added a note to {notes.name}."}], "isError": False}


def main(argv: list[str]) -> None:
    notes = Path(argv[argv.index("--file") + 1] if "--file" in argv else "notes.txt")
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        rid, method = message.get("id"), message.get("method")
        if rid is None:
            continue  # notifications need no answer
        params = message.get("params") or {}
        modern = "io.modelcontextprotocol/protocolVersion" in (params.get("_meta") or {})
        result: dict[str, Any] | None = None
        error: dict[str, Any] | None = None
        if method == "server/discover":
            result = {"supportedVersions": VERSIONS, **ABOUT}
        elif method == "initialize":
            result = {"protocolVersion": VERSIONS[1], **ABOUT}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [ADD_NOTE]}
            if modern:
                result.update(ttlMs=300_000, cacheScope="private")
        elif method == "tools/call" and params.get("name") == "add_note":
            result = add_note(notes, params.get("arguments") or {})
        elif method == "tools/call":
            error = {"code": -32602, "message": "Unknown tool"}
        else:
            error = {"code": -32601, "message": "Method not found"}
        if result is not None and modern and method in ("tools/list", "tools/call"):
            result["resultType"] = "complete"
        reply = {"jsonrpc": "2.0", "id": rid, **({"result": result} if error is None else {"error": error})}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
