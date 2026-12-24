"""The three declarative objects that drive a run, and the suite that compares two agents.

- ``TaskContract``  : what must be done, what is allowed, limits, and how success is verified.
- ``AgentGenome``   : a portable, versioned definition of an agent.
- ``HarnessPolicy`` : the operator's hard boundaries. Task and genome files can only narrow them.
- ``Suite``         : the tasks on which two versions of an agent are compared, and the rule for "better".

All are validated strictly: unknown fields are errors, so a typo can never silently disable a
safety setting.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from . import skills as skill_files
from .errors import ContractError
from .paths import normalize_relative_path, normalize_write_path
from .pricing import DEFAULT_PRICES
from .schemas import compile_schema

MAX_CONTRACT_FILE_BYTES = 2_000_000
MAX_PATTERN_CHARS = 500  # file_matches: long patterns are hard to review and easier to make pathological
MAX_VERIFIER_SCHEMA_BYTES = 100_000
DEFAULT_PROJECT_MAX_FILES = 5_000


def _is_none(value: Any) -> bool:
    # Fields added after a document format was first used are left out of the stored (and hashed) form
    # while unset, so documents that don't use them keep the hash they always had.
    return value is None


RelPath = Annotated[str, AfterValidator(normalize_relative_path)]
# A folder ('docs/', with the slash) or a single file ('CHANGELOG.md') the agent may write.
WritePath = Annotated[str, AfterValidator(normalize_write_path)]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
MCP_PREFIX = "mcp__"


def _check_tool_name(name: str) -> str:
    if name.startswith(MCP_PREFIX) and split_mcp_tool_name(name) is None:
        raise ValueError("MCP tool names have the form mcp__<server>__<tool>")
    return name


# Built-in tools are lower-case words; MCP tools are mcp__<server>__<tool> (model APIs forbid dots in names).
ToolName = Annotated[
    str,
    Field(
        pattern=r"^(?:[a-z][a-z0-9_]{0,63}|mcp__[a-z0-9][a-z0-9-]{0,63}__[A-Za-z0-9_-]{1,64})$",
        max_length=64,
    ),
    AfterValidator(_check_tool_name),
]
# An agent's own name. "new:" marks one that a planner created while ORBIS ran (M8). Agent files and policies
# can't use the mark, so a created agent never has a name that somebody gave a permission to.
CREATED = "new:"
AgentName = Annotated[str, Field(pattern=r"^(?:new:)?[a-z0-9][a-z0-9-]{0,63}$")]
McpToolKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
# Memory scopes (M3). In genomes and policy grants: "private" (the agent's own scope) or "project:<name>".
# In the store itself, private scopes carry the agent's name: "private:<agent>" or "project:<name>".
ScopeGrant = Annotated[str, Field(pattern=r"^(?:private|project:[a-z0-9][a-z0-9-]{0,63})$")]
MemoryScope = Annotated[str, Field(pattern=r"^(?:private|project):[a-z0-9][a-z0-9-]{0,63}$")]
EnvName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]


def mcp_tool_name(server: str, tool: str) -> str:
    return f"{MCP_PREFIX}{server}__{tool}"


def split_mcp_tool_name(name: str) -> tuple[str, str] | None:
    """(server, tool) for an ORBIS MCP tool name, else None. Server names cannot contain '_'."""
    if not name.startswith(MCP_PREFIX):
        return None
    server, sep, tool = name[len(MCP_PREFIX) :].partition("__")
    if not (sep and server and tool) or "_" in server or not server[0].isalnum():
        return None
    return server, tool


Autonomy = Literal["supervised", "bounded"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _coerce_version(value: Any) -> Any:
    # Accept `orbis_task: 1` as well as `orbis_task: "1"` in YAML.
    return str(value) if isinstance(value, int) else value


# --------------------------------------------------------------------------------------------- limits


class Limits(_Strict):
    """Optional limits. Unset values fall back to the policy defaults."""

    max_steps: int | None = Field(None, ge=1, description="Maximum model turns.")
    max_tool_calls: int | None = Field(None, ge=0, description="Maximum tool calls.")
    max_tokens: int | None = Field(None, ge=1, description="Maximum input + output tokens.")
    max_cost_usd: float | None = Field(None, ge=0, description="Maximum estimated cost in USD.")
    timeout_seconds: float | None = Field(None, gt=0, description="Wall-clock limit for the run.")
    max_attempts: int | None = Field(
        None, ge=1, description="How many times the agent may try before verification fails."
    )


class ResolvedLimits(_Strict):
    """A complete set of limits (used for policy ceilings/defaults and for a run's effective limits)."""

    max_steps: int = Field(ge=1)
    max_tool_calls: int = Field(ge=0)
    max_tokens: int = Field(ge=1)
    max_cost_usd: float = Field(ge=0)
    timeout_seconds: float = Field(gt=0)
    max_attempts: int = Field(ge=1)


LIMIT_FIELDS: tuple[str, ...] = tuple(ResolvedLimits.model_fields)

DEFAULT_CEILINGS = ResolvedLimits(
    max_steps=50,
    max_tool_calls=100,
    max_tokens=500_000,
    max_cost_usd=2.00,
    timeout_seconds=1800,
    max_attempts=3,
)
DEFAULT_LIMITS = ResolvedLimits(
    max_steps=10,
    max_tool_calls=20,
    max_tokens=100_000,
    max_cost_usd=0.50,
    timeout_seconds=300,
    max_attempts=1,
)

# ------------------------------------------------------------------------------------------ verifiers


class FileExists(_Strict):
    type: Literal["file_exists"]
    path: RelPath


class FileAbsent(_Strict):
    type: Literal["file_absent"]
    path: RelPath


class FileContains(_Strict):
    type: Literal["file_contains"]
    path: RelPath
    text: str = Field(min_length=1)


class FileEquals(_Strict):
    type: Literal["file_equals"]
    path: RelPath
    expected: str
    normalize: bool = Field(
        True,
        description="Treat CRLF as LF and ignore trailing whitespace at the end of the file.",
    )


class FileContainsAll(_Strict):
    type: Literal["file_contains_all"]
    path: RelPath
    texts: list[Annotated[str, Field(min_length=1, max_length=10_000)]] = Field(
        min_length=1, max_length=1000, description="Every one of these must appear in the file."
    )


class FileMatches(_Strict):
    type: Literal["file_matches"]
    path: RelPath
    pattern: str = Field(
        min_length=1,
        max_length=MAX_PATTERN_CHARS,
        description="A Python regular expression that must match somewhere in the file. Use inline flags "
        "such as (?m) or (?i) if needed. The check runs in a separate process with a time limit.",
    )

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"not a valid regular expression: {exc}") from None
        return value


