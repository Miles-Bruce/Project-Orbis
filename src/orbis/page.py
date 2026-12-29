"""``orbis open`` (M10): a page in the browser, on this computer only, that shows tasks and their agents.

It looks, with a database connection that refuses any change. What it can do has a function of its own each:
start a task (``kit.py``), answer the questions of the tasks it started (``desk.py``), stop a task, like
``orbis cancel``, and save a result into your folder, like ``orbis apply``.

What it shows comes from the traces, by the same rules as the live view in the terminal, so an agent's text
can't pass for a state or a result. All text goes to the page as JSON, and the page inserts it as text, never
as markup.

The browser gets a start code in the part of the address after ``#``, which is never sent anywhere. The page
trades it for the real key. The code works once: a command line, where it can be seen, is no place for a key.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import socket
import threading
import time
from collections import deque
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from typing import Any

from .contracts import HarnessPolicy
from .desk import Desk, Job
from .errors import OrbisError, RunNotFound
from .flow import Flow
from .harness import Harness
from .kit import Kit
from .live import ENDS, LiveView, Row
from .local_http import ADDRESS, LocalServer, Page, Request, Response, Tokens
from .procs import pid_alive
from .project import ApplyPlan, ApplyRefused
from .redaction import show_hidden
from .store import ACTIVE_STATUSES, Event, RunRecord, Store
from .team import PLANNER, AgentRegistry
from .team_view import load_tree, tree_problems
from .trace import safe

MAX_TASKS = 100
MAX_LOG = 200
MAX_DIFF_CHARS = 200_000
MAX_FILE_BYTES = 20_000_000
MAX_AT_ONCE = 3
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/page.css": ("page.css", "text/css; charset=utf-8"),
    "/page.js": ("page.js", "text/javascript; charset=utf-8"),
    "/flow.js": ("flow.js", "text/javascript; charset=utf-8"),
    "/start.js": ("start.js", "text/javascript; charset=utf-8"),
}
_TASK = re.compile(r"/api/tasks/([0-9A-Za-z-]{1,60})(/changes)?(?:\?seen=([0-9A-Za-z_.-]{1,300}))?")
_ANSWER = re.compile(r"/api/questions/([0-9A-Za-z_-]{1,60})")
_STOP = re.compile(r"/api/tasks/([0-9A-Za-z-]{1,60})/stop")
_SAVE = re.compile(r"/api/tasks/([0-9A-Za-z-]{1,60})/save")
_FILE = re.compile(r"/api/tasks/([0-9A-Za-z-]{1,60})/files/([0-9]{1,5})")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# The live view writes for a narrow terminal, where capitals must do what colour does here.
_WORDS = {
    **{word: word[0] + word[1:].lower() for word in ENDS.values()},
    "done": "Done",
    "cancelled": "Cancelled",
    "NEEDS YOUR YES": "Asks you",
    "NOT STARTED": "Not started",
    "checks FAILED": "Checks failed",
    "review: passed": "Review: passed",
    "review: NOT passed": "Review: not passed",
}
_GOOD = {"done", "review: passed"}
_QUIET = {"cancelled", "NOT STARTED"}


def text(value: Any, limit: int = 4000) -> str:
    """Several lines are fine here; control characters and invisible ones are not."""
    s = show_hidden(_CONTROL.sub("?", value if isinstance(value, str) else str(value or "")))
    return s if len(s) <= limit else s[: limit - 3] + "..."


class _View(LiveView):
    """The live view's own rules, with a longer log that knows when things happened."""

    def __init__(self) -> None:
        super().__init__("")
        self.log: deque[dict[str, Any]] = deque(maxlen=MAX_LOG)
        self.at = 0.0

    def update(self, event: Event) -> None:
        self.at = event.ts
        super().update(event)
        if event.type in ("approval.granted", "approval.denied"):
            self.rows[event.run_id].state = "working"

    def say(self, row: Row, text: str) -> None:
        self.log.append({"who": row.name, "text": text, "at": self.at})


def _stopped(run: RunRecord) -> bool:
    """It says it is running, but its process is gone. (Marking it is for commands that may write.)"""
    if run.status == "interrupted":
        return True
    here = run.host == socket.gethostname()
    return run.status in ACTIVE_STATUSES and here and not pid_alive(run.pid or 0)


