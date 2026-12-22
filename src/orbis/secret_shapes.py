"""Common credential shapes: the one list ORBIS uses everywhere a key could leak.

Traces, checkpoints, recordings and evidence bundles hide anything shaped like these (``redaction``), error
messages shown on screen or returned to an MCP caller hide them too, and the memory store refuses content
that contains them (``memory.guard``). Keeping one list means a shape added here is covered everywhere.

Each pattern is anchored on a prefix the issuer documents, plus enough characters that ordinary words don't
match. Honest limits: a shape check can't recognise every secret (a password looks like any other word),
and once in a while harmless text will look like a key. Values of the secrets the policy names are handled
separately, by value.
"""

from __future__ import annotations

import re

# (description, regular expression). The descriptions are what refusals and reports show: never the key.
SHAPES: tuple[tuple[str, str], ...] = (
    ("an Anthropic API key", r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    ("an OpenAI API key", r"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}"),
    ("a GitHub token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}"),
    ("a GitHub fine-grained token", r"\bgithub_pat_[A-Za-z0-9_]{40,}"),
    ("a GitLab token", r"\bglpat-[A-Za-z0-9_\-]{20,}"),
    ("a Slack token", r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"),
    ("a Stripe secret key", r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"),
    ("a Hugging Face token", r"\bhf_[A-Za-z0-9]{30,}"),
    ("an AWS access key ID", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("a Google API key", r"\bAIza[0-9A-Za-z_\-]{35}"),
    ("a JSON Web Token", r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    # The whole block, up to its END line (or the end of the text if it was cut off), not just the header.
    (
        "a private key",
        r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
        r"(?:[\s\S]*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----|[\s\S]*)",
    ),
)

TEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple((d, re.compile(p)) for d, p in SHAPES)
BYTES_PATTERNS: tuple[tuple[str, re.Pattern[bytes]], ...] = tuple(
    (d, re.compile(p.encode("ascii"))) for d, p in SHAPES
)


def find_shapes(text: str) -> list[str]:
    """The descriptions of every shape found in ``text``."""
    return [description for description, pattern in TEXT_PATTERNS if pattern.search(text)]