class JsonMatchesSchema(_Strict):
    # The field is called "schema" in task files; pydantic models already have a `schema` attribute.
    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)

    type: Literal["json_schema"]
    path: RelPath
    schema_: dict[str, Any] = Field(
        alias="schema",
        description="A JSON Schema (2020-12 unless it says otherwise) the file must match. References to "
        "other schemas are never downloaded.",
    )

    @field_validator("schema_")
    @classmethod
    def _valid_schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        compile_schema(value, max_bytes=MAX_VERIFIER_SCHEMA_BYTES, what="the verifier's schema")
        return value


class FilesUnchanged(_Strict):
    type: Literal["files_unchanged"]
    paths: list[RelPath] | None = Field(
        None,
        exclude_if=_is_none,
        min_length=1,
        max_length=1000,
        description="These files must be byte-identical to how they were when the run started. A file "
        "that did not exist then must still not exist. Leave out to mean every file outside the task's "
        "write_paths.",
    )

    @field_validator("paths")
    @classmethod
    def _unique(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and len({p.casefold() for p in value}) != len(value):
            raise ValueError("each path may be listed only once")
        return value


class ProgramCase(_Strict):
    input: str = Field("", max_length=100_000, description="What the program is given to read (stdin).")
    output: str = Field(
        max_length=100_000,
        description="What it must print. Line endings and empty space at the end don't count.",
    )


class ProgramOutput(_Strict):
    """Run a Python program from the workspace in the sandbox and compare what it prints (M9). Every case gets
    a fresh copy of the files, and what the program writes there is thrown away."""

    type: Literal["program_output"]
    path: RelPath = Field(pattern=r"\.py$", description="The Python program.")
    cases: list[ProgramCase] = Field(min_length=1, max_length=20)


REVIEW_FOLDER = "orbis-review"  # where a reviewer writes its verdict, so no reviewed file may be there


class AgentReview(_Strict):
    """Another agent judges files against criteria (M4). Weaker evidence than the machine checks, so a task
    can't rely on it alone, and the harness (never the reviewed agent) starts it, after they have passed."""

    type: Literal["agent_review"]
    agent: Slug = Field(description="An agent from the operator's team.agents.")
    paths: list[RelPath] = Field(
        min_length=1, max_length=20, description="The files to review. The reviewer sees only these."
    )
    criteria: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(
        min_length=1, max_length=20, description="What must be true of the files."
    )

    @field_validator("paths")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len({p.casefold() for p in value}) != len(value):
            raise ValueError("each path may be listed only once")
        if any(p.split("/")[0].casefold() == REVIEW_FOLDER for p in value):
            raise ValueError(f"files in {REVIEW_FOLDER}/ can't be reviewed: the verdict is written there")
        return value


VerifierSpec = Annotated[
    FileExists
    | FileAbsent
    | FileContains
    | FileEquals
    | FileContainsAll
    | FileMatches
    | JsonMatchesSchema
    | FilesUnchanged
    | ProgramOutput
    | AgentReview,
    Field(discriminator="type"),
]

# ------------------------------------------------------------------------------------------- task


class InputFile(_Strict):
    """A file placed in the workspace before the agent starts. Content is inline on purpose: a task file
    can never pull arbitrary files from the host into a model prompt."""

    path: RelPath
    content: str = Field(max_length=1_000_000)


class ProjectSource(_Strict):
    """Start from a copy of a real folder. The folder itself is named in the operator policy
    (``project_roots``), so a task file never contains a path on your computer and cannot pick one."""

    root: Slug = Field(description="The name of a project_roots entry in the operator policy.")
    folder: RelPath | None = Field(None, description="A sub-folder of that root; leave out for the root.")


class TaskContract(_Strict):
    orbis_task: Literal["1"]
    task_id: Slug | None = None
    parent_task_id: Slug | None = None
    objective: str = Field(min_length=1, max_length=4000)
    deliverables: list[RelPath] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(
        default_factory=list,
        description="Human-readable criteria shown to the agent. Verifiers are not shown.",
    )
    inputs: list[InputFile] = Field(default_factory=list)
    project: ProjectSource | None = Field(
        None,
        exclude_if=_is_none,
        description="Start from a copy of a real folder instead of inline input files.",
    )
    write_paths: list[WritePath] | None = Field(
        None,
        exclude_if=_is_none,
        min_length=1,
        max_length=100,
        description="If set, the agent may write only these folders ('docs/') and files ('CHANGELOG.md'). "
        "Required with project.",
    )
    memory_scope: list[ScopeGrant] | None = Field(
        None,
        exclude_if=_is_none,
        min_length=1,
        max_length=20,
        description="If set, the run may use only these of the agent's memory scopes ('private', "
        "'project:<name>'). It can narrow the agent's scopes, never add to them.",
    )
    allowed_tools: list[ToolName] = Field(default_factory=list)
    autonomy: Autonomy = "supervised"
    limits: Limits = Limits()
    verification: list[VerifierSpec] = Field(
        min_length=1, description="Machine checks run by the harness. At least one is required."
    )

    @field_validator("orbis_task", mode="before")
    @classmethod
    def _coerce_version_field(cls, value: Any) -> Any:
        return _coerce_version(value)

    @model_validator(mode="after")
    def _unique_inputs(self) -> TaskContract:
        paths = [i.path for i in self.inputs]
        if len(paths) != len(set(paths)):
            raise ValueError("inputs contain the same path more than once")
        if self.memory_scope is not None and len(set(self.memory_scope)) != len(self.memory_scope):
            raise ValueError("memory_scope lists the same scope more than once")
        return self

    @model_validator(mode="after")
    def _project_rules(self) -> TaskContract:
        if self.project is not None:
            if self.inputs:
                raise ValueError("a task starts either from a project folder or from inputs, not both")
            if self.write_paths is None:
                raise ValueError("a project task must list write_paths: the only places the agent may write")
        if self.write_paths is None and any(
            isinstance(v, FilesUnchanged) and v.paths is None for v in self.verification
        ):
            raise ValueError(
                "files_unchanged without paths means 'everything outside write_paths'; set write_paths"
            )
        return self

    @model_validator(mode="after")
    def _review_is_never_alone(self) -> TaskContract:
        if all(isinstance(v, AgentReview) for v in self.verification):
            raise ValueError(
                "agent_review is one model's opinion, so it can't be the only check; add a verifier that "
                "checks the files themselves"
            )
        return self


# ----------------------------------------------------------------------------------------- genome


class ModelSpec(_Strict):
    provider: Slug
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
    max_output_tokens: int = Field(16_000, ge=1, le=128_000)
    options: dict[str, str | int | float | bool] = Field(
        default_factory=dict, description="Provider-specific options, interpreted by the adapter."
    )


class Evaluation(_Strict):
    min_verifiers: int = Field(1, ge=1)


class Skill(_Strict):
    """Instructions shared by several agents. In an agent file: ``path`` and ``sha256``. Once loaded, and in
    everything a run stores, the text itself takes the place of the path."""

    path: str | None = Field(
        None,
        exclude=True,
        min_length=1,
        max_length=500,
        description="The skill's folder, relative to the agent file. It holds a SKILL.md.",
    )
    sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$", description="Of the text you read and accepted; see `orbis skill`."
    )
    text: str | None = Field(None, description="The text of SKILL.md. Use path instead, except in a copy.")

    @model_validator(mode="after")
    def _the_accepted_text(self) -> Skill:
        if self.text is None:
            raise ValueError("a skill's path works only in an agent file that is loaded from disk")
        skill_files.parse(self.text)
        if skill_files.sha256(self.text) != self.sha256:
            raise ValueError(
                "this skill is not the text that was accepted. Read it with `orbis skill`, which also shows "
                "the new sha256"
            )
        return self

    @property
    def content(self) -> skill_files.SkillText:
        assert self.text is not None
        return skill_files.parse(self.text)