def _state(run: RunRecord, team: Iterable[RunRecord] = ()) -> tuple[str, str]:
    """A whole task in a word, and its tone. It asks if any of its agents does."""
    if _stopped(run):
        return "Interrupted", "bad"
    if run.status in ACTIVE_STATUSES:
        asks = any(r.status == "awaiting_approval" for r in (run, *team))
        return ("Asks you", "ask") if asks else ("Working", "work")
    word = ENDS.get(run.status, run.status)
    return _WORDS.get(word, word), "good" if word in _GOOD else "quiet" if word in _QUIET else "bad"


def _documents(events: list[Event]) -> tuple[dict[str, Any], dict[str, Any]]:
    documents = events[0].payload.get("documents") if events else None
    documents = documents if isinstance(documents, dict) else {}
    found = [documents.get(name) for name in ("task", "agent")]
    task, agent = (d if isinstance(d, dict) else {} for d in found)
    return task, agent


def list_tasks(store: Store) -> list[dict[str, Any]]:
    tasks = []
    for run in store.list_tasks(MAX_TASKS):
        team = _team(store, run.run_id)[0].values() if run.status in ACTIVE_STATUSES else ()
        state, tone = _state(run, team)
        task, _ = _documents(store.events(run.run_id)[:1])
        tasks.append(
            {
                "id": run.run_id,
                "name": safe(run.task_id or "", 60),
                "objective": text(task.get("objective"), 200),
                "agent": safe((run.agent_ref or "").split("@")[0], 40),
                "state": state,
                "tone": tone,
                "started": run.created_at,
            }
        )
    return tasks


def _team(store: Store, run_id: str) -> tuple[dict[str, RunRecord], dict[str, list[Event]]]:
    """Every run of the team that exists by now, the first agent's own first."""
    runs: dict[str, RunRecord] = {}
    events: dict[str, list[Event]] = {}
    left = [run_id]
    while left:
        here = left.pop(0)
        if here in runs:  # only possible in a database that was tampered with
            continue
        try:
            runs[here] = store.get_run(here)
        except RunNotFound:
            if here == run_id:
                raise
            continue
        events[here] = store.events(here)
        left += [str(e.payload.get("child_run")) for e in events[here] if e.type == "delegation.started"]
    return runs, events


def show_task(store: Store, run_id: str, seen: str | None = None, desk: Desk | None = None) -> dict[str, Any]:
    runs, events = _team(store, run_id)
    root = runs[run_id]
    if not events[run_id]:  # its record begins in this very moment
        return {"starting": True}
    state, tone = _state(root, runs.values())
    questions = desk.questions(store, list(runs)) if desk is not None else []
    stopping = root.cancel_requested and root.status in ACTIVE_STATUSES
    parts = (len(runs), sum(len(e) for e in events.values()), state.replace(" ", "-"), int(stopping))
    version = ".".join(map(str, parts)) + "".join(f".{q['id'][:8]}" for q in questions)
    if version == seen:
        return {"version": version, "same": True}
    view, flow = _View(), Flow(_face)
    for event in sorted((e for each in events.values() for e in each), key=lambda e: e.ts):
        view.update(event)
        flow.add(event, view.rows)
    agents = [_agent(key, row, run_id, runs, events) for key, row in view.rows.items()]
    _link(agents, events)
    turns, tokens, cost = view.used()
    task, _ = _documents(events[run_id])
    ended = root.status not in ACTIVE_STATUSES
    return {
        "version": version,
        "id": run_id,
        "name": safe(root.task_id or "", 60),
        "objective": text(task.get("objective")),
        "requirements": [text(r, 1000) for r in task.get("requirements") or []][:50],
        "state": state,
        "tone": tone,
        "why": text(root.error, 600) if root.error else "",
        "started": root.created_at,
        "finished": root.finished_at,
        "now": time.time(),
        "model": safe(f"{root.provider}/{root.model}", 80),
        "used": {"turns": turns, "tokens": tokens, "cost": cost},
        "limits": {
            "turns": view.limits.get("max_steps"),
            "tokens": view.limits.get("max_tokens"),
            "cost": view.limits.get("max_cost_usd"),
        },
        "agents": agents,
        "questions": questions,
        "asked": sum(e.type == "approval.requested" for own in events.values() for e in own),
        "approved": sum(e.type == "approval.granted" for own in events.values() for e in own),
        "stopping": stopping,
        "can_stop": tone in ("work", "ask") and not stopping,
        "log": list(view.log),
        **flow.story(agents),
        # Only for a task that has ended: until then a trace has no final hash to compare with.
        "saved": next(
            (text(e.payload.get("folder"), 500) for e in events[run_id] if e.type == "run.applied"), ""
        ),
        "problems": [safe(p, 300) for p in tree_problems(store, load_tree(store, run_id))] if ended else [],
    }


