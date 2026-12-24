"""What ``orbis open`` runs itself (M10 step 2): tasks in the background, and the questions they ask.

A question stays here until someone answers it on the page. Each has a random name of its own, so a button
can only ever answer the question it was drawn for, and only once. The rules of ``approvals.py`` still hold:
no answer in time means no, and the harness decides what is asked. Tasks that run elsewhere, for example in a
terminal, ask there and never here.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .approvals import ApprovalDecision, ApprovalRequest
from .contracts import AgentGenome, HarnessPolicy, TaskContract
from .errors import OrbisError
from .harness import Harness
from .models import ModelAdapter
from .store import Store, new_run_id
from .team import AgentRegistry


@dataclass(frozen=True)
class Job:
    """Everything one task needs, loaded and checked before it starts."""

    task: TaskContract
    agent: AgentGenome
    policy: HarnessPolicy
    agents: AgentRegistry
    adapter: Callable[[], ModelAdapter] | None = None  # instead of the agent's own model


@dataclass
class _Question:
    id: str
    request: ApprovalRequest
    until: float
    answered: threading.Event = field(default_factory=threading.Event)
    yes: bool = False


class Desk:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self._lock = threading.Lock()
        self._questions: dict[str, _Question] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._failed: dict[str, str] = {}

    # ------------------------------------------------------------------------------------------- tasks

    def start(self, job: Job) -> str:
        run_id = new_run_id()
        thread = threading.Thread(target=self._run, args=(run_id, job), daemon=True, name=f"orbis-{run_id}")
        with self._lock:
            self._threads[run_id] = thread
        thread.start()
        return run_id

    def _run(self, run_id: str, job: Job) -> None:
        try:  # a harness of its own: its database connection stays in this thread
            with Harness(state_dir=self.state_dir, policy=job.policy, agents=job.agents) as harness:
                adapter = job.adapter() if job.adapter is not None else None
                harness.run(
                    job.task,
                    job.agent,
                    adapter=adapter,
                    run_id=run_id,
                    approver=self.ask,
                    origin={"via": "orbis open"},
                )
        except OrbisError as exc:
            self._failed[run_id] = str(exc)
        except Exception as exc:  # nobody reads this thread's errors otherwise
            self._failed[run_id] = f"unexpected {type(exc).__name__}: {exc}"

    def failure(self, run_id: str) -> str | None:
        """Why a task ended without a record of its own, for example because a key is missing."""
        return self._failed.get(run_id)

    def is_starting(self, run_id: str) -> bool:
        thread = self._threads.get(run_id)
        return thread is not None and thread.is_alive()

    def running(self) -> list[str]:
        return [run_id for run_id, thread in list(self._threads.items()) if thread.is_alive()]

    def stop_all(self) -> None:
        with Store(self.state_dir) as store:
            for run_id in self.running():
                store.request_cancel(run_id)

    # --------------------------------------------------------------------------------------- questions

    def ask(self, request: ApprovalRequest) -> ApprovalDecision:
        """The approver of the tasks started here. Called in a thread of its own, and waits there."""
        question = _Question(secrets.token_urlsafe(16), request, time.time() + request.timeout_seconds)
        with self._lock:
            self._questions[question.id] = question
        in_time = question.answered.wait(request.timeout_seconds)
        with self._lock:
            self._questions.pop(question.id, None)
        if not in_time:
            return ApprovalDecision(False, "no answer in time")
        where = "approved on the page" if question.yes else "denied on the page"
        return ApprovalDecision(question.yes, where)

    def questions(self, store: Store, runs: list[str]) -> list[dict[str, Any]]:
        """The open questions of these runs, complete: a person must be able to read all of it."""
        with self._lock:
            waiting = [q for q in self._questions.values() if q.request.run_id in runs]
        return [_shown(q) for q in waiting if self._is_open(q, store)]

    def answer(self, store: Store, question_id: str, yes: bool) -> bool:
        """False if the question is gone: answered, too late, or its task was stopped."""
        with self._lock:
            question = self._questions.get(question_id)
            if question is None or not self._is_open(question, store):
                return False
            del self._questions[question_id]
            question.yes = yes
            question.answered.set()
            return True

    @staticmethod
    def _is_open(question: _Question, store: Store) -> bool:
        # A stopped task doesn't tell its approver, so the run itself is asked.
        waiting = store.get_run(question.request.run_id).status == "awaiting_approval"
        return waiting and time.time() < question.until


def _shown(question: _Question) -> dict[str, Any]:
    r = question.request
    return {
        "id": question.id,
        "run": r.run_id,
        "agent": r.agent,
        "tool": r.tool,
        "source": r.source,
        "risk": r.risk,
        "arguments": r.arguments,
        "details": list(r.details),
        "until": question.until,
    }
