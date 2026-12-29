"""The flow on the page of ``orbis open``: a task's trace as short beats, one per event that a person can see.

The page shows each beat as it happens, and can play a finished task again. A beat only repeats what an event
of the trace says, so the page can't show a step that didn't happen. State words come from the live view's
rows, never from a model's text.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .live import Row
from .store import Event
from .trace import safe

MAX_BEATS = 400
MAX_NAMES = 6
_VERBS = {
    "read_file": "Reading",
    "write_file": "Writing",
    "run_python": "Running its program",
    "create_team": "Planning a team",
    "delegate": "Handing over a piece of work",
}
Face = Callable[[Row], tuple[str, str]]


class Flow:
    """Collects the beats. Call ``add`` after the view has taken in the same event."""

    def __init__(self, face: Face) -> None:
        self.beats: list[dict[str, Any]] = []
        self._face = face
        self._known: dict[str, tuple[str, str]] = {}
        self._changes: list[list[str]] = []  # of rows, since the last beat
        self._waiting: dict[str, list[list[str]]] = {}  # planned pieces, whose run has no id yet

    def add(self, event: Event, rows: dict[str, Row]) -> None:
        p = event.payload
        if event.type == "delegation.started" and p.get("kind") == "piece":
            planned, child = f"{event.run_id}/{p.get('piece')}", str(p.get("child_run"))
            for change in self._waiting.pop(planned, []):
                change[0] = child
            if planned in self._known:
                self._known.setdefault(child, self._known.pop(planned))
        for key, row in rows.items():
            face = self._face(row)
            if self._known.get(key) != face:
                self._known[key] = face
                change = [key, *face]
                self._changes.append(change)
                if row.planned:
                    self._waiting.setdefault(key, []).append(change)
        if (told := _told(event)) is not None:
            self.beats.append({"at": event.ts, "id": event.run_id, **told, "set": self._changes})
            self._changes = []

    def story(self, agents: list[dict[str, Any]]) -> dict[str, Any]:
        """All beats. Of a very long task only the newest; the first of them then says how things stood."""
        beats = self.beats
        for beat in beats:
            if "piece" in beat:
                beat["to"] = _asked(beat.pop("piece"), beat["id"], agents)
        skipped = max(0, len(beats) - MAX_BEATS)
        if skipped:
            before = {change[0]: change for beat in beats[:skipped] for change in beat["set"]}
            first = beats[skipped]
            beats = [{**first, "set": [*before.values(), *first["set"]]}, *beats[skipped + 1 :]]
        return {"beats": beats, "skipped": skipped}


def _asked(piece: str, asker: str, agents: list[dict[str, Any]]) -> str:
    """The agent that got the question: one whose files the asker has, or the one that planned the team."""
    by_id = {a["id"]: a for a in agents}
    me = by_id.get(asker)
    if me is None:
        return ""
    return next((n for n in me["needs"] if n in by_id and by_id[n]["piece"] == piece), me["parent"] or "")


def _names(files: Any) -> list[str]:
    return [safe(name, 80) for name in list(files)[:MAX_NAMES]] if isinstance(files, dict | list) else []


def _told(event: Event) -> dict[str, Any] | None:
    """What the page shows of an event, or None for bookkeeping."""
    p, t = event.payload, event.type
    if t == "run.started":
        return {"kind": "start", "text": "Starts", "files": _names(p.get("inputs"))}
    if t == "model.request":
        return {"kind": "think", "text": "Thinking"}
    if t == "model.response":
        words = safe(p.get("text") or "", 240)
        return {"kind": "say", "text": words} if words else None
    if t == "tool.requested":
        given = p.get("arguments")
        path = given.get("path") if isinstance(given, dict) else None
        verb = _VERBS.get(str(p.get("name")))
        said = f"{verb} {safe(path, 80)}" if verb and path else verb or f"Using {safe(p.get('name'), 40)}"
        return {"kind": "use", "text": said}
    if t == "tool.completed":
        data = p.get("data")
        path = data.get("path") if isinstance(data, dict) else None
        wrote = [safe(path, 80)] if path and p.get("name") == "write_file" else []
        return {"kind": "did", "text": safe(p.get("summary"), 160), "files": wrote}
    if t in ("tool.failed", "tool.denied"):
        why = safe(p.get("reason") or p.get("error"), 160)
        return {"kind": "trouble", "text": f"{'Refused' if t == 'tool.denied' else 'Failed'}: {why}"}
    if t == "approval.requested":
        return {"kind": "ask", "text": f"Asks you: may it use {safe(p.get('name'), 40)}?"}
    if t in ("approval.granted", "approval.denied"):
        return {"kind": "answer", "text": "You said yes" if t == "approval.granted" else "The answer was no"}
    if t == "question.asked":
        return {"kind": "question", "text": safe(p.get("question"), 240), "piece": safe(p.get("piece"), 32)}
    if t == "question.answered":
        words = safe(p.get("text") or "No answer", 240)
        return {"kind": "reply", "text": words, "piece": safe(p.get("piece"), 32)}
    if t == "team.planned":
        n = len(p.get("pieces") or [])
        return {"kind": "plan", "text": f"Plans {n} piece{'' if n == 1 else 's'} of work"}
    if t in ("delegation.started", "delegation.finished"):
        begins, who = t == "delegation.started", safe(p.get("piece") or p.get("agent"), 68)
        said = f"Gives work to {who}" if begins else f"Gets the work of {who} back"
        kind = "hand" if begins else "back"
        return {"kind": kind, "text": said, "to": str(p.get("child_run")), "files": _names(p.get("files"))}
    if t == "verification.started":
        anyway = "The agent ran out before it was done. ORBIS checks its work anyway"
        return {"kind": "check", "text": anyway if p.get("after") else "ORBIS checks the result"}
    if t == "verification.result":
        passed = [c.get("passed") is True for c in p.get("checks") or [] if isinstance(c, dict)]
        said = f"{sum(passed)} of {len(passed)} checks passed"
        return {"kind": "checked", "text": said, "passed": passed}
    if t == "run.finished":
        good = p.get("status") == "succeeded"
        said = "Done" if good else safe(p.get("status") or "ended", 40).capitalize()
        return {"kind": "end", "text": said, "good": good, "files": _names(p.get("changes"))}
    return None
