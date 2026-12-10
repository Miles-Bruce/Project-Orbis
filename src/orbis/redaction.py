"""Secret redaction. Applied to everything before it is written to the run store."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from typing import Any

MIN_SECRET_LENGTH = 8

# Well-known credential shapes, redacted even if they are not in a configured environment variable.
DEFAULT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
)


class Redactor:
    def __init__(
        self,
        secrets: Mapping[str, str] | None = None,
        patterns: Iterable[re.Pattern[str]] = DEFAULT_PATTERNS,
    ) -> None:
        # Longest first, so a secret that contains another secret is replaced whole.
        items = [(n, v) for n, v in (secrets or {}).items() if v and len(v) >= MIN_SECRET_LENGTH]
        self._secrets = sorted(items, key=lambda nv: len(nv[1]), reverse=True)
        self._patterns = tuple(patterns)

    @classmethod
    def from_env(cls, names: Iterable[str]) -> Redactor:
        return cls({name: os.environ.get(name, "") for name in names})

    def text(self, value: str) -> str:
        for name, secret in self._secrets:
            if secret in value:
                value = value.replace(secret, f"[REDACTED:{name}]")
        for pattern in self._patterns:
            value = pattern.sub("[REDACTED]", value)
        return value

    def value(self, obj: Any) -> Any:
        """Redact every string inside nested dicts/lists/tuples."""
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {k: self.value(v) for k, v in obj.items()}
        if isinstance(obj, list | tuple):
            return [self.value(v) for v in obj]
        return obj
