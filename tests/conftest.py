from __future__ import annotations

import http.server
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from orbis.contracts import AgentGenome, TaskContract, parse_document

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = REPO_ROOT / "examples"


def make_task(**overrides: Any) -> TaskContract:
    data: dict[str, Any] = {
        "orbis_task": "1",
        "task_id": "test-task",
        "objective": "Write out.txt containing hello.",
        "deliverables": ["out.txt"],
        "allowed_tools": ["read_file", "write_file"],
        "limits": {"max_steps": 5, "max_tool_calls": 5, "max_cost_usd": 0.10},
        "verification": [{"type": "file_equals", "path": "out.txt", "expected": "hello"}],
    }
    data.update(overrides)
    doc = parse_document(data)
    assert isinstance(doc, TaskContract)
    return doc


def make_genome(**overrides: Any) -> AgentGenome:
    data: dict[str, Any] = {
        "orbis_genome": "1",
        "name": "test-agent",
        "version": "0.1.0",
        "purpose": "Writes files for tests.",
        "model": {"provider": "scripted", "model": "scripted"},
        "tools": ["read_file", "write_file"],
    }
    data.update(overrides)
    doc = parse_document(data)
    assert isinstance(doc, AgentGenome)
    return doc


@pytest.fixture
def task() -> TaskContract:
    return make_task()


@pytest.fixture
def genome() -> AgentGenome:
    return make_genome()


class SchemaServer:
    """A web server on this computer only, standing in for a remote schema. ``hits`` lists every request
    it received, so a test can prove that nothing was fetched."""

    def __init__(self) -> None:
        self.hits: list[str] = []
        hits = self.hits

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                hits.append(self.path)
                body = b'{"type": "string"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/schema.json"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def schema_server() -> Iterator[SchemaServer]:
    server = SchemaServer()
    yield server
    server.server.shutdown()
    server.server.server_close()