class AgentGenome(_Strict):
    orbis_genome: Literal["1"]
    name: AgentName
    version: str = Field(pattern=r"^\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?$")
    purpose: str = Field(min_length=1, max_length=4000)
    instructions: str = Field("", max_length=20_000)
    skills: list[Skill] = Field(
        default_factory=list, max_length=skill_files.MAX_SKILLS, exclude_if=lambda v: not v
    )
    model: ModelSpec
    tools: list[ToolName] = Field(default_factory=list)
    memory_scope: Literal["none"] | list[ScopeGrant] = Field(
        "none",
        description="Memory scopes this agent asks for: 'none', or a list of 'private' and "
        "'project:<name>'. The operator's policy must also grant them (memory.agents).",
    )
    autonomy: Autonomy = "supervised"
    limits: Limits = Limits()
    evaluation: Evaluation = Evaluation()

    @field_validator("orbis_genome", mode="before")
    @classmethod
    def _coerce_version_field(cls, value: Any) -> Any:
        return _coerce_version(value)

    @field_validator("memory_scope")
    @classmethod
    def _scopes_listed_once(cls, value: str | list[str]) -> str | list[str]:
        if isinstance(value, list) and (not value or len(set(value)) != len(value)):
            raise ValueError("memory_scope must be 'none' or a list of different scopes")
        return value

    @field_validator("skills")
    @classmethod
    def _different_skills(cls, value: list[Skill]) -> list[Skill]:
        if len({s.content.name for s in value}) != len(value):
            raise ValueError("two skills have the same name")
        return value

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"


