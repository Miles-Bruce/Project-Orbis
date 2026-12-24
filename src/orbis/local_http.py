"""A small HTTP server for programs on this computer (M6). Every request passes the same gate, in this order,
before anything it says is used:

1. ``Host`` must be this server's own, and there must be no ``Origin``: web pages can't call it, not even one
   whose own name points at 127.0.0.1 (T51).
2. The token must belong to one of the operator's callers (T52).
3. Size, time and the number of open connections are limited (T54).

A server may have pages of its own (M10, ``pages``). These files are given out without a token, because they
hold nothing private, and requests from the server's own pages are allowed too. Other pages' never are.

The address is fixed: 127.0.0.1. Python's own ``http.server`` is not made for production, which is one more
reason never to open this to a network. One request per connection; standard library only.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import socket
import socketserver
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any

from .errors import ContractError

ADDRESS = "127.0.0.1"  # never a setting: ORBIS must not be reachable from other computers
MIN_TOKEN_CHARS = 32
MAX_BODY_BYTES = 1_000_000
MAX_CONNECTIONS = 16
REQUEST_SECONDS = 15.0  # to send the whole request; working on the answer may take longer


@dataclass(frozen=True)
class Request:
    caller: str  # who the token belongs to
    method: str
    path: str
    headers: Mapping[str, str]
    body: bytes

    def header(self, name: str) -> str:
        return next((v for k, v in self.headers.items() if k.lower() == name.lower()), "")


@dataclass(frozen=True)
class Response:
    status: int
    body: Any  # JSON


@dataclass(frozen=True)
class Page:
    kind: str  # its media type
    content: bytes


# A page can load and call this server only, and no other page can show it in a frame. Even if an agent's text
# got into the page as code, the browser would not run it.
PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


Handler = Callable[[Request], Response]


class Tokens:
    """Finds the caller a token belongs to. Keeps hashes only, and takes as long for a wrong token as for a
    right one."""

    def __init__(self, tokens: Mapping[str, str]) -> None:
        self._hashes: dict[str, bytes] = {}
        for caller, token in tokens.items():
            if len(token) < MIN_TOKEN_CHARS or not token.isascii() or not token.isprintable() or " " in token:
                raise ContractError(
                    f"the token of caller {caller!r} must be at least {MIN_TOKEN_CHARS} characters, without "
                    'spaces. Make one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
                )
            digest = hashlib.sha256(token.encode()).digest()
            if digest in self._hashes.values():
                raise ContractError(f"caller {caller!r} has the same token as another caller")
            self._hashes[caller] = digest

    @classmethod
    def from_env(cls, names: Mapping[str, str]) -> Tokens:
        """``names``: caller -> environment variable."""
        missing = [f"{var} (for {caller})" for caller, var in names.items() if not os.environ.get(var)]
        if missing:
            raise ContractError(f"no token in the environment: {', '.join(missing)}")
        return cls({caller: os.environ[var] for caller, var in names.items()})

    def caller(self, authorization: str | None) -> str | None:
        scheme, _, token = (authorization or "").partition(" ")
        given = hashlib.sha256(token.strip().encode("utf-8", "replace")).digest()
        found = None
        for caller, digest in self._hashes.items():
            if hmac.compare_digest(digest, given):
                found = caller
        return found if scheme.lower() == "bearer" else None


class LocalServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = MAX_CONNECTIONS
    # On Windows, "reuse" would let another program take over the port while this one is using it.
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def __init__(
        self, port: int, tokens: Tokens, handler: Handler, pages: Mapping[str, Page] | None = None
    ) -> None:
        self.tokens = tokens
        self.pages = pages
        self.handler = handler
        self._free = threading.BoundedSemaphore(MAX_CONNECTIONS)
        try:
            super().__init__((ADDRESS, port), _Gate)
        except OSError as exc:
            raise ContractError(f"cannot listen on {ADDRESS}:{port}: {exc.strerror or exc}") from None
        self.port = int(self.server_address[1])
        self.hosts = {f"{ADDRESS}:{self.port}", f"localhost:{self.port}"}

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._free.acquire(blocking=False):  # full: hang up instead of piling up threads
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._free.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._free.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A caller that hangs up, or sends nonsense, is not worth a stack trace."""


