"""``orbis agents`` (M8): the agents that planners created, and keeping a good one.

A created agent lives for one task. Its whole text stays in its planner's trace, so a person can read it later
and keep it as an ordinary agent file. Keeping one gives it no permission: the policy is never changed (T69).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .contracts import CREATED, AgentGenome, HarnessPolicy, content_hash, document_data, load_genome
from .errors import ContractError
from .store import Store


@dataclass(frozen=True)
class CreatedAgent:
    run_id: str  # its planner's run
    created_at: float
    name: str  # with "new:" in front
    created_by: str
    reason: str
    purpose: str
    work: list[tuple[str, str]] = field(default_factory=list)  # (piece, how it ended), in the order of ending


def created_agents(store: Store, limit: int = 20) -> list[CreatedAgent]:
    """The newest first."""
    found = []
    for event in store.latest_events("agent.created", limit):
        p = event.payload
        genome = p.get("genome")
        found.append(
            CreatedAgent(
                run_id=event.run_id,
                created_at=event.ts,
                name=str(p.get("agent")),
                created_by=str(p.get("created_by")),
                reason=str(p.get("reason")),
                purpose=str(genome.get("purpose")) if isinstance(genome, dict) else "",
                work=[
                    (str(e.payload.get("piece")), str(e.payload.get("status")))
                    for e in store.events(event.run_id)
                    if e.type == "delegation.finished"
                    and e.payload.get("kind") == "piece"
                    and e.payload.get("agent") == p.get("agent")
                ],
            )
        )
    return found


def find_created(store: Store, run_id: str, name: str) -> AgentGenome:
    """The agent exactly as it worked. Refuses if the trace that holds it was changed."""
    name = CREATED + name.removeprefix(CREATED)
    made: dict[str, dict[str, Any]] = {
        str(e.payload.get("agent")): e.payload for e in store.events(run_id) if e.type == "agent.created"
    }
    if name not in made:
        there = ", ".join(made) or "none"
        raise ContractError(f"run {run_id} did not create an agent {name!r}; it created: {there}")
    report = store.verify_chain(run_id)
    if not report.ok:
        raise ContractError(
            f"the trace of run {run_id} was changed ({report.reason}); its agents can't be kept"
        )
    try:
        genome = AgentGenome.model_validate_json(json.dumps(made[name]["genome"]))
    except (ValidationError, KeyError):
        raise ContractError(f"the text of {name!r} in run {run_id} is not a valid agent") from None
    if genome.name != name or content_hash(genome) != made[name].get("agent_hash"):
        raise ContractError(f"the text of {name!r} in run {run_id} does not match its recorded hash")
    return genome


def renamed(genome: AgentGenome, name: str) -> AgentGenome:
    """The same agent under an ordinary name."""
    if name.startswith(CREATED):
        raise ContractError(
            f"choose a name without {CREATED!r}: that is only for agents created while ORBIS runs"
        )
    try:
        return AgentGenome.model_validate({**document_data(genome), "name": name})
    except ValidationError as exc:
        raise ContractError(f"{name!r} can't be an agent's name: {exc.errors()[0]['msg']}") from None


def named_in(policy: HarnessPolicy, name: str) -> bool:
    """Whether the policy says anything about an agent of this name. Permissions go by name, so a kept agent
    with that name would get another agent's."""

    def mentions(value: Any) -> bool:
        if isinstance(value, dict):
            return any(mentions(k) or mentions(v) for k, v in value.items())
        if isinstance(value, list):
            return any(mentions(v) for v in value)
        return bool(value == name)

    return mentions(document_data(policy))


class _Dumper(yaml.SafeDumper):
    pass


def _text(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value else None)


_Dumper.add_representer(str, _text)


def as_file(genome: AgentGenome, run_id: str) -> str:
    """The text of the agent file, with the instructions readable as they are."""
    data = genome.model_dump(mode="json", exclude_defaults=True)
    body = yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)
    origin = re.sub(r"[^A-Za-z0-9_-]", "?", run_id)
    return f"# Created by a planner in run {origin}, and kept by a person.\n{body}"


def save(genome: AgentGenome, text: str, path: Path) -> None:
    """Never replaces a file, and leaves none that isn't exactly this agent."""
    try:
        with path.open("x", encoding="utf-8", newline="\n") as out:
            out.write(text)
    except FileExistsError:
        raise ContractError(f"{path} exists already; choose a new file with --out") from None
    except OSError as exc:
        raise ContractError(f"cannot write {path}: {exc.strerror or exc}") from None
    try:
        same = load_genome(path) == genome
    except ContractError:
        same = False
    if not same:
        path.unlink()
        raise ContractError(f"{path} would not be the same agent, so it was not kept")
