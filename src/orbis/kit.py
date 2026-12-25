"""Starting tasks from the page (M10 step 3): what is there to start, and a look at it before it starts.

The page never names a path of its own choice. It picks from the task, agent and script files found in the one
folder that ``orbis open`` was started for, or sends the fields of a form. The policy is the one from the
command line or the state folder; a policy file lying among the tasks is not used, because a downloaded folder
could then give itself rights.

Two steps: ``prepare`` checks everything and shows the whole Task Contract; ``take`` hands out exactly what
was shown, once. So a file that changes in between can't start something else.

A person may also choose another AI model for one task: one that a server of the policy on this
computer lists. The agent's file stays as it is.
"""

from __future__ import annotations

import os
import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .contracts import (
    AgentGenome,
    HarnessPolicy,
    InputFile,
    ModelSpec,
    TaskContract,
    load_document,
    parse_document,
)
from .desk import Job
from .errors import ContractError, ModelError, OrbisError
from .governance import resolve_plan
from .harness import Harness
from .models import ScriptedAdapter, create_adapter
from .models.openai_compat import OpenAICompatAdapter
from .pricing import lookup_price
from .redaction import show_hidden
from .team import DELEGATE, AgentRegistry

MAX_FILES = 300
MAX_FOLDERS = 2000  # enough for a project; a whole home folder would take minutes
MAX_DEPTH = 4
MAX_BYTES = 2_000_000
MAX_DRAFTS = 20
MAX_MODELS = 100
SKIPPED = {"node_modules", "__pycache__", "venv", "site-packages"}
KINDS = {"orbis_task:": "tasks", "orbis_genome:": "agents", "orbis_script:": "scripts"}


class _Sent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Form(_Sent):
    """A new task, in the words of the page's form."""

    objective: str = Field(min_length=1, max_length=4000)
    file: str = Field(min_length=1, max_length=300)  # the file that the agent shall make
    contains: list[str] = Field(default_factory=list, max_length=100)
    inputs: list[InputFile] = Field(default_factory=list, max_length=50)
    root: str = ""  # a folder that the policy allows, instead of inputs


class Wish(_Sent):
    agent: str
    task: str = ""  # a file of the folder, or
    form: Form | None = None
    script: str = ""  # answers written in advance, instead of the agent's model, or
    model: str = ""  # another model on this computer, as "provider/model"