class _Refuse(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


class _Gate(BaseHTTPRequestHandler):
    server: LocalServer
    server_version = "ORBIS"
    sys_version = ""
    timeout = REQUEST_SECONDS  # also for a caller that doesn't read its answer

    def setup(self) -> None:
        super().setup()
        # One timer for the whole request, so sending a byte now and then doesn't keep a connection open.
        self._timer = threading.Timer(REQUEST_SECONDS, self._hang_up)
        self._timer.daemon = True
        self._timer.start()

    def _hang_up(self) -> None:
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)

    def finish(self) -> None:
        self._timer.cancel()
        super().finish()

    def do_GET(self) -> None:
        self._serve()

    def do_POST(self) -> None:
        self._serve()

    def _serve(self) -> None:
        try:
            self._check_sender()
            if self.command == "GET" and (page := (self.server.pages or {}).get(self.path)) is not None:
                self._send_data(200, page.kind, page.content)
                return
            request = self._check()
            self._timer.cancel()
            response = self.server.handler(request)
        except _Refuse as exc:
            self._send(Response(exc.status, {"error": exc.message}))
            self._drain()
            return
        except Exception:  # the caller learns nothing about the inside
            response = Response(500, {"error": "internal error"})
        self._send(response)

    def _drain(self) -> None:
        """Read and drop what is left of a refused request. Closing with unread data makes the system reset
        the connection, and the caller may never see why it was refused. The request's timer still runs."""
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_WR)
            left = 2 * MAX_BODY_BYTES
            while left > 0 and (data := self.connection.recv(65536)):
                left -= len(data)

    def _one(self, name: str) -> str | None:
        """A header that may be sent once at most; two could be read differently by two programs."""
        values = self.headers.get_all(name) or []
        if len(values) > 1:
            raise _Refuse(400, f"more than one {name} header")
        return values[0] if values else None

    def _check_sender(self) -> None:
        host = (self._one("Host") or "").lower()
        origin, site = self._one("Origin"), self._one("Sec-Fetch-Site")
        ok = host in self.server.hosts
        if self.server.pages is None:
            ok = ok and origin is None
        else:  # browsers say where a request comes from, and a page can't change that
            ok = ok and origin in (None, f"http://{host}") and site in (None, "same-origin", "none")
        if not ok:
            raise _Refuse(403, "this server only answers programs on this computer, not web pages")

    def _check(self) -> Request:
        caller = self.server.tokens.caller(self._one("Authorization"))
        if caller is None:
            raise _Refuse(401, "a valid token is needed: Authorization: Bearer <token>")
        if self._one("Transfer-Encoding") is not None:
            raise _Refuse(411, "send Content-Length, not Transfer-Encoding")
        length = self._one("Content-Length") or "0"
        if not (length.isascii() and length.isdigit()):
            raise _Refuse(400, "bad Content-Length")
        if len(length) > 9 or int(length) > MAX_BODY_BYTES:
            raise _Refuse(413, f"the request is larger than {MAX_BODY_BYTES} bytes")
        body = self.rfile.read(int(length))
        if len(body) != int(length):
            raise _Refuse(400, "the request ended early")
        return Request(caller, self.command, self.path, dict(self.headers.items()), body)

    def _send(self, response: Response) -> None:
        self._send_data(response.status, "application/json", json.dumps(response.body).encode("ascii"))

    def _send_data(self, status: int, kind: str, data: bytes) -> None:
        with contextlib.suppress(OSError):  # the caller may have hung up
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in PAGE_HEADERS.items() if self.server.pages is not None else ():
                self.send_header(name, value)
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.end_headers()
            self.wfile.write(data)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """For requests the standard library itself refuses. It would repeat parts of them; this doesn't."""
        self.close_connection = True
        self._send(Response(int(code), {"error": HTTPStatus(code).phrase}))

    def log_message(self, format: str, *args: Any) -> None:
        """Nothing: a request line is the caller's text. What callers run is in the run history."""