# ----------------------------------------------------------------------------------------- policy


class Price(_Strict):
    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)


BUILT_IN_PROVIDERS = frozenset({"anthropic", "scripted"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


class Endpoint(_Strict):
    """A model server that speaks the OpenAI-compatible chat completions format (Ollama, vLLM, LM Studio,
    llama.cpp, OpenAI itself). Endpoints are declared only here, in the operator policy, so a task or
    agent file can never send data to a server the operator did not choose."""

    kind: Literal["openai_compatible"]
    base_url: str = Field(
        pattern=r"^https?://[^\s/?#]+(/[^\s?#]*)?$",
        description="Base URL up to and including the API version, e.g. http://localhost:11434/v1",
    )
    api_key_env: str | None = Field(
        None,
        pattern=r"^[A-Z_][A-Z0-9_]{0,63}$",
        description="Name of the environment variable holding the API key (never the key itself).",
    )
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    allow_insecure_http: bool = Field(
        False, description="Allow plain http to a host other than this computer (traffic is unencrypted)."
    )
    max_retries: int = Field(2, ge=0, le=5)

    @model_validator(mode="after")
    def _http_only_for_loopback(self) -> Endpoint:
        scheme, rest = self.base_url.split("://", 1)
        host = rest.split("/", 1)[0].lower()
        host = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
        if scheme == "http" and host not in _LOOPBACK_HOSTS and not self.allow_insecure_http:
            raise ValueError(
                "plain http is only allowed to this computer (localhost); use https, or set "
                "allow_insecure_http: true if you accept unencrypted traffic"
            )
        return self


class McpToolApproval(_Strict):
    """The operator's approval of one MCP tool. Only approved tools exist for agents."""

    pin: str = Field(
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Fingerprint of the tool's name, description and input schema, as shown by "
        "'orbis mcp tools <server>'. If the server changes the tool, it is refused until re-approved.",
    )
    risk: Literal["low", "sensitive"] = Field(
        "sensitive",
        description="Only the operator can mark a tool 'low' risk (for example, read-only tools). What the "
        "server says about its own tools is never trusted.",
    )
    timeout_seconds: float = Field(30.0, gt=0, le=600)


class McpServer(_Strict):
    """A local MCP server, started by ORBIS over stdio. It runs with your user account's permissions:
    ORBIS controls which of its tools are called, not what the program does internally."""

    transport: Literal["stdio"] = "stdio"
    command: list[str] = Field(
        min_length=1,
        description="Program and arguments. '{python}' as the program means the Python running ORBIS.",
    )
    cwd: str | None = Field(None, description="Working folder for the server (default: where ORBIS runs).")
    env: dict[EnvName, str] = Field(
        default_factory=dict, description="Extra environment variables (plain values, not secrets)."
    )
    pass_env: list[EnvName] = Field(
        default_factory=list,
        description="Names of variables copied from your environment (for example a token). Their "
        "values are redacted from every trace. Nothing else from your environment is passed, apart from "
        "basic system variables such as PATH.",
    )
    protocol: Literal["auto", "2026-07-28", "2025-11-25"] = "auto"
    startup_timeout_seconds: float = Field(20.0, gt=0, le=300)
    tools: dict[McpToolKey, McpToolApproval] = Field(
        default_factory=dict, description="Approved tools, keyed by the server's own tool name."
    )


class McpServeSettings(_Strict):
    """``orbis mcp serve`` (M2.5): what a caller of ORBIS's own MCP server may use. The caller is untrusted:
    it picks one of these agents by name and sends a Task Contract; everything else stays the operator's."""

    agents: dict[Slug, str] = Field(
        min_length=1,
        description="The only agents a caller can choose: name -> agent genome file (relative paths are "
        "relative to the policy file's folder).",
    )
    project_roots: list[Slug] = Field(
        default_factory=list,
        description="Names from project_roots that a caller may start from. Default: none, because what a "
        "run reads can come back to the caller in its deliverables.",
    )
    max_runs: int = Field(20, ge=1, le=10_000, description="Most runs per server session.")
    max_total_cost_usd: float = Field(
        1.0,
        ge=0,
        description="Most estimated cost per server session, across all runs. Each run's worst-case budget "
        "is checked against what is left before it starts.",
    )
    max_result_chars: int = Field(
        50_000, ge=0, le=1_000_000, description="Most characters of deliverables returned to the caller."
    )

    @field_validator("agents")
    @classmethod
    def _paths_given(cls, value: dict[str, str]) -> dict[str, str]:
        for name, path in value.items():
            if not path.strip():
                raise ValueError(f"agent {name!r} needs a genome file path")
        return value


class A2ACaller(_Strict):
    """One program that may call ORBIS over A2A (M6), and everything it may use."""

    token_env: str = Field(
        pattern=r"^[A-Z_][A-Z0-9_]{0,63}$",
        description="The environment variable that holds this caller's token (at least 32 characters).",
    )
    agents: dict[Slug, str] = Field(
        min_length=1,
        description="The only agents this caller can choose: name -> agent genome file (relative paths are "
        "relative to the policy file's folder).",
    )
    max_runs: int = Field(20, ge=1, le=1000, description="Most runs until the server is stopped.")
    max_total_cost_usd: float = Field(
        1.0,
        ge=0,
        description="Most estimated cost until the server is stopped. Each run's worst case is checked "
        "against what is left before it starts.",
    )
    max_result_chars: int = Field(
        50_000, ge=0, le=1_000_000, description="Most characters of deliverables returned for one task."
    )

    @field_validator("agents")
    @classmethod
    def _paths_given(cls, value: dict[str, str]) -> dict[str, str]:
        for name, path in value.items():
            if not path.strip():
                raise ValueError(f"agent {name!r} needs a genome file path")
        return value


class A2AServerSettings(_Strict):
    """``orbis a2a serve`` (M6). The server listens on this computer only (127.0.0.1); that is fixed in the
    code, so there is no setting for it."""

    port: int = Field(8650, ge=1024, le=65535)
    callers: dict[Slug, A2ACaller] = Field(min_length=1, description="Who may call: name -> what it may use.")

    @model_validator(mode="after")
    def _own_tokens(self) -> A2AServerSettings:
        names = [c.token_env.upper() for c in self.callers.values()]
        if len(set(names)) != len(names):
            raise ValueError("every caller needs its own token_env")
        return self


class MemoryGrant(_Strict):
    """Which memory scopes one agent may read and write (M3)."""

    read: list[ScopeGrant] = Field(
        default_factory=list, description="Scopes the agent may list, search and read."
    )
    write: list[ScopeGrant] = Field(
        default_factory=list,
        description="Scopes the agent may store in. Each must also be readable: storing tells an agent "
        "whether the content was already there, which is a way of reading (T41).",
    )

    @model_validator(mode="after")
    def _write_needs_read(self) -> MemoryGrant:
        for name in ("read", "write"):
            values = getattr(self, name)
            if len(set(values)) != len(values):
                raise ValueError(f"memory {name} scopes are listed more than once")
        unreadable = sorted(set(self.write) - set(self.read))
        if unreadable:
            raise ValueError(f"memory write scopes {unreadable} must also be in read")
        return self


class MemorySettings(_Strict):
    """The memory store (M3): size limits, who may use which scope, and how risky storing is."""

    max_scope_bytes: int = Field(
        200_000_000,
        ge=1,
        le=10**12,
        description="Most counted bytes per scope: stored pieces (after dedup and compression) plus every "
        "name, its provenance and its manifest rows, so identical content under many names still counts.",
    )
    max_scope_items: int = Field(
        100_000, ge=1, le=10_000_000, description="Most stored versions (of all items together) per scope."
    )
    max_item_bytes: int = Field(10_000_000, ge=1, le=1 << 30, description="Largest single item, in bytes.")
    max_read_chars: int = Field(
        20_000, ge=1, le=1_000_000, description="Most characters one memory_read returns to an agent."
    )
    store_risk: Literal["sensitive", "low"] = Field(
        "sensitive",
        description="'sensitive' (default): a person approves each memory_store, and bounded runs can't "
        "store. 'low': agents store without asking (memory poisoning, T40).",
    )
    agents: dict[Slug, MemoryGrant] = Field(
        default_factory=dict, description="Agent name -> the memory scopes it may use. Default: none."
    )

    @model_validator(mode="after")
    def _item_fits_scope(self) -> MemorySettings:
        if self.max_item_bytes > self.max_scope_bytes:
            raise ValueError("memory.max_item_bytes is larger than memory.max_scope_bytes")
        return self


class TeamSettings(_Strict):
    """Agent teams (M4): which agents can be used as helpers or reviewers, and who may use whom."""

    agents: dict[Slug, str] = Field(
        min_length=1,
        description="The registry: name -> agent genome file (relative paths are relative to the policy "
        "file's folder). The name must be the genome's own name.",
    )
    delegates: dict[Slug, list[Slug]] = Field(
        default_factory=dict,
        description="Agent name -> the registered agents it may hand work to. Default: nobody.",
    )
    max_runs: int = Field(
        8, ge=1, le=100, description="Most child runs under one root task, reviews included."
    )
    max_depth: int = Field(
        1, ge=1, le=5, description="How deep a chain of helpers may go. 1: helpers can't have helpers."
    )
    max_share: float = Field(
        0.8,
        gt=0,
        lt=1,
        description="Most of what its parent has left (turns, tool calls, tokens, cost, time) that one "
        "child may be given.",
    )

    @model_validator(mode="after")
    def _known_agents(self) -> TeamSettings:
        for name, path in self.agents.items():
            if not path.strip():
                raise ValueError(f"team agent {name!r} needs a genome file path")
        for caller, helpers in self.delegates.items():
            if len(set(helpers)) != len(helpers):
                raise ValueError(f"team.delegates.{caller} lists an agent more than once")
            if caller in helpers:
                raise ValueError(f"team.delegates.{caller} lists itself; an agent can't be its own helper")
            unknown = sorted(set(helpers) - set(self.agents))
            if unknown:
                raise ValueError(f"team.delegates.{caller} names {unknown}, which are not in team.agents")
        return self


class GenesisTemplate(_Strict):
    """What every created agent is made from. Its creator can't go beyond it."""

    model: ModelSpec
    tools: list[ToolName] = Field(
        default_factory=lambda: ["read_file", "write_file"],
        min_length=1,
        description="The most tools a created agent can have. Only low-risk ones, and no memory.",
    )


class GenesisSettings(_Strict):
    """Agent Genesis (M8): which agents may create others, and how far that may go."""

    planners: list[Slug] = Field(min_length=1, description="The agents that may use create_team.")
    template: GenesisTemplate
    max_agents: int = Field(
        12, ge=1, le=100, description="Most child runs under one root task, corrections and reviews included."
    )
    max_parallel: int = Field(3, ge=1, le=16, description="Most agents working at the same time.")
    max_share: float = Field(
        0.7, gt=0, lt=1, description="Most of what the planner has left that one round of agents may use."
    )
    ask_first: bool = Field(
        True, description="Show a person every team, with its new agents' instructions, before it starts."
    )
    max_questions: int = Field(
        0,
        ge=0,
        le=10,
        exclude_if=lambda v: v == 0,
        description="Questions each agent of a team may ask those whose work it builds on (M11). 0: none.",
    )
    ask_planner: bool = Field(
        False,
        exclude_if=lambda v: not v,
        description="Every agent of a team may ask the planner too, out of the same max_questions.",
    )

    @model_validator(mode="after")
    def _some_questions(self) -> GenesisSettings:
        if self.ask_planner and not self.max_questions:
            raise ValueError("ask_planner needs max_questions of 1 or more")
        return self


class SandboxSettings(_Strict):
    """The sandbox (M9): a closed box in which agents' Python programs run."""

    run_risk: Literal["sensitive", "low"] = Field(
        "sensitive",
        description="'sensitive' (default): a person sees each program and approves it before it runs, and "
        "bounded runs can't use run_python. 'low': agents run programs in the box without asking.",
    )
    max_seconds: float = Field(10.0, gt=0, le=600, description="Longest time for one program.")
    max_memory_mb: int = Field(256, ge=64, le=4000, description="Most memory for one program.")


def _default_prices() -> dict[str, Price]:
    return {k: Price(input_per_mtok=i, output_per_mtok=o) for k, (i, o) in DEFAULT_PRICES.items()}


class HarnessPolicy(_Strict):
    """Operator-controlled boundaries. Loaded once at start-up; no tool can modify it."""

    orbis_policy: Literal["1"] = "1"
    ceilings: ResolvedLimits = DEFAULT_CEILINGS
    defaults: ResolvedLimits = DEFAULT_LIMITS
    allowed_tools: list[ToolName] | None = Field(
        None, description="If set, only these registered tools may ever be granted."
    )
    allowed_providers: list[Slug] = Field(default_factory=lambda: ["anthropic", "scripted"])
    max_file_bytes: int = Field(1_000_000, ge=1)
    workspace_quota_bytes: int = Field(10_000_000, ge=1)
    max_tool_output_chars: int = Field(50_000, ge=100)
    prices: dict[str, Price] = Field(
        default_factory=_default_prices,
        description="Keys are 'provider/model', or 'provider/*' for every model of a provider.",
    )
    endpoints: dict[Slug, Endpoint] = Field(
        default_factory=dict,
        description="Extra model providers by name; an agent genome selects one with model.provider.",
    )
    approval_timeout_seconds: float = Field(
        600.0,
        gt=0,
        le=86_400,
        description="How long a sensitive tool call waits for a person before it is denied.",
    )
    mcp_servers: dict[Slug, McpServer] = Field(
        default_factory=dict,
        description="Local MCP servers whose approved tools agents may be granted, as mcp__<server>__<tool>.",
    )
    project_roots: dict[Slug, str] = Field(
        default_factory=dict,
        exclude_if=lambda v: not v,
        description="Real folders that tasks may start from, by name. A task names one with project.root "
        "and always works on a copy.",
    )
    project_max_files: int = Field(
        DEFAULT_PROJECT_MAX_FILES,
        ge=1,
        exclude_if=lambda v: v == DEFAULT_PROJECT_MAX_FILES,
        description="Most files a project copy may have.",
    )
    mcp_server: McpServeSettings | None = Field(
        None,
        exclude_if=_is_none,
        description="Settings for `orbis mcp serve`, ORBIS's own MCP server. Without them it won't start.",
    )
    a2a_server: A2AServerSettings | None = Field(
        None,
        exclude_if=_is_none,
        description="Settings for `orbis a2a serve` (M6). Without them it won't start.",
    )
    memory: MemorySettings | None = Field(
        None,
        exclude_if=_is_none,
        description="The memory store's limits and grants (M3). Without it, no agent may use memory.",
    )
    team: TeamSettings | None = Field(
        None,
        exclude_if=_is_none,
        description="Agent teams (M4): the registry and who may use whom. Without it, no agent may delegate "
        "and no task may ask for a review.",
    )
    genesis: GenesisSettings | None = Field(
        None,
        exclude_if=_is_none,
        description="Agents that create agents (M8). Without it, no agent may create others.",
    )
    sandbox: SandboxSettings | None = Field(
        None,
        exclude_if=_is_none,
        description="Running agents' Python programs in a closed box (M9; install it with `orbis sandbox "
        "install`). Without it, no program of an agent ever runs.",
    )
    secret_env_vars: list[str] = Field(
        default_factory=lambda: [
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "OPENAI_API_KEY",
        ]
    )

    @field_validator("orbis_policy", mode="before")
    @classmethod
    def _coerce_version_field(cls, value: Any) -> Any:
        return _coerce_version(value)

    @field_validator("prices", mode="before")
    @classmethod
    def _merge_prices(cls, value: Any) -> Any:
        # Operator entries extend or override the built-in table instead of replacing it.
        if isinstance(value, dict):
            merged: dict[str, Any] = dict(_default_prices())
            merged.update(value)
            return merged
        return value

    @field_validator("project_roots")
    @classmethod
    def _absolute_roots(cls, value: dict[str, str]) -> dict[str, str]:
        for name, folder in value.items():
            if not folder.strip() or not Path(folder).is_absolute():
                raise ValueError(f"project root {name!r} must be an absolute folder path")
        return value

    @field_validator("endpoints")
    @classmethod
    def _endpoint_names(cls, value: dict[str, Endpoint]) -> dict[str, Endpoint]:
        clash = sorted(set(value) & BUILT_IN_PROVIDERS)
        if clash:
            raise ValueError(f"endpoint names {clash} are reserved for built-in providers")
        return value

    @field_validator("mcp_servers")
    @classmethod
    def _mcp_names_fit(cls, value: dict[str, McpServer]) -> dict[str, McpServer]:
        for server, spec in value.items():
            for tool in spec.tools:
                full = mcp_tool_name(server, tool)
                if len(full) > 64:
                    raise ValueError(
                        f"tool name {full!r} is longer than 64 characters; use a shorter server name"
                    )
        return value

    @model_validator(mode="after")
    def _defaults_within_ceilings(self) -> HarnessPolicy:
        for name in LIMIT_FIELDS:
            if getattr(self.defaults, name) > getattr(self.ceilings, name):
                raise ValueError(f"defaults.{name} is above ceilings.{name}")
        if self.mcp_server is not None:
            unknown = sorted(set(self.mcp_server.project_roots) - set(self.project_roots))
            if unknown:
                raise ValueError(f"mcp_server.project_roots names {unknown}, which are not in project_roots")
        return self

    def price_table(self) -> dict[str, tuple[float, float]]:
        return {k: (p.input_per_mtok, p.output_per_mtok) for k, p in self.prices.items()}

    def secret_names(self) -> list[str]:
        """Every environment variable whose value must be redacted: the configured list, each endpoint's
        API key variable, every variable passed to an MCP server, and every A2A caller's token."""
        names = list(self.secret_env_vars)
        extra = [e.api_key_env for e in self.endpoints.values() if e.api_key_env]
        extra += [n for s in self.mcp_servers.values() for n in s.pass_env]
        extra += [c.token_env for c in self.a2a_server.callers.values()] if self.a2a_server else []
        for name in extra:
            if name not in names:
                names.append(name)
        return names


# ------------------------------------------------------------------------------------------ comparing


class Suite(_Strict):
    """What ``orbis compare`` runs, and when it may call a new version better. Written before the runs."""

    orbis_suite: Literal["1"]
    name: Slug
    tasks: list[str] = Field(
        min_length=1, max_length=50, description="Task contract files, relative to this file."
    )
    practice: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="Other task files, whose runs an agent may study to propose a new version. They "
        "never count in a comparison, and it is never shown the tasks that do.",
    )
    runs: int = Field(5, ge=1, le=100, description="How often each version does each task.")
    max_token_increase: float = Field(
        0.2, ge=0, le=10, description="How many more tokens a better version may use: 0.2 means 20% more."
    )

    @field_validator("orbis_suite", mode="before")
    @classmethod
    def _coerce_version_field(cls, value: Any) -> Any:
        return _coerce_version(value)

    @model_validator(mode="after")
    def _different_names(self) -> Suite:
        # The report and the scripts call a task by its file's name.
        names = [Path(v).stem.lower() for v in [*self.tasks, *self.practice]]
        if not all(names) or len(set(names)) != len(names):
            raise ValueError("the task files need different names")
        return self


# ---------------------------------------------------------------------------------------- helpers


def document_data(obj: BaseModel) -> dict[str, Any]:
    """The canonical JSON-ready form of a validated object: what each run stores and hashes."""
    return obj.model_dump(mode="json")


def hash_document(data: Any) -> str:
    """Stable SHA-256 of a JSON-ready document (sorted keys, no extra whitespace)."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def content_hash(obj: BaseModel) -> str:
    """Stable SHA-256 of a validated object, recorded on every run for reproducibility."""
    return hash_document(document_data(obj))


def _format_validation_error(kind: str, source: str, err: ValidationError) -> str:
    lines = [f"invalid {kind} ({source}):"]
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "(top level)"
        lines.append(f"  - {loc}: {e['msg']}")
    return "\n".join(lines)


def _read_yaml(path: Path) -> Any:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ContractError(f"cannot read {path}: {exc.strerror or exc}") from None
    if size > MAX_CONTRACT_FILE_BYTES:
        raise ContractError(f"{path} is larger than {MAX_CONTRACT_FILE_BYTES} bytes")
    try:
        # safe_load never constructs arbitrary Python objects.
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ContractError(f"{path} is not valid YAML: {exc}") from None
    except UnicodeDecodeError:
        raise ContractError(f"{path} is not UTF-8 text") from None
    except OSError as exc:  # for example a folder
        raise ContractError(f"cannot read {path}: {exc.strerror or exc}") from None
    except (RecursionError, ValueError):  # nested thousands deep, a number with thousands of digits, 31 June
        raise ContractError(f"{path} holds something YAML can't express in Python") from None


_KINDS: dict[str, tuple[str, type[BaseModel]]] = {
    "orbis_task": ("task contract", TaskContract),
    "orbis_genome": ("agent genome", AgentGenome),
    "orbis_policy": ("harness policy", HarnessPolicy),
    "orbis_suite": ("suite", Suite),
}


def parse_document(data: Any, source: str = "<data>") -> TaskContract | AgentGenome | HarnessPolicy | Suite:
    """Validate an already-loaded mapping, detecting its kind from its version key."""
    if not isinstance(data, dict):
        raise ContractError(f"{source}: expected a mapping at the top level")
    for key, (kind, model) in _KINDS.items():
        if key in data:
            try:
                return model.model_validate(data)  # type: ignore[return-value]
            except ValidationError as exc:
                raise ContractError(_format_validation_error(kind, source, exc)) from None
    raise ContractError(
        f"{source}: unknown document; expected one of the keys {', '.join(_KINDS)} at the top level"
    )


def load_document(path: str | Path) -> TaskContract | AgentGenome | HarnessPolicy | Suite:
    p = Path(path)
    return parse_document(_with_skill_texts(_read_yaml(p), p), str(p))


def _with_skill_texts(data: Any, file: Path) -> Any:
    """Read the skills that an agent file names. Only here, so data from anywhere else never opens a file."""
    if not (isinstance(data, dict) and "orbis_genome" in data and isinstance(data.get("skills"), list)):
        return data
    found = []
    for item in data["skills"][: skill_files.MAX_SKILLS + 1]:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            if "text" in item:
                raise ContractError(f"{file}: a skill has a path or a text, not both")
            try:
                text = skill_files.read(file.parent / item["path"])
            except skill_files.SkillError as exc:
                raise ContractError(f"{file}: skill {exc}") from None
            if "sha256" not in item:
                raise ContractError(
                    f"{file}: the skill {item['path']} has no sha256. Read it with `orbis skill`, which "
                    "shows the line to add"
                )
            item = item | {"text": text}
        found.append(item)
    return data | {"skills": found}


def load_task(path: str | Path) -> TaskContract:
    doc = load_document(path)
    if not isinstance(doc, TaskContract):
        raise ContractError(f"{path} is not a task contract (expected 'orbis_task')")
    return doc


def load_genome(path: str | Path) -> AgentGenome:
    doc = load_document(path)
    if not isinstance(doc, AgentGenome):
        raise ContractError(f"{path} is not an agent genome (expected 'orbis_genome')")
    if doc.name.startswith(CREATED):
        raise ContractError(f"{path}: the name {doc.name!r} is only for agents created while ORBIS runs")
    return doc


def load_policy(path: str | Path) -> HarnessPolicy:
    doc = load_document(path)
    if not isinstance(doc, HarnessPolicy):
        raise ContractError(f"{path} is not a harness policy (expected 'orbis_policy')")
    return doc


def load_suite(path: str | Path) -> Suite:
    doc = load_document(path)
    if not isinstance(doc, Suite):
        raise ContractError(f"{path} is not a suite (expected 'orbis_suite')")
    return doc


def json_schema(kind: Literal["task", "genome", "policy", "suite"]) -> dict[str, Any]:
    """JSON Schema for a document kind, so other tools and languages can validate ORBIS files."""
    models: dict[str, type[BaseModel]] = {
        "task": TaskContract,
        "genome": AgentGenome,
        "policy": HarnessPolicy,
        "suite": Suite,
    }
    model = models[kind]
    schema = model.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    return schema
