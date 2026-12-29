"""The ORBIS harness: runs one agent on one task under enforced limits (harness layer 4).

Lifecycle: created -> running <-> verifying -> succeeded | failed | budget_exceeded | timed_out |
cancelled, or rejected before starting, or interrupted if the process dies (detected on next start).

Only the verifiers can move a run to ``succeeded``. The agent saying it is done only starts verification.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import platform
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from . import __version__
from .approvals import ApprovalDecision, ApprovalRequest, Approver
from .bundle import BundleError, export_bundle
from .checkpoint import (
    CHECKPOINT_FORMAT,
    changed_files,
    file_sha256,
    message_from_json,
    message_to_json,
    result_from_json,
    result_to_json,
    same_path,
    workspace_hashes,
)
from .context import (
    build_system_prompt,
    build_task_message,
    nearly_out,
    verification_feedback,
    wrap_tool_output,
)
from .contracts import (
    AgentGenome,
    AgentReview,
    HarnessPolicy,
    ResolvedLimits,
    TaskContract,
    document_data,
    hash_document,
    load_policy,
)
from .delegation import (
    DelegateTool,
    Interrupted,
    Refused,
    Tree,
    child_entry,
    outcome_of,
    rebuild_tree,
    run_delegate,
    settle_child,
    settle_reviews,
    with_delegate,
)
from .errors import (
    ContractError,
    McpError,
    ModelError,
    OrbisError,
    PolicyViolation,
    ReplayDiverged,
    ResumeRefused,
    ToolInputError,
    WorkspaceError,
)
from .genesis import CreateTeamTool, TeamOrder, prepare_team, run_team, settle_team, with_create_team
from .genesis import describe as describe_team
from .governance import RunPlan, authorize, resolve_plan
from .mcp import McpBackend, McpReplay, McpSessions, McpTool, with_mcp_tools
from .memory.agent_tools import MemoryBackend, MemoryLive, MemoryReplay, with_memory_tools
from .models import (
    ModelAdapter,
    ModelRequest,
    ModelResponse,
    ModelTimeout,
    ToolCall,
    ToolResult,
    ToolResultsMessage,
    ToolSpec,
    UserMessage,
    create_adapter,
)
from .models.base import AssistantMessage, Message
from .models.recording import RecordingAdapter, ReplayAdapter
from .pricing import ModelUsage, attempt_rates, estimate_cost, lookup_price, reply_caps
from .programs import (
    RUN_PYTHON,
    FromRecording,
    InTheBox,
    ProgramRunner,
    needs_sandbox,
    with_run_python,
)
from .project import (
    ApplyPlan,
    ApplyRefused,
    Change,
    apply_changes,
    as_changes,
    check_apply,
    copy_project,
    list_project,
    project_folder,
    render_diff,
    save_originals,
    workspace_changes,
)
from .questions import AskTeammateTool, Teammate, ask, with_questions
from .redaction import Redactor, valid_unicode
from .review import label, run_review
from .sandbox import SandboxError
from .store import Checkpoint, Event, RunRecord, Store, new_run_id
from .team import CREATE_TEAM, AgentRegistry, Lineage
from .tools import Tool, ToolContext, ToolRegistry, ToolTimeout, call_with_timeout, default_registry
from .trace import safe
from .verify import CheckResult, run_verifiers
from .workspace import Workspace

EventCallback = Callable[[Event], None]
PREVIEW_CHARS = 2000
TOOL_TIMEOUT_GRACE_SECONDS = 2.0  # extra wait for tools that enforce (and record) their own timeout
APPROVAL_POLL_SECONDS = 0.25
# A timeout given the run's remaining time can end a few milliseconds before the deadline: on Windows with
# Python 3.11 and 3.12, time.monotonic() only moves every ~16 ms. Within this margin it counts as the run
# running out of time, not as the model or tool being slow.
CLOCK_SLACK_SECONDS = 0.05

# Pre-call budget estimates (see _Run.reply_limit). Deliberately pessimistic: a request is assumed to
# cost at least one token per UTF-8 byte (byte-level tokenizers never produce more), plus overhead.
REQUEST_OVERHEAD_TOKENS = 1_000  # provider-side framing: tool-use instructions, role markers
MESSAGE_OVERHEAD_TOKENS = 20
MIN_REPLY_TOKENS = 1_024  # below this a model call is not worth making; the run stops instead

EXIT_CODES = {
    "succeeded": 0,
    "failed": 1,
    "rejected": 2,
    "budget_exceeded": 3,
    "timed_out": 4,
    "interrupted": 5,
    "cancelled": 130,
}


def default_state_dir() -> Path:
    return Path(os.environ.get("ORBIS_STATE_DIR") or Path.cwd() / ".orbis")


def _utf8(text: str) -> int:
    return len(text.encode("utf-8"))


def tokens_of(text: str) -> int:
    """Upper estimate for a message with this text."""
    return _utf8(text) + MESSAGE_OVERHEAD_TOKENS


def _message_bytes(message: Message) -> int:
    if isinstance(message, UserMessage):
        return _utf8(message.text)
    if isinstance(message, ToolResultsMessage):
        return sum(_utf8(r.content) + _utf8(r.call_id) for r in message.results) + _utf8(message.note)
    return _utf8(message.text) + sum(
        _utf8(json.dumps(c.arguments, ensure_ascii=False)) for c in message.tool_calls
    )


def _preview(value: Any, limit: int = PREVIEW_CHARS) -> Any:
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"...[{len(value)} chars total]"
    if isinstance(value, dict):
        return {str(k): _preview(v, limit) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_preview(v, limit) for v in value]
    return value


@dataclass
class RunResult:
    run_id: str
    status: str
    reason: str
    steps: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_conservative: bool
    checks: list[CheckResult]
    final_hash: str
    workspace: Path
    _store: Store = field(repr=False)
    recording: Path | None = None  # set when the run was recorded (record=True)
    children: list[dict[str, Any]] = field(default_factory=list)  # what each child run used (included above)
    note: str = ""  # how a run that succeeded ended, if the agent did not finish by itself

    @property
    def succeeded(self) -> bool:
        return self.status == "succeeded"

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def exit_code(self) -> int:
        return EXIT_CODES.get(self.status, 1)

    def events(self) -> list[Event]:
        return self._store.events(self.run_id)


class Harness:
    """Entry point for running tasks. One Harness can run many tasks, one at a time."""

    def __init__(
        self,
        *,
        state_dir: str | Path | None = None,
        policy: HarnessPolicy | None = None,
        registry: ToolRegistry | None = None,
        agents: AgentRegistry | None = None,
    ) -> None:
        self.state_dir = Path(state_dir) if state_dir is not None else default_state_dir()
        self.policy = policy or HarnessPolicy()
        self.agents = agents or AgentRegistry()  # the team's agents (see AgentRegistry.load)
        # Operator-approved MCP tools join the registry; their servers start only when a run uses them.
        tools = with_memory_tools(with_mcp_tools(registry or default_registry(), self.policy), self.policy)
        tools = with_create_team(with_delegate(with_run_python(tools, self.policy)), self.policy)
        self.registry = with_questions(tools, self.policy)
        self.store = Store(self.state_dir, Redactor.from_env(self.policy.secret_names()))

    @classmethod
    def from_default_config(
        cls, state_dir: str | Path | None = None, policy_path: str | Path | None = None
    ) -> Harness:
        """Use ``policy_path``, else ``<state_dir>/policy.yaml`` if it exists, else built-in defaults."""
        sd = Path(state_dir) if state_dir is not None else default_state_dir()
        path = Path(policy_path) if policy_path is not None else sd / "policy.yaml"
        policy = load_policy(path) if policy_path is not None or path.exists() else HarnessPolicy()
        return cls(state_dir=sd, policy=policy, agents=AgentRegistry.load(policy, path.parent))

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> Harness:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def cancel(self, run_id: str) -> bool:
        return self.store.request_cancel(self.store.find_run(run_id).run_id)

    def recover(self) -> list[str]:
        return self.store.mark_interrupted_runs()

    # ------------------------------------------------------------------------------- diff and apply

    def _started(self, run_id: str) -> dict[str, Any]:
        started = next((e for e in self.store.events(run_id) if e.type == "run.started"), None)
        if started is None or not isinstance(started.payload.get("start_files"), dict):
            raise ApplyRefused(f"run {run_id} has no record of its starting files")
        return started.payload

    def changes(self, run_id: str) -> tuple[Change, ...]:
        """The files that the run changed in its workspace, in a fixed order."""
        run_id = self.store.find_run(run_id).run_id
        start = self._started(run_id)["start_files"]
        workspace = self.state_dir / "runs" / run_id / "workspace"
        now = workspace_hashes(workspace.resolve()) if workspace.is_dir() else {}
        return tuple(as_changes(start, workspace_changes(start, now)))

    def diff(self, run_id: str, *, stat_only: bool = False) -> str:
        """What the run changed in its workspace: one line per file, then line-by-line differences."""
        run_id = self.store.find_run(run_id).run_id
        workspace = self.state_dir / "runs" / run_id / "workspace"
        return render_diff(
            self.changes(run_id),
            self.state_dir / "runs" / run_id / "original",
            workspace,
            stat_only=stat_only,
        )

    def plan_apply(self, run_id: str) -> ApplyPlan:
        """Check everything ``apply`` needs before touching anything; raise ApplyRefused with the reason."""
        record = self.store.find_run(run_id)
        run_id = record.run_id
        if record.status != "succeeded":
            raise ApplyRefused(
                f"run {run_id} ended '{record.status}'; only a succeeded run (its verifiers passed) "
                "can be applied"
            )
        chain = self.store.verify_chain(run_id)
        if not chain.ok:
            raise ApplyRefused(f"the run's trace fails its tamper check at event {chain.first_bad_seq}")
        events = self.store.events(run_id)
        if any(e.type == "run.applied" for e in events):
            raise ApplyRefused(f"run {run_id} was already applied")
        started = self._started(run_id)
        project = started.get("project")
        if not isinstance(project, dict):
            raise ApplyRefused(
                "this run did not start from a project folder, so there is nothing to copy back"
            )
        folder = Path(str(project["path"]))
        configured = self.policy.project_roots.get(str(project["root"]))
        if configured is None or not folder.is_relative_to(Path(configured).resolve()):
            raise ApplyRefused(f"the harness policy no longer allows the folder {folder}")
        finished = next((e for e in events if e.type == "run.finished"), None)
        recorded = finished.payload.get("changes") if finished is not None else None
        documents = events[0].payload.get("documents") or {}
        write_paths = documents.get("task", {}).get("write_paths")
        workspace = self.state_dir / "runs" / run_id / "workspace"
        if not isinstance(recorded, dict) or not workspace.is_dir() or not folder.is_dir():
            raise ApplyRefused(
                "the run's record of its changes, its workspace or the project folder is missing"
            )
        return check_apply(
            run_id=run_id,
            folder=folder,
            workspace=workspace.resolve(),
            start=started["start_files"],
            recorded=recorded,
            now=workspace_hashes(workspace.resolve()),
            write_paths=write_paths,
        )

    def export(self, run_id: str, out: Path, *, include_files: bool = False, as_zip: bool = False) -> Path:
        """Write an evidence bundle for a finished run (see ``orbis.bundle``). Returns where it went."""
        record = self.store.find_run(run_id)
        run_id = record.run_id
        chain = self.store.verify_chain(run_id)
        if not chain.ok:
            raise BundleError(f"the run's trace fails its tamper check at event {chain.first_bad_seq}")
        events = self.store.events(run_id)
        folder = self.state_dir / "runs" / run_id
        started = next((e for e in events if e.type == "run.started"), None)
        project = started.payload.get("project") if started is not None else None
        diff_text = self.diff(run_id) if isinstance(project, dict) else None
        return export_bundle(
            events=events,
            status=record.status,
            final_hash=record.last_hash,
            out=out,
            workspace=(folder / "workspace").resolve() if (folder / "workspace").is_dir() else None,
            recording=folder / "recording.jsonl",
            diff_text=diff_text,
            include_files=include_files,
            as_zip=as_zip,
            redactor=self.store.redactor,
        )

    def apply(self, plan: ApplyPlan) -> list[str]:
        """Copy a checked plan's changes into the real folder and record it in the run's trace."""
        done: list[str] = []
        try:
            apply_changes(plan, done)
        except OSError as exc:
            self.store.append_event(
                plan.run_id,
                "run.apply_failed",
                "operator",
                {"folder": str(plan.folder), "done": done, "error": f"{type(exc).__name__}: {exc}"},
            )
            raise
        self.store.append_event(
            plan.run_id, "run.applied", "operator", {"folder": str(plan.folder), "done": done}
        )
        return done

    def run(
        self,
        task: TaskContract,
        genome: AgentGenome,
        *,
        adapter: ModelAdapter | None = None,
        on_event: EventCallback | None = None,
        run_id: str | None = None,
        record: bool = False,
        approver: Approver | None = None,
        origin: dict[str, Any] | None = None,
    ) -> RunResult:
        """Run one task. With ``record=True`` every model call (and every MCP result and approval decision)
        is saved to ``<state_dir>/runs/<run_id>/recording.jsonl``, which ``ReplayAdapter`` can replay for
        free. ``approver`` decides sensitive tool calls in supervised runs; without one they are denied.
        ``origin`` says where the task came from (for example ORBIS's MCP server) and is recorded in the
        run's first event."""
        self.recover()
        run = _Run(self, task, genome, adapter, on_event, run_id or new_run_id(), record)
        run.approver = approver
        run.origin = origin
        return run.execute()

    def resume(
        self,
        run_id: str,
        *,
        adapter: ModelAdapter | None = None,
        on_event: EventCallback | None = None,
        approver: Approver | None = None,
    ) -> RunResult:
        """Continue an ``interrupted`` run from its latest checkpoint. Budgets and time already used still
        count. Refuses (``ResumeRefused``, nothing changed) unless the trace, the checkpoint, the policy and
        the workspace all show it is safe. A tool call the crash interrupted is never silently run again."""
        self.recover()
        record = self.store.find_run(run_id)
        run_id = record.run_id
        if record.status != "interrupted":
            raise ResumeRefused(
                f"run {run_id} is {record.status}; only interrupted runs (whose process stopped without "
                "finishing) can be resumed"
            )
        if isinstance(adapter, ReplayAdapter | RecordingAdapter):
            raise ResumeRefused("resume continues a run live; to rerun a recording, replay it from the start")
        chain = self.store.verify_chain(run_id)
        if not chain.ok:
            raise ResumeRefused(
                f"the run's trace fails its tamper check at event {chain.first_bad_seq} ({chain.reason})"
            )
        checkpoint = self.store.load_checkpoint(run_id)
        if checkpoint is None:
            raise ResumeRefused(
                "the run stopped before its first checkpoint, so there is nothing to resume; "
                "start the task again"
            )
        events = self.store.events(run_id)
        if lineage := events[0].payload.get("lineage"):
            raise ResumeRefused(
                f"run {run_id} is a child run: its caller, not you, decides what happens next. "
                f"Resume the root run instead: {lineage.get('root_run')}"
            )
        announced = [e for e in events if e.type == "checkpoint.saved"]
        if (
            not announced
            or announced[-1].seq != checkpoint.seq
            or announced[-1].payload.get("checkpoint_sha256") != checkpoint.sha256
        ):
            raise ResumeRefused(
                "the saved checkpoint does not match the run's trace (it may have been edited)"
            )
        documents = events[0].payload.get("documents") if events[0].type == "run.created" else None
        policy = document_data(self.policy)
        if hash_document(policy) != record.policy_hash:
            raise ResumeRefused(_other_policy(policy, documents, events[0].payload.get("orbis_version")))
        try:
            assert isinstance(documents, dict)
            task = TaskContract.model_validate_json(json.dumps(documents["task"]))
            genome = AgentGenome.model_validate_json(json.dumps(documents["agent"]))
        except Exception:
            raise ResumeRefused("the run's task and agent could not be read back from its trace") from None
        if (hash_document(document_data(task)), hash_document(document_data(genome))) != (
            record.task_hash,
            record.genome_hash,
        ):
            raise ResumeRefused(
                "the task or agent stored in the trace does not match the run's recorded hashes"
            )
        run = _Run(self, task, genome, adapter, on_event, run_id)
        if run.adapter_error is not None:
            raise ResumeRefused(f"cannot resume: {run.adapter_error}")
        if (run.provider, run.model) != (record.provider, record.model):
            raise ResumeRefused(
                f"the run used {record.provider}/{record.model}; it must be resumed with the same model, "
                f"not {run.provider}/{run.model}"
            )
        run.approver = approver
        return run.resume(record, checkpoint, events)


def _other_policy(now: dict[str, Any], documents: Any, version: Any) -> str:
    """Why the policy isn't the one the run started with. An update of ORBIS may bring other built-in prices,
    and then the same policy file means different cost limits."""
    then = documents.get("policy") if isinstance(documents, dict) else None
    if (
        isinstance(then, dict)
        and version != __version__
        and {**then, "prices": None} == {**now, "prices": None}
    ):
        return (
            f"it was started by ORBIS {version}, and this is ORBIS {__version__}, which has other built-in "
            f"prices of models. The run's cost limit was checked with the old prices, so finish it with "
            f"ORBIS {version} (pip install project-orbis=={version}) or start the task again"
        )
    return "the operator policy is not the one this run started with; resume with the same policy file"


class _Stop(Exception):
    """The run ends here. ``within_limits``: it stopped before it went over a limit, so what the agent has
    done so far still counts, if it passes the checks."""

    def __init__(self, status: str, reason: str, *, within_limits: bool = False) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.within_limits = within_limits


@dataclass
class _Pending:
    """The model's latest reply while its tool calls are handled (one result per finished call)."""

    stop_reason: str
    results: list[ToolResult] = field(default_factory=list)


@dataclass
class _LoopState:
    """Where the loop starts: a new run starts with the task message, a resumed one from a checkpoint."""

    messages: list[Message]
    context: int | None = None  # upper estimate of the next request's input tokens; None = compute it
    pending: _Pending | None = None


@dataclass(frozen=True)
class _Settled:
    """What resume decided about a tool call that was in progress when the run was interrupted."""

    outcome: (
        str  # for the trace: rerun | not_run | asked_again | completed | partial | refused | failed | ...
    )
    result: ToolResult | None  # given to the model as the call's result; None = the call is handled again
    written: tuple[str, ...] = ()  # workspace paths the call is known to have written (allowed to differ)
    interrupted: tuple[Interrupted, ...] = ()  # for helpers: what to charge and hand over


def _readable(response: ModelResponse) -> ModelResponse:
    """The reply with anything that isn't valid Unicode replaced, before it is used, stored or sent back."""
    return dataclasses.replace(
        response,
        text=valid_unicode(response.text),
        tool_calls=tuple(
            ToolCall(*map(valid_unicode, (c.id, c.name, c.arguments))) for c in response.tool_calls
        ),
        provider_content=valid_unicode(response.provider_content),
    )


class _Run:
    def __init__(
        self,
        harness: Harness,
        task: TaskContract,
        genome: AgentGenome,
        adapter: ModelAdapter | None,
        on_event: EventCallback | None,
        run_id: str,
        record: bool = False,
    ) -> None:
        self.h = harness
        self.store = harness.store
        self.policy = harness.policy
        self.task = task
        self.genome = genome
        self.on_event = on_event
        self.run_id = run_id
        self.adapter_error: str | None = None
        if adapter is None:
            try:
                adapter = create_adapter(genome.model, self.policy)
            except (ContractError, ModelError) as exc:
                self.adapter_error = str(exc)
        self.documents = {
            "task": document_data(task),
            "agent": document_data(genome),
            "policy": document_data(self.policy),
        }
        self.hashes = {name: hash_document(doc) for name, doc in self.documents.items()}
        if (
            isinstance(adapter, ReplayAdapter)
            and adapter.provider != "scripted"
            and (adapter.provider, adapter.model) != (genome.model.provider, genome.model.model)
        ):
            self.adapter_error = (
                f"the recording was made with {adapter.provider}/{adapter.model}, but the agent file asks "
                f"for {genome.model.provider}/{genome.model.model}"
            )
        self.recording_path: Path | None = None
        if record and adapter is not None and self.adapter_error is None:
            self.recording_path = harness.state_dir / "runs" / run_id / "recording.jsonl"
            adapter = RecordingAdapter(
                adapter,
                self.recording_path,
                run_id=run_id,
                document_hashes=self.hashes,
                redactor=self.store.redactor,
            )
        self.adapter = adapter
        self.provider = adapter.provider if adapter else genome.model.provider
        self.model = adapter.model if adapter else genome.model.model
        self.workspace_dir = harness.state_dir / "runs" / run_id / "workspace"
        self.originals_dir = harness.state_dir / "runs" / run_id / "original"  # for `orbis diff`
        self.steps = 0
        self.tool_calls = 0
        self.attempts = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        self.cost_conservative = False
        self.step_cost = 0.0
        self.models_used: dict[str, dict[str, int]] = {}
        self.checks: list[CheckResult] = []
        # {path: sha256} of the workspace when the run began, for the files_unchanged verifier.
        self.start_files: dict[str, str] | None = None
        self.pending_stop: _Stop | None = None
        self.deadline = 0.0
        self.reported_divergences = 0
        self.mcp: McpBackend | None = None
        self.memory: MemoryBackend | None = None
        self.programs: ProgramRunner | None = None
        self.approver: Approver | None = None
        self.origin: dict[str, Any] | None = None
        self.approvals = 0
        self.lineage: Lineage | None = None  # set for a child run: who started it, and who is above
        self.parent: _Run | None = None
        self.piece: str | None = None  # the piece of a created team that a child works on
        self.teammates: dict[str, Teammate] = {}  # by piece: the finished agents this one may ask (M11)
        self.questions = 0  # asked so far
        # What a question to this agent starts from: a piece that passed, or a planner whose team works.
        self.can_answer_as: Teammate | None = None
        self.tree = Tree(workers={genome.name})  # shared by every run under one root task
        self.children: list[dict[str, Any]] = []  # what each child run used (see charge_child)
        self.must_end_by = float("inf")  # a child's share of its parent's remaining time
        self.waited = 0.0  # seconds spent waiting for a person
        self.status = "failed"  # how the run ended, once finish() has run
        self.reason = ""
        self.last_words = ""  # the agent's latest claim that it is done
        self.note = ""  # see RunResult.note
        self.myself: Callable[[], Teammate] | None = None  # this agent as it is now, for a later question
        self.time_limit = 0.0  # the run's timeout_seconds, set when the loop starts
        # Tools whose next call needs a person's yes even if low risk: a call of theirs was interrupted
        # with an unknown result (T30). Saved in checkpoints.
        self.reapprove: set[str] = set()
        # Call ids already counted against max_tool_calls before an interruption (handled again on resume).
        self.precounted: set[str] = set()

    # --------------------------------------------------------------------------------- plumbing

    def emit(self, type_: str, actor: str, payload: dict[str, Any]) -> Event:
        return self.notify(self.store.append_event(self.run_id, type_, actor, payload))

    def notify(self, event: Event) -> Event:
        if self.on_event is not None:
            with self.tree.lock, contextlib.suppress(Exception):  # a display callback must never break a run
                self.on_event(event)
        return event

    def open_workspace(self) -> Workspace:
        return Workspace(
            self.workspace_dir,
            quota_bytes=self.policy.workspace_quota_bytes,
            max_file_bytes=self.policy.max_file_bytes,
            write_paths=self.task.write_paths,
        )

    def finish(self, status: str, reason: str = "", note: str = "") -> RunResult:
        changes: dict[str, str | None] | None = None
        if self.start_files is not None and self.workspace_dir.is_dir():
            # What the run changed, so `orbis apply` can tell whether the workspace was edited afterwards.
            changes = workspace_changes(self.start_files, workspace_hashes(self.workspace_dir.resolve()))
        self.emit(
            "run.finished",
            "harness",
            {
                "status": status,
                "changes": changes,
                "reason": reason,
                **({"note": note} if note else {}),
                "steps": self.steps,
                "tool_calls": self.tool_calls,
                "attempts": self.attempts,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "total_tokens": self.input_tokens + self.output_tokens,
                "cost_usd": round(self.cost, 6),
                "cost_conservative": self.cost_conservative,
                "models_used": self.models_used,
                # Child runs' use is included in the totals above.
                **({"children": self.children} if self.children else {}),
            },
        )
        self.store.update_run(
            self.run_id,
            status=status,
            finished_at=time.time(),
            error=reason or None,
            cost_usd=round(self.cost, 6),
            usage={
                "steps": self.steps,
                "tool_calls": self.tool_calls,
                "attempts": self.attempts,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "cost_conservative": self.cost_conservative,
            },
        )
        record = self.store.get_run(self.run_id)
        self.status, self.reason, self.note = status, record.error or "", note
        return RunResult(
            run_id=self.run_id,
            status=status,
            reason=record.error or "",  # the stored, redacted copy: never print a secret
            steps=self.steps,
            tool_calls=self.tool_calls,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cost_usd=self.cost,
            cost_conservative=self.cost_conservative,
            checks=self.checks,
            final_hash=record.last_hash,
            workspace=self.workspace_dir,
            _store=self.store,
            recording=self.recording_path,
            children=list(self.children),
            note=note,
        )

    # ---------------------------------------------------------------------------------- execute

    def execute(self) -> RunResult:
        documents, hashes = self.documents, self.hashes
        self.store.create_run(
            self.run_id,
            task_id=self.task.task_id,
            agent_ref=self.genome.ref,
            provider=self.provider,
            model=self.model,
            task_hash=hashes["task"],
            genome_hash=hashes["agent"],
            policy_hash=hashes["policy"],
            orbis_version=__version__,
            workspace=str(self.workspace_dir),
        )
        # The exact documents go into the first (hash-chained) event, so a later export can include them
        # and anyone can check them against the recorded hashes.
        self.emit(
            "run.created",
            "harness",
            {
                "task_id": self.task.task_id,
                "parent_task_id": self.task.parent_task_id,
                "agent": self.genome.ref,
                "provider": self.provider,
                "model": self.model,
                "orbis_version": __version__,
                # Versions and operating system (not the computer's name), for evidence bundles.
                "environment": {
                    "python": platform.python_version(),
                    "os": f"{platform.system()} {platform.release()}",
                    "machine": platform.machine(),
                },
                "document_hashes": hashes,
                "documents": documents,
                **({"origin": self.origin} if self.origin else {}),
                **self.describe_lineage(),
                **(
                    {"replayed_from": self.adapter.header.get("run_id")}
                    if isinstance(self.adapter, ReplayAdapter)
                    else {}
                ),
            },
        )
        try:
            if self.adapter_error is not None:
                raise PolicyViolation(f"run rejected: {self.adapter_error}")
            plan = resolve_plan(
                self.task,
                self.genome,
                self.policy,
                self.h.registry,
                provider=self.provider,
                model=self.model,
                agents=self.h.agents,
                lineage=self.lineage,
                teammates=tuple(sorted(self.teammates)),
            )
            workspace = self.open_workspace()
            project: dict[str, Any] | None = None
            if self.task.project is not None:
                listing = list_project(project_folder(self.task, self.policy), self.policy, self.h.state_dir)
                copy_project(listing, workspace)
                input_sizes = {f.rel: f.size for f in listing.files}
                project = {"root": self.task.project.root, **listing.summary()}
            else:
                input_sizes = {
                    f.path: workspace.write_text(f.path, f.content, preparing=True) for f in self.task.inputs
                }
            self.start_files = workspace_hashes(workspace.root)
            save_originals(self.start_files, workspace, self.task.write_paths, self.originals_dir)
            self.connect_mcp(plan)
            self.connect_memory(plan)
            self.connect_sandbox(plan)
        except (PolicyViolation, WorkspaceError, McpError, SandboxError) as exc:
            reason = f"run rejected: {exc}" if isinstance(exc, McpError | SandboxError) else str(exc)
            self.emit("run.rejected", "governance", {"reason": reason})
            return self.finish("rejected", reason)

        self.store.update_run(
            self.run_id,
            status="running",
            effective_tools=list(plan.tools),
            limits=plan.limits.model_dump(),
        )
        self.emit(
            "run.started",
            "harness",
            {
                "tools": list(plan.tools),
                "limits": plan.limits.model_dump(),
                "autonomy": plan.autonomy,
                "notes": list(plan.notes),
                "inputs": input_sizes,
                "start_files": self.start_files,
                "project": project,
                "price_per_mtok": lookup_price(self.policy.price_table(), self.provider, self.model),
                **({"team": self.team_hashes(plan)} if self.team_hashes(plan) else {}),
            },
        )
        self.deadline = min(time.monotonic() + plan.limits.timeout_seconds, self.must_end_by)
        first = UserMessage(
            build_task_message(
                self.task, plan.tools, input_sizes, plan.memory, plan.team, plan.genesis, plan.questions
            )
        )
        return self.drive(plan, workspace, _LoopState([first]))

    def drive(self, plan: RunPlan, workspace: Workspace, state: _LoopState) -> RunResult:
        """Run the loop to the end and turn every way it can stop into a finished run."""
        assert self.adapter is not None
        self.time_limit = plan.limits.timeout_seconds
        if self.lineage is None:
            self.tree.reviewers = {v.agent for v in self.reviews()}
            self.tree.most = plan.genesis.max_agents if plan.genesis is not None else None
        try:
            return self.work(plan, workspace, state)
        except _Stop as stop:
            return self.finish(stop.status, stop.reason)
        except KeyboardInterrupt:
            self.emit("run.cancelled", "harness", {"reason": "interrupted by the user (Ctrl+C)"})
            self.finish("cancelled", "interrupted by the user (Ctrl+C)")
            raise
        except OrbisError as exc:
            return self.finish("failed", f"{type(exc).__name__}: {exc}")
        except Exception as exc:
            self.finish("failed", f"internal error: {type(exc).__name__}: {exc}")
            raise
        finally:
            if self.mcp is not None:
                self.mcp.close()
            if self.memory is not None:
                self.memory.close()

    # ------------------------------------------------------------------------------------- teams (M4)

    def describe_lineage(self) -> dict[str, Any]:
        """For a child's first event: who started it and why. The run ids are kept apart, because they are
        the only part that differs in a replay."""
        if self.lineage is None:
            return {}
        line = self.lineage
        return {
            "parent": {
                "kind": line.kind,
                "depth": line.depth,
                "agents_above": list(line.agents),
                "reason": line.reason,
            },
            "lineage": {"parent_run": line.run_id, "root_run": line.root_run_id},
        }

    def team_hashes(self, plan: RunPlan) -> dict[str, str]:
        """The agent files this run may use, by hash, so a resume can tell whether one changed."""
        names = set(plan.team.names()) if plan.team is not None else set()
        names |= {name for name, _ in plan.genesis.helpers} if plan.genesis is not None else set()
        names |= {v.agent for v in self.reviews()}
        found = {name: self.h.agents.get(name) for name in sorted(names)}
        return {name: hash_document(document_data(g)) for name, g in found.items() if g is not None}

    def seconds_left(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def make_child(
        self,
        genome: AgentGenome,
        task: TaskContract,
        lineage: Lineage,
        seconds: float,
        piece: str | None = None,
    ) -> _Run:
        assert self.adapter is not None
        child = _Run(
            self.h,
            task,
            genome,
            self.adapter.for_child(genome.name, piece) if piece else self.adapter.for_child(genome.name),
            self.on_event,
            new_run_id(),
            record=isinstance(self.adapter, RecordingAdapter),
        )
        child.parent, child.lineage, child.tree = self, lineage, self.tree
        child.piece = piece
        child.approver = self.approver
        child.must_end_by = time.monotonic() + seconds
        return child

    def run_child(self, child: _Run) -> None:
        """Run a child to its end, in this thread. However it ends, its status says so; only Ctrl+C goes on
        to stop the parent too."""
        try:
            self.execute_child(child)
        finally:
            self.deadline += child.waited  # waiting for a person is nobody's working time
            self.waited += child.waited
            self.record_child(child)

    def execute_child(self, child: _Run, aside: bool = False) -> None:
        """``aside``: the child writes its trace through its own connection to the database."""
        try:
            if not aside:
                child.execute()
                return
            with Store(self.h.state_dir, self.store.redactor) as child.store:
                child.execute()
        except Exception as exc:
            # An internal error. finish() has recorded it in the child's trace, unless there is none yet.
            child.reason = child.reason or f"internal error: {type(exc).__name__}: {exc}"

    def execute_child_aside(self, child: _Run) -> None:
        """Run a child in a thread of its own, next to others. Touches nothing of this run."""
        self.execute_child(child, aside=True)

    def record_child(self, child: _Run) -> None:
        """Put a finished child's recording into this run's own, if it is being recorded."""
        if child.recording_path is not None:
            self.embed_recording(child.recording_path, child.genome.name, child.piece)

    def embed_recording(self, path: Path, agent: str, piece: str | None) -> None:
        if isinstance(self.adapter, RecordingAdapter) and path.exists():
            lines = path.read_text(encoding="utf-8").split("\n")
            self.adapter.record_extra(
                "child_run",
                {
                    "agent": agent,
                    **({"piece": piece} if piece else {}),
                    "records": [json.loads(ln) for ln in lines if ln.strip()],
                },
            )

    def charge_child(self, agent: str, kind: str, status: str, used: dict[str, Any]) -> None:
        """Count what a child used as this run's own use, so this run's limits hold for both together."""
        self.steps += used["steps"]
        self.tool_calls += used["tool_calls"]
        self.input_tokens += used["input_tokens"]
        self.output_tokens += used["output_tokens"]
        self.cost += used["cost_usd"]
        self.cost_conservative = self.cost_conservative or used["cost_conservative"]
        for model, tokens in used["models_used"].items():
            entry = self.models_used.setdefault(model, {"input_tokens": 0, "output_tokens": 0})
            entry["input_tokens"] += tokens["input_tokens"]
            entry["output_tokens"] += tokens["output_tokens"]
        self.children.append(child_entry(agent, kind, status, used))

    def cancel_requested(self) -> bool:
        """Cancelling a run cancels every run below it."""
        if self.tree.stop.is_set():
            return True
        run: _Run | None = self
        while run is not None:
            if self.store.is_cancel_requested(run.run_id):
                return True
            run = run.parent
        return False

    def connect_memory(self, plan: RunPlan) -> None:
        """Prepare the memory store for a run granted memory tools (it is opened at the first call). A
        replay serves memory results from the recording and never opens the store."""
        access = plan.memory
        if access is None or self.policy.memory is None:
            return
        if isinstance(self.adapter, ReplayAdapter):
            self.memory = MemoryReplay(
                self.adapter.extras["memory_call"],
                strict=self.adapter.mode == "strict",
                divergences=self.adapter.divergences,
            )
        else:
            recorder = self.adapter.record_extra if isinstance(self.adapter, RecordingAdapter) else None
            self.memory = MemoryLive(
                self.h.state_dir / "memory.db",
                self.policy.memory,
                access,
                source={
                    "by": f"agent:{self.genome.ref}",
                    "via": "memory_store",
                    "run": self.run_id,
                    "task": self.task.task_id,
                },
                secret_names=self.policy.secret_names(),
                recorder=recorder,
            )
        self.emit(
            "memory.opened",
            "harness",
            {
                "read": list(access.read),
                "write": list(access.write),
                "stored_as": {s: access.stored_as(s) for s in access.read},
                "replay": isinstance(self.memory, MemoryReplay),
            },
        )

    def connect_sandbox(self, plan: RunPlan) -> None:
        """Check that the box is there and is the right one, for a run that may run programs. A replay serves
        what they did from the recording and runs nothing."""
        if self.policy.sandbox is None or not needs_sandbox(self.task, plan.tools):
            return
        if isinstance(self.adapter, ReplayAdapter):
            self.programs = FromRecording(
                self.adapter.extras["sandbox_run"],
                strict=self.adapter.mode == "strict",
                divergences=self.adapter.divergences,
            )
        else:
            recorder = self.adapter.record_extra if isinstance(self.adapter, RecordingAdapter) else None
            self.programs = InTheBox(self.policy.sandbox, self.seconds_left, self.cancel_requested, recorder)
        self.emit("sandbox.opened", "harness", self.programs.about())

    def connect_mcp(self, plan: RunPlan) -> None:
        """Start the MCP servers whose tools this run was granted, and check each tool is exactly the one
        the operator approved. Any problem rejects the run before the model is called."""
        tools = [t for t in (self.h.registry.get(n) for n in plan.tools) if isinstance(t, McpTool)]
        if not tools:
            return
        if isinstance(self.adapter, ReplayAdapter):
            # Replay: definitions and results come from the recording; no server is started.
            self.mcp = McpReplay(
                self.adapter.extras["mcp_server"],
                self.adapter.extras["mcp_call"],
                strict=self.adapter.mode == "strict",
                divergences=self.adapter.divergences,
            )
        else:
            recorder = self.adapter.record_extra if isinstance(self.adapter, RecordingAdapter) else None
            self.mcp = McpSessions(self.policy, recorder=recorder)
        for report in self.mcp.connect(tools):
            self.emit("mcp.connected", "harness", report)

    def out_of_time(self) -> bool:
        """After a timeout: was it the run's deadline that ran out (allowing for a coarse clock)?"""
        return time.monotonic() >= self.deadline - CLOCK_SLACK_SECONDS

    def reviews(self) -> list[AgentReview]:
        return [v for v in self.task.verification if isinstance(v, AgentReview)]

    def verify(self, plan: RunPlan, workspace: Workspace) -> list[CheckResult]:
        """Every machine check first; the reviews only if all of them passed, one after the other, until one
        does not pass. Results are in the order of the task."""
        specs = self.task.verification
        machine = iter(
            run_verifiers(
                [v for v in specs if not isinstance(v, AgentReview)],
                workspace,
                self.start_files,
                self.programs,
            )
        )
        results: list[CheckResult | None] = [
            None if isinstance(v, AgentReview) else next(machine) for v in specs
        ]
        going = all(r.passed for r in results if r is not None)
        for i, spec in enumerate(specs):
            if isinstance(spec, AgentReview):
                if going:
                    results[i] = run_review(self, plan, spec, workspace)
                    going = results[i].passed  # type: ignore[union-attr]
                else:
                    results[i] = CheckResult(label(spec), False, "not run: an earlier check did not pass")
        return [r for r in results if r is not None]

    def check_before_step(self, plan: RunPlan) -> None:
        self.check_stopped(plan)
        if self.steps >= plan.limits.max_steps:
            self.limit_exceeded("max_steps", self.steps, plan.limits.max_steps)
            raise _Stop(
                "budget_exceeded", f"step limit of {plan.limits.max_steps} reached", within_limits=True
            )

    def check_stopped(self, plan: RunPlan) -> None:
        if self.cancel_requested():
            self.emit("run.cancelled", "harness", {"reason": "cancel requested"})
            raise _Stop("cancelled", "cancel requested")
        if time.monotonic() >= self.deadline:
            self.limit_exceeded("timeout_seconds", None, plan.limits.timeout_seconds)
            raise _Stop("timed_out", f"run exceeded {plan.limits.timeout_seconds}s")

    def limit_exceeded(self, name: str, used: Any, allowed: Any) -> None:
        self.emit("limit.exceeded", "governance", {"limit": name, "used": used, "allowed": allowed})

    def work(self, plan: RunPlan, workspace: Workspace, state: _LoopState) -> RunResult:
        """The loop, and a last check of the work if a limit ended it before the agent said it was done."""
        try:
            return self.loop(plan, workspace, state)
        except _Stop as stop:
            if not self.can_check_after(stop):
                raise
            failed = self.check_work(plan, workspace, after=stop.reason)
            if failed is not None:
                self.check_stopped(plan)  # a check that was cancelled or ran out of time isn't a "no"
                reason = f"{stop.reason}; ORBIS checked the work anyway, and it did not pass: {failed}"
                raise _Stop(stop.status, reason) from None
            why = stop.reason
        if self.piece is not None and self.myself is not None:
            self.can_answer_as = self.myself()
        note = f"the agent did not finish by itself ({why}), but its work passed every check"
        return self.finish("succeeded", note=note)

    def can_check_after(self, stop: _Stop) -> bool:
        """Not a reviewer: a verdict counts only if the reviewer finished. And not a recording made before
        0.9.0, which holds nothing that such a check may need."""
        if not stop.within_limits or (self.lineage is not None and self.lineage.kind == "review"):
            return False
        return not isinstance(self.adapter, ReplayAdapter) or self.adapter.checks_at_limits

    def check_work(self, plan: RunPlan, workspace: Workspace, *, after: str = "") -> str | None:
        """Run the task's checks. None if every one passed; otherwise what failed. ``after``: the limit that
        ended the run, if the agent never said that it was done."""
        self.attempts += 1
        self.store.update_run(self.run_id, status="verifying")
        started = {"checks": len(self.task.verification), **({"after": after} if after else {})}
        self.emit("verification.started", "verifier", started)
        self.checks = self.verify(plan, workspace)
        self.report_divergences()
        passed = all(c.passed for c in self.checks)
        self.emit(
            "verification.result",
            "verifier",
            {
                "attempt": self.attempts,
                "passed": passed,
                "checks": [
                    {
                        "check": c.check,
                        "passed": c.passed,
                        "detail": c.detail,
                        **({"findings": list(c.findings)} if c.findings else {}),
                    }
                    for c in self.checks
                ],
            },
        )
        return None if passed else "; ".join(f"{c.check}: {c.detail}" for c in self.checks if not c.passed)

    def loop(self, plan: RunPlan, workspace: Workspace, state: _LoopState) -> RunResult:
        assert self.adapter is not None
        limits = plan.limits
        ctx = ToolContext(
            workspace=workspace,
            policy=self.policy,
            mcp=self.mcp,
            memory=self.memory,
            programs=self.programs,
        )
        specs = tuple(
            ToolSpec(t.name, t.description, t.input_schema())
            for t in (self.h.registry.get(n) for n in plan.tools)
        )
        system = build_system_prompt(
            self.genome,
            external_tools=self.mcp is not None,
            memory=self.memory is not None,
            team=plan.team is not None,
            genesis=plan.genesis is not None,
            programs=RUN_PYTHON in plan.tools,
            questions=plan.questions is not None,
        )
        messages = state.messages
        pending = state.pending
        prices = self.policy.price_table()
        # Upper estimate, in tokens, of the next request's input.
        context: int = (
            state.context
            if state.context is not None
            else (
                REQUEST_OVERHEAD_TOKENS
                + _utf8(system)
                + sum(_utf8(json.dumps(s.input_schema)) + _utf8(s.name + s.description) for s in specs)
                + sum(_message_bytes(m) + MESSAGE_OVERHEAD_TOKENS for m in messages)
            )
        )

        def append(message: Message) -> None:
            nonlocal context
            messages.append(message)
            context += _message_bytes(message) + MESSAGE_OVERHEAD_TOKENS

        self.myself = lambda: self.as_teammate(system, messages, specs, context)
        while True:
            if pending is None:
                self.check_before_step(plan)
                self.save_checkpoint("before_model", messages, context, None)
                reply_limit = self.reply_limit(limits, prices, context)
                self.steps += 1
                # The reply limit and input estimate let a resume charge a call lost in a crash at worst case.
                self.emit(
                    "model.request",
                    "harness",
                    {
                        "step": self.steps,
                        "messages": len(messages),
                        "max_output_tokens": reply_limit,
                        "estimated_input_tokens": context,
                    },
                )
                remaining = self.deadline - time.monotonic()
                try:
                    response = self.adapter.complete(
                        ModelRequest(system, tuple(messages), specs, reply_limit),
                        timeout=remaining,
                    )
                except ModelTimeout as exc:
                    if self.out_of_time():
                        self.limit_exceeded("timeout_seconds", None, limits.timeout_seconds)
                        raise _Stop("timed_out", f"run exceeded {limits.timeout_seconds}s") from None
                    raise _Stop("failed", f"model timeout: {exc}") from None
                except ModelError as exc:
                    raise _Stop("failed", f"model error: {exc}") from None

                response = _readable(response)
                self.account(response.usage, prices)
                self.report_divergences()
                self.emit(
                    "model.response",
                    "agent",
                    {
                        "step": self.steps,
                        "text": _preview(response.text),
                        "tool_calls": [
                            {"id": c.id, "name": c.name, "arguments": _preview(c.arguments, 300)}
                            for c in response.tool_calls
                        ],
                        "stop_reason": response.stop_reason,
                        "input_tokens": response.input_tokens,
                        "output_tokens": response.output_tokens,
                        "cost_usd": round(self.step_cost, 6),
                        "served_by": response.served_by if response.served_by != self.model else None,
                        "fallback_ran": bool(response.extra.get("fallback_ran")),
                        "request_id": response.request_id,
                    },
                )
                messages.append(response.as_message())
                # The provider's own count of this request, plus everything it produced, plus framing.
                context = (
                    max((u.input_tokens for u in response.usage), default=context)
                    + response.output_tokens
                    + MESSAGE_OVERHEAD_TOKENS
                )

                if self.input_tokens + self.output_tokens > limits.max_tokens:
                    used = self.input_tokens + self.output_tokens
                    self.limit_exceeded("max_tokens", used, limits.max_tokens)
                    raise _Stop("budget_exceeded", f"token limit of {limits.max_tokens} exceeded")
                if self.cost > limits.max_cost_usd:
                    self.limit_exceeded("max_cost_usd", round(self.cost, 6), limits.max_cost_usd)
                    raise _Stop("budget_exceeded", f"cost limit of ${limits.max_cost_usd} exceeded")
                if response.stop_reason == "refusal":
                    category = response.refusal_category or "unspecified"
                    raise _Stop("failed", f"the model declined the request (category: {category})")
                pending = _Pending(response.stop_reason)
                self.save_checkpoint("after_model", messages, context, pending)

            reply = messages[-1]
            assert isinstance(reply, AssistantMessage)
            if reply.tool_calls:
                for call in reply.tool_calls[len(pending.results) :]:
                    if call.name == CREATE_TEAM:
                        now = self.as_teammate(system, messages, specs, context)
                        self.can_answer_as = now.while_waiting(pending.results, tokens_of)
                    pending.results.append(self.handle_call(call, plan, ctx))
                    if len(pending.results) < len(reply.tool_calls):  # after the last one: next checkpoint
                        self.save_checkpoint("after_model", messages, context, pending)
                append(ToolResultsMessage(tuple(pending.results), self.nearly_out(limits)))
                pending = None
                if self.pending_stop is not None:
                    raise self.pending_stop
                continue

            stop_reason, pending = pending.stop_reason, None
            if stop_reason == "max_tokens":
                append(UserMessage("Your previous reply was cut off by the output limit. Please continue."))
                continue

            # The agent claims it is done. Only the verifiers decide.
            self.last_words = reply.text
            claim = {"attempt": self.attempts + 1, "text": _preview(reply.text)}
            self.emit("agent.claimed_done", "agent", claim)
            failed = self.check_work(plan, workspace)
            if failed is None:
                if self.piece is not None:
                    self.can_answer_as = self.myself()
                return self.finish("succeeded")
            if self.reviews() or self.programs is not None:
                self.check_stopped(plan)  # a check that was cancelled or ran out of time isn't a "no"
            if self.attempts >= limits.max_attempts:
                return self.finish("failed", f"verification failed: {failed}")
            self.store.update_run(self.run_id, status="running")
            feedback = verification_feedback(self.checks, self.attempts, limits.max_attempts)
            append(UserMessage("\n\n".join(filter(None, (feedback, self.nearly_out(limits))))))

    def nearly_out(self, limits: ResolvedLimits) -> str:
        """For the next message to the agent. It depends only on what is counted, never on the clock, so a
        replay says the same. An agent recorded before 0.7.0 was not told, so its replay isn't either."""
        if isinstance(self.adapter, ReplayAdapter) and not self.adapter.tells_limits:
            return ""
        old = isinstance(self.adapter, ReplayAdapter) and not self.adapter.checks_at_limits
        turns, calls = limits.max_steps - self.steps, limits.max_tool_calls - self.tool_calls
        if turns > 0 and (note := nearly_out(turns, calls, before_0_9=old)) and self.pending_stop is None:
            self.emit("budget.nearly_out", "governance", {"turns_left": turns, "tool_calls_left": calls})
            return note
        return ""

    def as_teammate(
        self, system: str, messages: list[Message], specs: tuple[ToolSpec, ...], context: int
    ) -> Teammate:
        assert self.adapter is not None
        fallbacks = self.adapter.fallback_models()
        return Teammate(
            self.genome, system, tuple(messages), specs, context, self.provider, self.model, fallbacks
        )

    def attempt_rates(
        self, prices: dict[str, tuple[float, float]], context: int
    ) -> list[tuple[float, float]]:
        assert self.adapter is not None
        return attempt_rates(prices, self.provider, self.model, self.adapter.fallback_models(), context)

    def reply_limit(
        self, limits: ResolvedLimits, prices: dict[str, tuple[float, float]], context: int
    ) -> int:
        """The longest reply the next call may produce without any possible way to break the token or
        cost limit, assuming every attempt reads `context` tokens and writes a full-length reply. Stops
        the run if that leaves less than MIN_REPLY_TOKENS."""
        wanted = self.genome.model.max_output_tokens
        rates = self.attempt_rates(prices, context)
        n = len(rates)
        tokens_left = limits.max_tokens - (self.input_tokens + self.output_tokens)
        token_cap, cost_cap = reply_caps(rates, context, tokens_left, limits.max_cost_usd - self.cost)
        allowed = int(min(wanted, token_cap, cost_cap))
        if allowed < min(MIN_REPLY_TOKENS, wanted):
            if cost_cap <= token_cap:
                reply = min(wanted, MIN_REPLY_TOKENS)
                worst = sum(context * r[0] + reply * r[1] for r in rates) / 1_000_000
                self.limit_exceeded("max_cost_usd", round(self.cost, 6), limits.max_cost_usd)
                raise _Stop(
                    "budget_exceeded",
                    f"cost limit of ${limits.max_cost_usd} could be exceeded by the next model call "
                    f"(spent ${self.cost:.4f}; worst case for one more call ${worst:.4f})",
                    within_limits=True,
                )
            self.limit_exceeded("max_tokens", self.input_tokens + self.output_tokens, limits.max_tokens)
            raise _Stop(
                "budget_exceeded",
                f"token limit of {limits.max_tokens} could be exceeded by the next model call "
                f"(used {self.input_tokens + self.output_tokens}; next request is up to ~{context} tokens)",
                within_limits=True,
            )
        if allowed < wanted:
            self.emit(
                "budget.reply_capped",
                "governance",
                {
                    "step": self.steps + 1,
                    "max_output_tokens": allowed,
                    "configured": wanted,
                    "estimated_input_tokens": context,
                    "attempts_budgeted": n,
                    "reason": "cost" if cost_cap <= token_cap else "tokens",
                },
            )
        return allowed

    def account(
        self,
        usage: tuple[ModelUsage, ...],
        prices: dict[str, tuple[float, float]],
        provider: str | None = None,
    ) -> None:
        estimate = estimate_cost(prices, provider or self.provider, usage)
        self.step_cost = estimate.usd
        self.cost += estimate.usd
        self.cost_conservative = self.cost_conservative or estimate.conservative
        for u in usage:
            self.input_tokens += u.input_tokens
            self.output_tokens += u.output_tokens
            entry = self.models_used.setdefault(u.model, {"input_tokens": 0, "output_tokens": 0})
            entry["input_tokens"] += u.input_tokens
            entry["output_tokens"] += u.output_tokens

    def report_divergences(self) -> None:
        """Lenient replay: write a trace event for each difference found since the last check."""
        if isinstance(self.adapter, ReplayAdapter):
            for detail in self.adapter.divergences[self.reported_divergences :]:
                self.emit("replay.diverged", "harness", {"step": self.steps, "detail": detail})
            self.reported_divergences = len(self.adapter.divergences)

    # ------------------------------------------------------------------------------- checkpoints

    def elapsed(self) -> float:
        """Seconds of the run's time limit used so far (time spent waiting for a person excluded)."""
        return max(0.0, self.time_limit - (self.deadline - time.monotonic()))

    def save_checkpoint(
        self, stage: str, messages: list[Message], context: int, pending: _Pending | None
    ) -> None:
        """Save everything needed to continue from here. ``before_model``: the next step is a model call.
        ``after_model``: the last message is the model's reply; ``pending.results`` holds the results of
        its calls that have finished."""
        elapsed = round(self.elapsed(), 3)
        data = {
            "format": CHECKPOINT_FORMAT,
            "stage": stage,
            "counters": {
                "steps": self.steps,
                "tool_calls": self.tool_calls,
                "attempts": self.attempts,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "cost_usd": self.cost,
                "cost_conservative": self.cost_conservative,
                "models_used": self.models_used,
                "approvals": self.approvals,
            },
            "elapsed_seconds": elapsed,
            "context_tokens": context,
            "messages": [message_to_json(m) for m in messages],
            "stop_reason": pending.stop_reason if pending is not None else None,
            "results": [result_to_json(r) for r in pending.results] if pending is not None else [],
            "pending_stop": [self.pending_stop.status, self.pending_stop.reason]
            if self.pending_stop
            else None,
            "reapprove": sorted(self.reapprove),
            "precounted": sorted(self.precounted),
            "workspace": workspace_hashes(self.workspace_dir.resolve()),
        }
        payload = {
            "stage": stage,
            "step": self.steps,
            "tool_calls": self.tool_calls,
            "elapsed_seconds": elapsed,
        }
        self.notify(self.store.save_checkpoint(self.run_id, data, payload))

    # ------------------------------------------------------------------------------------ resume

    def resume(self, record: RunRecord, checkpoint: Checkpoint, events: list[Event]) -> RunResult:
        """Continue from ``checkpoint``. Everything is checked before the run is touched: any refusal
        leaves it exactly as it was (still ``interrupted``)."""
        data = checkpoint.data
        if data.get("format") != CHECKPOINT_FORMAT:
            raise ResumeRefused(
                f"the checkpoint has format {data.get('format')!r}; "
                f"this ORBIS reads format {CHECKPOINT_FORMAT}"
            )
        try:
            plan = resolve_plan(
                self.task,
                self.genome,
                self.policy,
                self.h.registry,
                provider=self.provider,
                model=self.model,
                agents=self.h.agents,
            )
        except PolicyViolation as exc:
            raise ResumeRefused(f"the run would no longer be allowed: {exc}") from None
        limits = json.loads(json.dumps(plan.limits.model_dump()))
        if list(plan.tools) != record.effective_tools or limits != record.limits:
            raise ResumeRefused("the run's tools or limits would differ from when it started")
        if not self.workspace_dir.is_dir():
            raise ResumeRefused(f"the run's workspace folder is missing: {self.workspace_dir}")
        workspace = self.open_workspace()
        try:
            stage = str(data["stage"])
            messages = [message_from_json(m) for m in data["messages"]]
            results = [result_from_json(r) for r in data["results"]]
            counters = data["counters"]
            self.steps = int(counters["steps"])
            self.tool_calls = int(counters["tool_calls"])
            self.attempts = int(counters["attempts"])
            self.input_tokens = int(counters["input_tokens"])
            self.output_tokens = int(counters["output_tokens"])
            self.cost = float(counters["cost_usd"])
            self.cost_conservative = bool(counters["cost_conservative"])
            self.models_used = {
                str(k): {"input_tokens": int(v["input_tokens"]), "output_tokens": int(v["output_tokens"])}
                for k, v in counters["models_used"].items()
            }
            self.approvals = int(counters["approvals"])
            self.reapprove = {str(n) for n in data["reapprove"]}
            self.precounted = {str(n) for n in data["precounted"]}
            if data["pending_stop"]:
                self.pending_stop = _Stop(str(data["pending_stop"][0]), str(data["pending_stop"][1]))
            elapsed = float(data["elapsed_seconds"])
            context = int(data["context_tokens"])
            before = {str(k): str(v) for k, v in data["workspace"].items()}
            reply = messages[-1]
            if stage not in ("before_model", "after_model") or (
                stage == "after_model" and not isinstance(reply, AssistantMessage)
            ):
                raise ValueError(f"unexpected stage {stage!r}")
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise ResumeRefused(f"the checkpoint is incomplete ({type(exc).__name__}: {exc})") from None

        started = next((e for e in events if e.type == "run.started"), None)
        if started is not None and (started.payload.get("team") or {}) != self.team_hashes(plan):
            raise ResumeRefused("an agent file of the run's team is not the one this run started with")
        rebuild_tree(self.store, events, self.tree)
        self.children = [
            child_entry(p["agent"], p["kind"], p["status"], p["used"])
            for p in (e.payload for e in events if e.type == "delegation.finished" and e.seq < checkpoint.seq)
        ]
        start_files = started.payload.get("start_files") if started is not None else None
        if isinstance(start_files, dict):
            self.start_files = {str(k): str(v) for k, v in start_files.items()}

        after = [e for e in events if e.seq > checkpoint.seq]
        lost = self.charge_lost_call(after) if stage == "before_model" else None
        in_flight: dict[str, Any] | None = None
        written: tuple[str, ...] = ()
        delegations: tuple[Interrupted, ...] = ()
        if (
            isinstance(reply, AssistantMessage)
            and stage == "after_model"
            and len(results) < len(reply.tool_calls)
        ):
            call = reply.tool_calls[len(results)]
            mine = [e for e in after if e.payload.get("call_id") == call.id]
            seen = {e.type: e for e in mine}
            if "tool.requested" in seen:
                if call.id not in self.precounted:
                    self.tool_calls += 1  # it was counted before the interruption
                if "team.planned" in seen:
                    handled = self.settle_team(call, plan, mine, workspace)
                else:
                    handled = self.settle_interrupted(call, seen, workspace, before)
                in_flight = {"call_id": call.id, "name": call.name, "outcome": handled.outcome}
                written, delegations = handled.written, handled.interrupted
                if handled.result is None:
                    self.precounted.add(call.id)  # handled again below, without counting it twice
                else:
                    self.precounted.discard(call.id)
                    results.append(handled.result)

        settled = settle_reviews(self, after)
        for r in settled:
            self.charge_child(r.result["agent"], "review", r.status, r.used)
        settled += delegations

        changed = [
            k
            for k in changed_files(before, workspace_hashes(workspace.root))
            if not any(same_path(k, w) for w in written)
        ]
        if changed:
            shown = ", ".join(changed[:10]) + (f" and {len(changed) - 10} more" if len(changed) > 10 else "")
            raise ResumeRefused(
                f"files in the run's workspace changed after its last checkpoint: {shown}. "
                "Resuming could build on files the agent never saw; start the task again"
            )
        if not self.store.reopen_interrupted_run(self.run_id):
            raise ResumeRefused("the run is no longer interrupted (another process may have resumed it)")

        # Time between the checkpoint and the last thing the run did before it stopped also counts.
        tail = [e for e in after if e.type not in ("run.interrupted", "run.resume_failed")]
        if tail:
            last = max([tail[-1].ts, *(r.last_activity for r in settled)])
            elapsed += max(0.0, last - checkpoint.saved_at)
        self.time_limit = plan.limits.timeout_seconds
        self.deadline = time.monotonic() + self.time_limit - elapsed
        self.emit(
            "run.resumed",
            "harness",
            {
                "checkpoint_seq": checkpoint.seq,
                "stage": stage,
                "steps": self.steps,
                "tool_calls": self.tool_calls,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "cost_usd": round(self.cost, 6),
                "elapsed_seconds": round(elapsed, 3),
                "lost_model_call": lost,
                "in_flight": in_flight,
            },
        )
        for one in delegations:
            for path, text in one.files.items():
                workspace.write_text(path, text)
        for r in settled:
            if r.finished is not None:
                self.emit("delegation.finished", "harness", r.finished)
        pending = _Pending(str(data["stop_reason"]), results) if stage == "after_model" else None
        self.save_checkpoint(stage, messages, context, pending)  # what resume decided is now durable
        try:
            self.connect_mcp(plan)
            self.connect_memory(plan)
            self.connect_sandbox(plan)
        except (McpError, PolicyViolation, SandboxError) as exc:
            if self.mcp is not None:
                self.mcp.close()
            reason = f"could not resume: {exc}"
            self.emit("run.resume_failed", "harness", {"reason": reason})
            self.store.update_run(self.run_id, status="interrupted", finished_at=time.time(), error=reason)
            raise ResumeRefused(reason) from None
        return self.drive(plan, workspace, _LoopState(messages, context, pending))

    def charge_lost_call(self, after: list[Event]) -> dict[str, Any] | None:
        """A model call made after the checkpoint may have been paid for even though its reply was lost.
        It counts as a step and is charged: its reported cost if the reply reached the trace, otherwise
        the worst case the budget allowed for it (marked as a conservative estimate)."""
        request = next((e for e in after if e.type == "model.request"), None)
        if request is None:
            return None
        self.steps += 1
        step = request.payload.get("step")
        response = next(
            (e for e in after if e.type == "model.response" and e.payload.get("step") == step), None
        )
        if response is not None:
            p = response.payload
            tokens_in, tokens_out = int(p.get("input_tokens", 0)), int(p.get("output_tokens", 0))
            usd = float(p.get("cost_usd", 0.0))
            basis = "reported"
        else:
            estimate = int(request.payload.get("estimated_input_tokens", 0))
            reply = int(request.payload.get("max_output_tokens", self.genome.model.max_output_tokens))
            rates = self.attempt_rates(self.policy.price_table(), estimate)
            tokens_in, tokens_out = len(rates) * estimate, len(rates) * reply
            usd = sum(estimate * r[0] + reply * r[1] for r in rates) / 1_000_000
            basis = "worst_case"
            self.cost_conservative = True
        self.input_tokens += tokens_in
        self.output_tokens += tokens_out
        self.cost += usd
        entry = self.models_used.setdefault(self.model, {"input_tokens": 0, "output_tokens": 0})
        entry["input_tokens"] += tokens_in
        entry["output_tokens"] += tokens_out
        return {
            "step": step,
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "cost_usd": round(usd, 6),
            "basis": basis,
        }

    def settle_interrupted(
        self, call: ToolCall, seen: dict[str, Event], workspace: Workspace, before: dict[str, str]
    ) -> _Settled:
        """Decide what to do with a tool call the interruption caught in progress. Never re-runs a call
        that may have had an effect outside the workspace (see Tool.after_interruption)."""
        if "delegation.started" in seen:
            return self.settle_delegation(call, seen, workspace)
        if "tool.denied" in seen:
            reason = seen["tool.denied"].payload.get("reason", "")
            return _Settled("refused", ToolResult(call.id, f"Refused by the ORBIS harness: {reason}", True))
        if "approval.denied" in seen:
            reason = f"not approved by a person: {seen['approval.denied'].payload.get('reason', '')}"
            return _Settled("refused", ToolResult(call.id, f"Refused by the ORBIS harness: {reason}", True))
        if "tool.failed" in seen:
            return _Settled(
                "failed", ToolResult(call.id, f"Error: {seen['tool.failed'].payload.get('error')}", True)
            )
        tool = self.h.registry.get(call.name) if call.name in self.h.registry else None
        if tool is not None:
            needs_person = tool.risk == "sensitive" or call.name in self.reapprove
            if needs_person and "approval.granted" not in seen:
                # It cannot have started: it was waiting for (or about to ask for) a person's yes.
                return _Settled("asked_again" if "approval.requested" in seen else "not_run", None)
            if tool.after_interruption == "rerun" or isinstance(
                tool, DelegateTool | CreateTeamTool
            ):  # no child had started
                return _Settled("rerun", None)
            if tool.after_interruption == "workspace_write":
                return self.settle_write(call, tool, workspace, before)
        self.reapprove.add(call.name)
        if "tool.completed" in seen:
            note = (
                "ORBIS: this call finished just before the run was interrupted, but its output was lost. "
                "If you need the output, call the tool again; a person must approve the repeat."
            )
            return _Settled("completed_output_lost", ToolResult(call.id, note, is_error=True))
        note = (
            "ORBIS: the run was interrupted while this call was in progress. Whether it ran, partly ran "
            "or did not run at all is unknown; do not assume either. Calling it again needs a person's "
            "approval."
        )
        return _Settled("unknown", ToolResult(call.id, note, is_error=True))

    def settle_delegation(self, call: ToolCall, seen: dict[str, Event], workspace: Workspace) -> _Settled:
        """A helper was at work, or had just finished. Charge what it used, and finish handing over the files
        of one that had succeeded. One that was cut short is never started again without a person's yes."""
        found = settle_child(self, seen, workspace)
        payload = seen["delegation.started"].payload
        self.charge_child(payload["agent"], payload["kind"], found.status, found.used)
        if found.finished is not None:
            self.reapprove.add(call.name)
        outcome = outcome_of(found.result)
        text = wrap_tool_output(call.name, outcome.output[: self.policy.max_tool_output_chars])
        return _Settled(
            "helper_interrupted" if found.finished is not None else "completed",
            ToolResult(call.id, text, is_error=outcome.is_error),
            written=found.written,
            interrupted=(found,),
        )

    def settle_team(
        self, call: ToolCall, plan: RunPlan, events: list[Event], workspace: Workspace
    ) -> _Settled:
        """A created team was at work. Like settle_delegation, for each of its pieces."""
        outcome, found = settle_team(self, plan, events, workspace)
        for agent, one in found:
            self.charge_child(agent, "piece", one.status, one.used)
        cut_short = any(one.finished is not None for _, one in found)
        if cut_short:
            self.reapprove.add(call.name)
        text = wrap_tool_output(call.name, outcome.output[: self.policy.max_tool_output_chars])
        return _Settled(
            "helper_interrupted" if cut_short else "completed",
            ToolResult(call.id, text, is_error=outcome.is_error),
            written=tuple(path for _, one in found for path in one.written),
            interrupted=tuple(one for _, one in found),
        )

    def settle_write(
        self, call: ToolCall, tool: Tool, workspace: Workspace, before: dict[str, str]
    ) -> _Settled:
        """A workspace write: compare the target file with the checkpoint and with the intended content."""
        try:
            args = tool.validate(call.arguments)
            path, content = str(args.path), str(args.content)
            target = workspace.resolve(path)
        except (ToolInputError, WorkspaceError, AttributeError):
            return _Settled("not_run", None)  # it would have been refused before writing anything
        rel = target.relative_to(workspace.root).as_posix()
        old = next((v for k, v in before.items() if same_path(k, rel)), None)
        now = file_sha256(target) if target.is_file() else None
        if now == old:
            return _Settled("not_run", None)
        data = content.encode("utf-8")
        if now == hashlib.sha256(data).hexdigest():
            output = wrap_tool_output(call.name, f"Wrote {len(data)} bytes to {path}.")
            return _Settled("completed", ToolResult(call.id, output), written=(rel,))
        return _Settled("partial", None)  # neither before nor after: the workspace check refuses to resume

    # --------------------------------------------------------------------------------- approvals

    def request_approval(
        self, call: ToolCall, tool: Any, args: Any, *, repeat: bool = False, details: tuple[str, ...] = ()
    ) -> ApprovalDecision:
        """Ask a person about one sensitive call. No answer, no approver, or a failing approver: denied.
        Time spent waiting is added back to the run's deadline. Decisions are recorded for replay."""
        n = self.approvals
        self.approvals += 1
        if isinstance(args, BaseModel):  # a built-in tool's validated input
            args = args.model_dump(mode="json", exclude_none=True)
        server = getattr(tool, "server", None)
        source = f"MCP server '{server}'" if server else "built-in tool"
        risk = str(tool.risk)
        if repeat:
            risk += "; repeat of a call that a crash interrupted, whose result is unknown"
        shown = safe(self.store.redactor.value(args), 1500)
        self.emit(
            "approval.requested",
            "harness",
            {"call_id": call.id, "name": call.name, "risk": risk, "arguments": _preview(args, 300)},
        )
        timeout = self.policy.approval_timeout_seconds
        if isinstance(self.adapter, ReplayAdapter):
            recorded = self.adapter.extras["approval"]
            if n >= len(recorded) or recorded[n].get("name") != call.name:
                raise ReplayDiverged(
                    f"replay diverged at approval {n + 1}: the recording has no decision for {call.name!r}"
                )
            decision = ApprovalDecision(bool(recorded[n].get("approved")), str(recorded[n].get("reason", "")))
        elif self.approver is None:
            decision = ApprovalDecision(False, "no one was available to approve it (non-interactive run)")
        else:
            who = self.genome.name
            if self.lineage is not None:
                kind = "reviewer" if self.lineage.kind == "review" else "helper"
                who += f" ({kind}, working for {' > '.join(self.lineage.agents)})"
            details = tuple(str(self.store.redactor.value(line)) for line in details)
            if isinstance(tool, CreateTeamTool):
                shown = "the team described below"
            request = ApprovalRequest(
                self.run_id, call.id, call.name, risk, source, shown, timeout, who, details
            )
            decision = self.wait_for_approver(request, timeout)
        if isinstance(self.adapter, RecordingAdapter):
            self.adapter.record_extra(
                "approval",
                {"n": n, "name": call.name, "approved": decision.approved, "reason": decision.reason},
            )
        self.emit(
            "approval.granted" if decision.approved else "approval.denied",
            "human",
            {"call_id": call.id, "name": call.name, "reason": decision.reason},
        )
        return decision

    def wait_for_approver(self, request: ApprovalRequest, timeout: float) -> ApprovalDecision:
        assert self.approver is not None
        approver = self.approver
        answer: list[Any] = []

        def ask() -> None:
            try:
                answer.append(approver(request))
            except Exception as exc:
                answer.append(ApprovalDecision(False, f"the approver failed ({type(exc).__name__})"))

        self.store.update_run(self.run_id, status="awaiting_approval")
        started = time.monotonic()
        worker = threading.Thread(target=ask, daemon=True, name="orbis-approval")
        worker.start()
        try:
            while worker.is_alive() and time.monotonic() - started < timeout:
                worker.join(APPROVAL_POLL_SECONDS)
                if self.cancel_requested():
                    self.emit("run.cancelled", "harness", {"reason": "cancel requested"})
                    raise _Stop("cancelled", "cancel requested")
        finally:
            waited = time.monotonic() - started
            self.deadline += waited  # waiting for a person is not the agent's time
            self.waited += waited
            self.store.update_run(self.run_id, status="running")
        if not answer:
            return ApprovalDecision(False, f"no answer within {timeout:g}s")
        result = answer[0]
        if isinstance(result, ApprovalDecision):
            return result
        if result is True:
            return ApprovalDecision(True, "approved")
        return ApprovalDecision(False, "denied")

    def handle_call(self, call: ToolCall, plan: RunPlan, ctx: ToolContext) -> ToolResult:
        limits = plan.limits
        if self.pending_stop is not None:
            return ToolResult(call.id, "Refused: the run is stopping.", is_error=True)
        if call.id in self.precounted:
            self.precounted.discard(call.id)  # resumed: already counted before the interruption
        else:
            if self.tool_calls >= limits.max_tool_calls:
                self.limit_exceeded("max_tool_calls", self.tool_calls + 1, limits.max_tool_calls)
                self.pending_stop = _Stop(
                    "budget_exceeded",
                    f"tool call limit of {limits.max_tool_calls} reached",
                    within_limits=True,
                )
                return ToolResult(call.id, "Refused: tool call limit reached.", is_error=True)
            self.tool_calls += 1
        self.emit(
            "tool.requested",
            "agent",
            {"call_id": call.id, "name": call.name, "arguments": _preview(call.arguments, 300)},
        )

        reason = authorize(call.name, plan)
        if reason is not None:
            self.emit("tool.denied", "governance", {"call_id": call.id, "name": call.name, "reason": reason})
            return ToolResult(call.id, f"Refused by the ORBIS harness: {reason}", is_error=True)

        tool = self.h.registry.get(call.name)
        try:
            args = tool.validate(call.arguments)
        except ToolInputError as exc:
            self.emit("tool.failed", "tool", {"call_id": call.id, "name": call.name, "error": str(exc)})
            return ToolResult(call.id, str(exc), is_error=True)

        team: TeamOrder | None = None
        if isinstance(tool, CreateTeamTool):  # a person is only asked about a team that could really start
            try:
                team = prepare_team(self, args, plan, ctx)
            except Refused as exc:
                self.emit(
                    "tool.denied", "governance", {"call_id": call.id, "name": call.name, "reason": str(exc)}
                )
                return ToolResult(call.id, f"Refused by the ORBIS harness: {exc}", is_error=True)

        # Sensitive tools, and repeats of calls whose result a crash made unknown (T30): only after the
        # arguments passed every check, and only with a person's yes.
        repeat = call.name in self.reapprove
        if tool.risk == "sensitive" or repeat:
            if team is not None:
                genesis = self.policy.genesis
                assert genesis is not None  # prepare_team refuses without it
                details = describe_team(team, genesis.max_questions, genesis.ask_planner)
            else:
                try:
                    details = tool.approval_details(args, ctx)
                except WorkspaceError as exc:  # it can't work, so there is nothing to decide
                    problem = {"call_id": call.id, "name": call.name, "error": str(exc)}
                    self.emit("tool.failed", "tool", problem)
                    return ToolResult(call.id, f"Error: {exc}", is_error=True)
            decision = self.request_approval(call, tool, args, repeat=repeat, details=details)
            if not decision.approved:
                reason = f"not approved by a person: {decision.reason}"
                self.emit(
                    "tool.denied", "governance", {"call_id": call.id, "name": call.name, "reason": reason}
                )
                return ToolResult(call.id, f"Refused by the ORBIS harness: {reason}", is_error=True)
            self.reapprove.discard(call.name)

        timeout = min(tool.timeout_seconds, self.deadline - time.monotonic())
        if timeout <= 0:
            self.pending_stop = _Stop("timed_out", f"run exceeded {limits.timeout_seconds}s")
            return ToolResult(call.id, "Refused: the run is out of time.", is_error=True)
        ctx = dataclasses.replace(ctx, deadline=self.deadline)
        wait = timeout + (TOOL_TIMEOUT_GRACE_SECONDS if tool.manages_own_timeout else 0.0)
        try:
            if isinstance(tool, DelegateTool):  # a whole run: it has its own limits and stays in this thread
                outcome = run_delegate(self, call.id, args, plan, ctx)
            elif team is not None:
                outcome = run_team(self, call.id, team, plan, ctx)
            elif isinstance(tool, AskTeammateTool):
                outcome = ask(self, call.id, args, plan, tokens_of)
            else:
                outcome = call_with_timeout(lambda: tool.run(args, ctx), wait)
        except Refused as exc:
            self.emit(
                "tool.denied", "governance", {"call_id": call.id, "name": call.name, "reason": str(exc)}
            )
            return ToolResult(call.id, f"Refused by the ORBIS harness: {exc}", is_error=True)
        except ToolTimeout as exc:
            self.emit("tool.failed", "tool", {"call_id": call.id, "name": call.name, "error": str(exc)})
            if self.out_of_time():
                self.pending_stop = _Stop("timed_out", f"run exceeded {limits.timeout_seconds}s")
            return ToolResult(call.id, str(exc), is_error=True)
        except WorkspaceError as exc:
            self.emit("tool.failed", "tool", {"call_id": call.id, "name": call.name, "error": str(exc)})
            return ToolResult(call.id, f"Error: {exc}", is_error=True)
        except ReplayDiverged:
            raise  # the replay no longer matches the recording: stop the run
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            self.emit("tool.failed", "tool", {"call_id": call.id, "name": call.name, "error": error})
            return ToolResult(call.id, f"Error: {error}", is_error=True)

        if outcome.is_error:
            self.emit(
                "tool.failed",
                "tool",
                {"call_id": call.id, "name": call.name, "error": outcome.summary, "data": outcome.data},
            )
        else:
            self.emit(
                "tool.completed",
                "tool",
                {"call_id": call.id, "name": call.name, "summary": outcome.summary, "data": outcome.data},
            )
        self.report_divergences()
        output = outcome.output[: self.policy.max_tool_output_chars]
        return ToolResult(call.id, wrap_tool_output(call.name, output), is_error=outcome.is_error)
