"""Exception types. Every error ORBIS raises on purpose derives from OrbisError."""

from __future__ import annotations


class OrbisError(Exception):
    """Base class for all ORBIS errors."""


class ContractError(OrbisError):
    """A task, genome, or policy file is malformed or invalid."""


class PolicyViolation(OrbisError):
    """A valid request was refused by governance (ceilings, unknown tools, unknown prices, ...)."""


class WorkspaceError(OrbisError):
    """A path or file operation would break the workspace rules."""


class ToolInputError(OrbisError):
    """Tool arguments failed validation."""


class ModelError(OrbisError):
    """A model adapter could not produce a response."""


class McpError(OrbisError):
    """An MCP server could not be started, misbehaved, or did not answer in time."""


class ReplayDiverged(OrbisError):
    """A replayed run asked for something the recording does not contain. Stops the run."""


class ResumeRefused(OrbisError):
    """A run cannot be resumed safely (wrong status, changed files, changed policy, damaged checkpoint)."""


class StoreError(OrbisError):
    """The run store could not complete an operation."""


class RunNotFound(StoreError):
    """No run matches the given identifier."""