@dataclass
class Kit:
    folder: Path
    policy: HarnessPolicy
    agents: AgentRegistry
    state_dir: Path
    _drafts: OrderedDict[str, Job] = field(default_factory=OrderedDict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def found(self) -> dict[str, dict[str, Path]]:
        """The files that can be used, by kind and by their path in the folder."""
        return self._look()[0]

    def _look(self) -> tuple[dict[str, dict[str, Path]], bool]:
        """Also says whether it saw everything."""
        found: dict[str, dict[str, Path]] = {kind: {} for kind in KINDS.values()}
        seen = visited = 0
        for here, folders, files in os.walk(self.folder):  # doesn't follow links to other folders
            visited += 1
            if visited > MAX_FOLDERS:
                return found, False
            place = Path(here)
            depth = len(place.relative_to(self.folder).parts)
            folders[:] = sorted(
                d for d in folders if depth < MAX_DEPTH and not d.startswith(".") and d not in SKIPPED
            )
            for name in sorted(files):
                path = place / name
                if not name.endswith((".yaml", ".yml")) or path.is_symlink():
                    continue
                seen += 1
                if seen > MAX_FILES:
                    return found, False
                kind = _kind(path)
                if kind is not None:
                    found[kind][path.relative_to(self.folder).as_posix()] = path
        return found, True

    def offer(self) -> dict[str, Any]:
        found, everything = self._look()
        tasks, agents, broken = [], [], []
        for name, path in {**found["tasks"], **found["agents"]}.items():
            try:
                document = load_document(path)
            except OrbisError as exc:
                broken.append({"file": name, "why": str(exc)})
                continue
            if isinstance(document, TaskContract):
                tasks.append({"file": name, "objective": document.objective})
            elif isinstance(document, AgentGenome):
                model = f"{document.model.provider}/{document.model.model}"
                agents.append(
                    {"file": name, "name": document.name, "purpose": document.purpose, "model": model}
                )
        return {
            "folder": str(self.folder),
            "everything": everything,
            "tasks": tasks,
            "agents": agents,
            "scripts": sorted(found["scripts"]),
            "roots": sorted(self.policy.project_roots),
            "broken": broken,
        }

    def models(self) -> dict[str, Any]:
        """The AI models on this computer that the policy allows, and why there may be none."""
        found: list[dict[str, Any]] = []
        why: list[str] = []
        here: list[str] = []  # the providers on this computer, which were asked
        for provider, endpoint in self.policy.endpoints.items():
            if provider not in self.policy.allowed_providers:
                continue
            try:
                there = OpenAICompatAdapter(provider, "any", endpoint).installed()
            except ModelError as exc:
                why.append(str(exc))
                here.append(provider)
                continue
            if there is None:
                continue
            here.append(provider)
            for model in there:
                price = lookup_price(self.policy.price_table(), provider, model.name)
                if not model.chat or model.works_at or price is None or not _is_name(provider, model.name):
                    continue
                found.append(
                    {
                        "name": f"{provider}/{model.name}",
                        "size": model.size,
                        "tools": model.tools,
                        "free": not any(price),
                    }
                )
        found.sort(key=lambda m: not m["tools"])  # otherwise in the server's order
        return {"models": found[:MAX_MODELS], "why": " ".join(why), "here": here}

    def prepare(self, sent: Any) -> dict[str, Any]:
        """Everything a person should see before a task starts. Raises ContractError if it can't start."""
        try:
            wish = Wish.model_validate(sent)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"]) or "the form"
            raise ContractError(f"{where}: {first['msg']}") from None
        found = self.found()
        agent = load_document(_pick(found["agents"], wish.agent, "agent"))
        if not isinstance(agent, AgentGenome):
            raise ContractError(f"{wish.agent} is not an agent")
        if wish.model:
            agent = self._with_model(agent, wish)
        if wish.form is not None:
            task = _written(wish.form, agent)
        else:
            document = load_document(_pick(found["tasks"], wish.task, "task"))
            if not isinstance(document, TaskContract):
                raise ContractError(f"{wish.task} is not a task")
            task = document
        script = (
            ScriptedAdapter.from_file(_pick(found["scripts"], wish.script, "script")) if wish.script else None
        )
        provider, model = (
            ("scripted", "scripted") if script is not None else (agent.model.provider, agent.model.model)
        )
        if script is None and provider == "scripted":
            raise ContractError(
                f"{agent.name} has no AI model of its own, so choose answers written in advance"
            )
        with Harness(state_dir=self.state_dir, policy=self.policy, agents=self.agents) as harness:
            plan = resolve_plan(
                task, agent, self.policy, harness.registry, provider=provider, model=model, agents=self.agents
            )
        notes = list(plan.notes)
        if script is None:  # after the policy's own answer, so that no model is asked that it forbids
            notes += _can_answer(agent, self.policy, tools=bool(plan.tools))
        if wish.model and {DELEGATE, "create_team"} & set(plan.tools):
            notes.append("You chose the AI model for this agent only. Its helpers use their own.")
        job = Job(task, agent, self.policy, self.agents, (lambda: script) if script is not None else None)
        draft = secrets.token_urlsafe(16)
        with self._lock:
            self._drafts[draft] = job
            while len(self._drafts) > MAX_DRAFTS:
                self._drafts.popitem(last=False)
        return {
            "draft": draft,
            "contract": yaml.safe_dump(
                task.model_dump(mode="json", exclude_defaults=True),
                sort_keys=False,
                allow_unicode=True,
                width=100,
            ),
            "agent": agent.name,
            "model": f"{provider}/{model}",
            "tools": list(plan.tools),
            "notes": notes,
            "free": not any(lookup_price(self.policy.price_table(), provider, model) or (1,)),
            "limits": {
                "turns": plan.limits.max_steps,
                "tokens": plan.limits.max_tokens,
                "cost": plan.limits.max_cost_usd,
                "seconds": plan.limits.timeout_seconds,
            },
        }

    def _with_model(self, agent: AgentGenome, wish: Wish) -> AgentGenome:
        if wish.script:
            raise ContractError("choose either an AI model or answers written in advance")
        if wish.model not in {m["name"] for m in self.models()["models"]}:
            raise ContractError("choose one of the AI models on this computer")
        provider, _, name = wish.model.partition("/")
        limit = agent.model.max_output_tokens
        return agent.model_copy(
            update={"model": ModelSpec(provider=provider, model=name, max_output_tokens=limit)}
        )

    def take(self, draft: str) -> Job | None:
        with self._lock:
            return self._drafts.pop(draft, None)


def _can_answer(agent: AgentGenome, policy: HarnessPolicy, *, tools: bool) -> list[str]:
    """Better now than a failed task a second later. Returns what a person should know about the model."""
    try:
        adapter = create_adapter(agent.model, policy)
        if not isinstance(adapter, OpenAICompatAdapter):
            return []
        if why := adapter.trouble(tools=tools):
            raise ContractError(why)
        place = next((m.works_at for m in adapter.installed() or [] if m.name == adapter.model), "")
    except ModelError as exc:
        raise ContractError(str(exc)) from None
    if not place:
        return []
    where = f"{adapter.model} works at {show_hidden(place)[:200]}, not on this computer."
    return [f"{where} What the agent reads is sent there."]


def _is_name(provider: str, model: str) -> bool:
    try:
        ModelSpec(provider=provider, model=model)
    except ValidationError:
        return False
    return True


def _kind(path: Path) -> str | None:
    """By the version key at the start of a line, without parsing files that have nothing to do with ORBIS."""
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    return next((kind for line in lines for key, kind in KINDS.items() if line.startswith(key)), None)


def _pick(files: dict[str, Path], name: str, what: str) -> Path:
    if name not in files:
        raise ContractError(f"choose one of the {what} files in this folder")
    return files[name]


def _written(form: Form, agent: AgentGenome) -> TaskContract:
    """The agent may use its own tools, as far as the policy allows. The result is checked at least for being
    there, and a project task may write its one file only."""
    texts = [line for line in form.contains if line.strip()]
    data: dict[str, Any] = {
        "orbis_task": "1",
        "objective": form.objective,
        "deliverables": [form.file],
        "allowed_tools": list(agent.tools),
        "verification": [
            {"type": "file_contains_all", "path": form.file, "texts": texts}
            if texts
            else {"type": "file_exists", "path": form.file}
        ],
    }
    if form.inputs:
        data["inputs"] = [i.model_dump() for i in form.inputs]
    if form.root:
        data |= {"project": {"root": form.root}, "write_paths": [form.file]}
        data["verification"].append({"type": "files_unchanged"})
    task = parse_document(data, "the task")
    assert isinstance(task, TaskContract)
    return task