def _face(row: Row) -> tuple[str, str]:
    """The state in words, and its colour."""
    word = row.state
    if row.ended:
        return _WORDS.get(word, word), "good" if word in _GOOD else "quiet" if word in _QUIET else "bad"
    tone = "ask" if word == "NEEDS YOUR YES" else "wait" if row.planned else "work"
    return _WORDS.get(word, word[:1].upper() + word[1:]), tone


def _agent(
    key: str, row: Row, root: str, runs: dict[str, RunRecord], events: dict[str, list[Event]]
) -> dict[str, Any]:
    state, tone = ("Interrupted", "bad") if key in runs and _stopped(runs[key]) else _face(row)
    own = events.get(key, [])
    task, genome = _documents(own)
    checks = next((e.payload.get("checks") for e in reversed(own) if e.type == "verification.result"), None)
    note = next((e.payload.get("note") for e in reversed(own) if e.type == "run.finished"), None)
    return {
        "id": key,
        "name": row.name,
        "piece": row.piece,
        "root": key == root,
        "state": state,
        "tone": tone,
        "turns": row.turns,
        "tokens": row.tokens,
        "note": text(note, 600),
        "job": text(task.get("objective")),
        "purpose": text(genome.get("purpose"), 1000),
        "instructions": text(genome.get("instructions")),
        "tools": [safe(t, 60) for t in genome.get("tools") or []],
        "checks": [
            {
                "passed": c.get("passed") is True,
                "what": safe(c.get("check"), 120),
                "detail": text(c.get("detail"), 600),
            }
            for c in checks or []
            if isinstance(c, dict)
        ],
        "parent": None,
        "needs": [],
        "round": 0,
        "why": "",
        "created": False,
        "talk": [],
    }


def _link(agents: list[dict[str, Any]], events: dict[str, list[Event]]) -> None:
    """Who started whom and why, and who waits for whose files."""
    by_id = {a["id"]: a for a in agents}
    for run_id, own in events.items():
        made = {str(e.payload.get("agent")): e.payload for e in own if e.type == "agent.created"}
        rounds = 0
        place: dict[Any, str] = {}  # a piece of the current round -> the agent that does it
        for e in own:
            p = e.payload
            if e.type == "team.planned":
                rounds += 1
                pieces = [x for x in p.get("pieces") or [] if isinstance(x, dict)]
                place = {x.get("id"): f"{run_id}/{x.get('id')}" for x in pieces}
                started = {
                    s.payload.get("piece"): str(s.payload.get("child_run"))
                    for s in own
                    if s.type == "delegation.started" and s.payload.get("round") == p.get("round")
                }
                place |= {piece: child for piece, child in started.items() if piece in place}
                for x in pieces:
                    agent = by_id.get(place[x.get("id")])
                    if agent is None:
                        continue
                    agent["parent"], agent["round"] = run_id, rounds
                    agent["needs"] = [place[n] for n in x.get("needs") or [] if n in place]
                    genesis = made.get(str(x.get("agent")))
                    if genesis is not None:
                        document = genesis.get("genome")
                        genome = document if isinstance(document, dict) else {}
                        agent["created"] = True
                        agent["why"] = text(genesis.get("reason"), 1000)
                        agent["purpose"] = agent["purpose"] or text(genome.get("purpose"), 1000)
                        agent["instructions"] = agent["instructions"] or text(genome.get("instructions"))
                        agent["tools"] = agent["tools"] or [safe(t, 60) for t in genome.get("tools") or []]
            elif e.type == "delegation.started":
                agent = by_id.get(str(p.get("child_run")))
                if agent is not None:
                    agent["parent"] = run_id
                    agent["why"] = agent["why"] or text(p.get("reason"), 1000)
    for agent in agents:
        _talk(agent, by_id, events.get(agent["id"], []))


