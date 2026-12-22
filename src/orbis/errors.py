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


class MemoryStoreError(OrbisError):
    """The memory store refused or could not complete an operation."""


class MemoryNotFound(MemoryStoreError):
    """No item with that name (and version) in that scope. Says nothing about other scopes."""


class MemoryCorruption(MemoryStoreError):
    """Stored data failed a hash or size check. Wrong data is never returned."""


class MemoryQuotaExceeded(MemoryStoreError):
    """Storing would go over a size limit (per item or per scope)."""


class SecretRefused(MemoryStoreError):
    """The content contains a secret the policy names, or something shaped like an API key."""
