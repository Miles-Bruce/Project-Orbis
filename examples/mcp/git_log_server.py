"""A small, read-only MCP server with one tool, git_log. Standard library only; it needs git on PATH.

It ships with ORBIS as an example of a read-only MCP tool. It only ever runs `git log` on the repository
given with --repo (chosen by the operator in the policy, never by the agent), with a validated revision
range and a capped number of commits.

Run by ORBIS over stdio, as declared in examples/mcp/policy.yaml. Speaks MCP 2026-07-28, and the 2025-11-25
initialize handshake for older clients.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Any

SERVER_INFO = {"name": "orbis-example-git-log", "version": "0.1.0"}
VERSIONS = ["2026-07-28", "2025-11-25"]
REVISION = r"[A-Za-z0-9_][A-Za-z0-9._/~^@{}-]{0,99}"  # never starts with '-', so never read as an option
RANGE = re.compile(rf"^{REVISION}(\.\.\.?{REVISION})?$")
MAX_COUNT = 200
ABOUT = {"capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
MAX_OUTPUT_CHARS = 100_000

GIT_LOG = {
    "name": "git_log",
    "description": (
        "List commits of the repository, newest first, one per line: short hash, date (YYYY-MM-DD), subject. "
        "Read-only."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "revision_range": {
                "type": "string",
                "description": "A revision or range, e.g. 'HEAD', 'main', 'abc123..HEAD'. Default: HEAD.",
            },
            "max_count": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_COUNT,
                "description": f"How many commits to list (1 to {MAX_COUNT}). Default: 50.",
            },
        },
        "additionalProperties": False,
    },
}


def git_log(repo: str, args: dict[str, Any]) -> dict[str, Any]:
    revision = args.get("revision_range", "HEAD")
    count = args.get("max_count", 50)
    if not isinstance(revision, str) or not RANGE.match(revision):
        return _error("revision_range must be a revision or range such as 'HEAD' or 'abc123..HEAD'")
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_COUNT:
        return _error(f"max_count must be an integer from 1 to {MAX_COUNT}")
    command = [
        "git", "-C", repo, "--no-pager", "-c", "core.fsmonitor=false", "log", "--no-color",
        "--date=short", "--format=%h %ad %s", f"--max-count={count}", "--end-of-options", revision, "--",
    ]  # fmt: skip
    try:
        done = subprocess.run(command, capture_output=True, timeout=20, check=False)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _error(f"could not run git: {exc}")
    if done.returncode != 0:
        return _error(done.stderr.decode("utf-8", "replace").strip()[:500] or "git log failed")
    text = done.stdout.decode("utf-8", "replace")[:MAX_OUTPUT_CHARS]
    return {"content": [{"type": "text", "text": text or "(no commits)"}], "isError": False}


def _error(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def main(argv: list[str]) -> None:
    repo = argv[argv.index("--repo") + 1] if "--repo" in argv else "."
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
            result = {"tools": [GIT_LOG]}
            if modern:
                result.update(ttlMs=300_000, cacheScope="private")
        elif method == "tools/call" and params.get("name") == "git_log":
            result = git_log(repo, params.get("arguments") or {})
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