def _talk(agent: dict[str, Any], by_id: dict[str, dict[str, Any]], own: list[Event]) -> None:
    """The questions one agent asked (M11), shown with it and with the one that was asked."""
    answers = {e.payload.get("call_id"): e.payload for e in own if e.type == "question.answered"}
    asked = {by_id[n]["piece"]: by_id[n] for n in agent["needs"] if n in by_id}
    if agent["parent"] in by_id:
        asked.setdefault(PLANNER, by_id[agent["parent"]])
    for e in own:
        if e.type != "question.asked":
            continue
        other, answer = asked.get(str(e.payload.get("piece"))), answers.get(e.payload.get("call_id"))
        words = {
            "question": text(e.payload.get("question"), 2000),
            "answer": "" if answer is None else text(answer.get("text"), 2000) or "(no answer)",
        }
        agent["talk"].append({"with": other["id"] if other else "", "asks": True, **words})
        if other is not None:
            other["talk"].append({"with": agent["id"], "asks": False, **words})


class PageService:
    """Answers the page. ``caller`` is "start" for the start code and "page" for the real key."""

    def __init__(self, state_dir: Path, kit: Kit | None = None) -> None:
        self.state_dir = state_dir
        self.kit = kit or Kit(state_dir, HarnessPolicy(), AgentRegistry(), state_dir)
        self._saving = threading.Lock()
        self.desk = Desk(state_dir)
        self.first_task: str | None = None  # the page opens this one at once
        self.key = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._code: str | None = None

    def new_code(self) -> Tokens:
        """A fresh start code; an older one that nobody used stops working."""
        with self._lock:
            self._code = secrets.token_urlsafe(32)
            return Tokens({"start": self._code, "page": self.key})

    @property
    def code(self) -> str | None:
        return self._code

    def __call__(self, request: Request) -> Response:
        if request.caller == "start":
            return self._enter(request)
        try:
            if request.method != "GET":
                return self._act(request)
            with Store(self.state_dir, read_only=True) as store:
                if request.path == "/api/tasks":
                    return Response(200, {"tasks": list_tasks(store)})
                if request.path == "/api/kit":
                    return Response(200, self.kit.offer())
                if request.path == "/api/models":
                    return Response(200, self.kit.models())
                if (one := _FILE.fullmatch(request.path)) is not None:
                    return self._file(store.get_run(one[1]).run_id, int(one[2]))
                if (found := _TASK.fullmatch(request.path)) is None:
                    return Response(404, {"error": "there is nothing here"})
                run_id, changes, seen = found.groups()
                if changes:
                    return Response(200, self._changes(store.get_run(run_id).run_id))
                return Response(200, show_task(store, run_id, seen, self.desk))
        except RunNotFound:
            return self._no_record(request.path.split("/")[-1].split("?")[0])

    def _no_record(self, run_id: str) -> Response:
        """A task that was started here may have no record yet, or never get one."""
        if (failure := self.desk.failure(run_id)) is not None:
            return Response(404, {"error": text(f"This task could not run: {failure}", 1000)})
        if self.desk.is_starting(run_id):
            return Response(200, {"starting": True})
        return Response(404, {"error": "there is no such task"})

    def _enter(self, request: Request) -> Response:
        if (request.method, request.path) != ("POST", "/api/enter"):
            return Response(403, {"error": "the start code is only for entering"})
        with self._lock:
            fresh, self._code = self._code is not None, None
        if not fresh:
            return Response(403, {"error": "this link was used already"})
        return Response(200, {"key": self.key, "task": self.first_task})

    def _act(self, request: Request) -> Response:
        """What changes something. A browser always names the page that a POST comes from."""
        if not request.header("Origin"):
            return Response(403, {"error": "only the page itself can do this"})
        if (stop := _STOP.fullmatch(request.path)) is not None:
            with Store(self.state_dir) as store:
                run = store.get_run(stop[1])
                return Response(200, {"stopping": store.request_cancel(run.run_id)})
        try:
            body = json.loads(request.body)
        except (ValueError, RecursionError):
            body = None
        if request.path == "/api/prepare":
            try:
                return Response(200, self.kit.prepare(body))
            except OrbisError as exc:
                return Response(400, {"error": text(exc, 2000)})
        if request.path == "/api/start":
            return self._start(body)
        if (save := _SAVE.fullmatch(request.path)) is not None:
            return self._save(save[1], body)
        if (found := _ANSWER.fullmatch(request.path)) is None:
            return Response(405, {"error": "the page can't do this"})
        yes = body.get("yes") if isinstance(body, dict) else None
        if not isinstance(yes, bool):
            return Response(400, {"error": "the answer must be yes or no"})
        with Store(self.state_dir, read_only=True) as store:
            if not self.desk.answer(store, found[1], yes):
                return Response(409, {"error": "This question is gone, so nothing was approved."})
        return Response(200, {"answered": True})

    def _start(self, body: Any) -> Response:
        draft = body.get("draft") if isinstance(body, dict) else None
        with self._saving:
            if len(self.desk.running()) >= MAX_AT_ONCE:
                return Response(409, {"error": f"{MAX_AT_ONCE} tasks are at work already. Wait for one."})
            job = self.kit.take(draft) if isinstance(draft, str) else None
            if job is None:
                return Response(409, {"error": "This was started already, or is too old. Check it again."})
            return Response(200, {"task": self.desk.start(job)})

    # ----------------------------------------------------------------------------------------- results

    def _harness(self) -> Harness:
        return Harness(state_dir=self.state_dir, policy=self.kit.policy, agents=self.kit.agents)

    def _changes(self, run_id: str) -> dict[str, Any]:
        with self._harness() as harness:
            try:
                shown: dict[str, Any] = {
                    "files": [{"kind": c.kind, "path": safe(c.path, 500)} for c in harness.changes(run_id)],
                    "diff": text(harness.diff(run_id), MAX_DIFF_CHARS),
                }
            except (OrbisError, OSError) as exc:  # a file can vanish while an agent still works
                return {"files": [], "diff": "", "error": safe(str(exc), 300)}
            try:
                plan = harness.plan_apply(run_id)
                if plan.changes:
                    shown["save"] = {"folder": str(plan.folder), "plan": _fingerprint(plan)}
            except (OrbisError, OSError) as exc:
                shown["cannot_save"] = safe(str(exc), 300)
            return shown

    def _save(self, run_id: str, body: Any) -> Response:
        """Copies exactly the changes whose fingerprint the page sends back, after all checks of ``apply``."""
        seen = body.get("plan") if isinstance(body, dict) else None
        with self._saving, self._harness() as harness:
            try:
                plan = harness.plan_apply(harness.store.get_run(run_id).run_id)
                if seen != _fingerprint(plan):
                    return Response(409, {"error": "This is not what you were shown. Look at it again."})
                done = harness.apply(plan)
            except (ApplyRefused, OSError) as exc:
                return Response(409, {"error": text(f"Nothing more was saved: {exc}", 1000)})
        return Response(200, {"saved": len(done), "folder": str(plan.folder)})

    def _file(self, run_id: str, n: int) -> Response:
        """One file that the agents wrote, by its place in the list of changes: never a path from outside."""
        with self._harness() as harness:
            workspace = (self.state_dir / "runs" / run_id / "workspace").resolve()
            try:
                changes = harness.changes(run_id)
                path = workspace / changes[n].path
                if (
                    changes[n].after is None
                    or path.is_symlink()
                    or not path.resolve().is_relative_to(workspace)
                ):
                    raise IndexError
                if path.stat().st_size > MAX_FILE_BYTES:
                    return Response(413, {"error": f"This file is too large to save from here: {path}"})
                data = path.read_bytes()
            except (IndexError, OSError, OrbisError):
                return Response(404, {"error": "there is no such file"})
        return Response(200, {"name": path.name, "base64": base64.b64encode(data).decode("ascii")})


