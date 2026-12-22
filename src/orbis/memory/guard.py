"""Keeping secrets out of memory (M3, threat T44, D-021).

Memory outlives a run and is read back into later prompts, so a key stored by mistake would keep leaking.
Before anything is stored, the content is checked for:

1. the **values of the secrets the operator's policy names** (``secret_env_vars``, endpoint keys, MCP server
   variables), as traces are redacted; and
2. **common API-key and credential shapes**, even if the policy doesn't name them.

A match refuses the whole store. The refusal says which *kind* of secret was found, never the secret.

Honest limits: a shape check can't recognise every secret (a password looks like any other word), and once
in a while it will refuse harmless text that happens to look like a key. The checks look at the raw bytes,
so text in an unusual encoding (UTF-16, base64 of a key) is not recognised.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from ..errors import SecretRefused

MIN_SECRET_LENGTH = 8  # the same rule as trace redaction: shorter values would match too much

# (description, pattern). Each pattern is anchored on a prefix the issuer documents, plus enough characters
# that ordinary words don't match.
CREDENTIAL_SHAPES: tuple[tuple[str, re.Pattern[bytes]], ...] = (
    ("an Anthropic API key", re.compile(rb"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("an OpenAI API key", re.compile(rb"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}")),
    ("a GitHub token", re.compile(rb"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}")),
    ("a GitHub fine-grained token", re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{40,}")),
    ("a GitLab token", re.compile(rb"\bglpat-[A-Za-z0-9_\-]{20,}")),
    ("a Slack token", re.compile(rb"\bxox[abposr]-[A-Za-z0-9\-]{10,}")),
    ("a Stripe secret key", re.compile(rb"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("a Hugging Face token", re.compile(rb"\bhf_[A-Za-z0-9]{30,}")),
    ("an AWS access key ID", re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("a Google API key", re.compile(rb"\bAIza[0-9A-Za-z_\-]{35}")),
    (
        "a JSON Web Token",
        re.compile(rb"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    ),
    ("a private key", re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
)


def find_secrets(data: bytes, named: Mapping[str, str] | None = None) -> list[str]:
    """What kinds of secret ``data`` contains, as readable descriptions (never the secret itself)."""
    found: list[str] = []
    for name, value in sorted((named or {}).items()):
        if value and len(value) >= MIN_SECRET_LENGTH and value.encode("utf-8") in data:
            found.append(f"the value of {name}")
    found += [description for description, pattern in CREDENTIAL_SHAPES if pattern.search(data)]
    return found


def check_no_secrets(data: bytes, named: Mapping[str, str] | None = None) -> None:
    """Raise ``SecretRefused`` if ``data`` contains a named secret or something shaped like a key."""
    found = find_secrets(data, named)
    if found:
        raise SecretRefused(
            f"refused: the content contains {', '.join(found)}. ORBIS never stores keys or secrets in "
            "memory; remove them and try again"
        )
