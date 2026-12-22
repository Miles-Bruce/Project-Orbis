"""ORBIS: a secure, observable harness for AI agents.

A harness for running AI agents under enforced permissions, budgets, and
independent verification.

Quick start::

    import orbis

    task = orbis.load_task("examples/hello-file/task.yaml")
    agent = orbis.load_genome("examples/hello-file/agent.yaml")
    with orbis.Harness.from_default_config() as harness:
        result = harness.run(task, agent)
    print(result.status, result.run_id)
"""

__version__ = "0.5.0.dev0"

from .approvals import ApprovalDecision, ApprovalRequest, TerminalApprover
from .contracts import (
    AgentGenome,
    HarnessPolicy,
    TaskContract,
    json_schema,
    load_genome,
    load_policy,
    load_task,
)
from .errors import (
    ContractError,
    ModelError,
    OrbisError,
    PolicyViolation,
    WorkspaceError,
)
from .harness import Harness, RunResult
from .models import ModelAdapter, ReplayAdapter, ScriptedAdapter
from .team import AgentRegistry

__all__ = [
    "AgentGenome",
    "AgentRegistry",
    "ApprovalDecision",
    "ApprovalRequest",
    "ContractError",
    "Harness",
    "HarnessPolicy",
    "ModelAdapter",
    "ModelError",
    "OrbisError",
    "PolicyViolation",
    "ReplayAdapter",
    "RunResult",
    "ScriptedAdapter",
    "TaskContract",
    "TerminalApprover",
    "WorkspaceError",
    "__version__",
    "json_schema",
    "load_genome",
    "load_policy",
    "load_task",
]