def _fingerprint(plan: ApplyPlan) -> str:
    what = [str(plan.folder), *([c.path, c.kind, c.before, c.after] for c in plan.changes)]
    return hashlib.sha256(json.dumps(what).encode()).hexdigest()


class PageServer:
    """The page's server, running beside the terminal that started it."""

    def __init__(self, state_dir: Path, port: int = 0, kit: Kit | None = None) -> None:
        folder = resources.files(__package__) / "page_files"
        pages = {path: Page(kind, (folder / name).read_bytes()) for path, (name, kind) in FILES.items()}
        self.service = PageService(state_dir, kit)
        self.http = LocalServer(port, self.service.new_code(), self.service, pages)
        self._thread = threading.Thread(target=self.http.serve_forever, daemon=True, name="orbis-page")

    def __enter__(self) -> PageServer:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.http.shutdown()
        self.http.server_close()

    def start(self, job: Job) -> str:
        """Run a task beside the page, which then asks its questions there."""
        run_id = self.service.desk.start(job)
        self.service.first_task = run_id
        return run_id

    def link(self, *, fresh: bool = False) -> str:
        """The address for the browser. It works once; ``fresh`` makes another."""
        if fresh:
            self.http.tokens = self.service.new_code()
        return f"http://{ADDRESS}:{self.http.port}/#{self.service.code}"
