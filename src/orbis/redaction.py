"""Secret redaction. Applied to everything before it is written to the run store."""

from __future__ import annotations

import os
import re
import threading
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from .secret_shapes import TEXT_PATTERNS

MIN_SECRET_LENGTH = 8
# How many characters a Redactor remembers (texts and their redacted forms). Past the limit it starts
# afresh, which costs time but changes no result. The limit must stay well past the largest
# conversation: checkpoints re-redact the whole conversation, so a cap the conversation outgrows
# means every checkpoint pays full redaction again (measured ~1.5 s per checkpoint at 4M chars).
# Remembered texts are mostly references to strings the conversation already holds.
MAX_REMEMBERED_CHARS = 64_000_000
_BROKEN = re.compile(r"[\ud800-\udfff]")  # half of a surrogate pair: JSON can carry it, UTF-8 can't

# Well-known credential shapes, redacted even if they are not in a configured environment variable. The
# list is shared with on-screen errors and the memory store (secret_shapes).
DEFAULT_PATTERNS: tuple[re.Pattern[str], ...] = tuple(pattern for _, pattern in TEXT_PATTERNS)
_DESCRIPTIONS = {id(pattern): description for description, pattern in TEXT_PATTERNS}


_NOT_ASCII = re.compile(r"[^\x00-\x7f]")


def show_hidden(text: str) -> str:
    """Make invisible formatting characters visible, as ``<U+202E>``. Some of them reorder the text around
    them, so that a person approves or reviews something else than what is there."""
    return _NOT_ASCII.sub(
        lambda m: f"<U+{ord(m[0]):04X}>" if unicodedata.category(m[0]) in ("Cf", "Zl", "Zp") else m[0], text
    )


def valid_unicode(obj: Any) -> Any:
    """Replace what can't be written as UTF-8, in every string and key inside. A model, a tool or a file can
    send ``"\\ud800"`` in JSON; unchanged, it would stop the run where it is hashed, stored or sent."""
    if isinstance(obj, str):
        return _BROKEN.sub("\N{REPLACEMENT CHARACTER}", obj)
    if isinstance(obj, dict):
        return {valid_unicode(k): valid_unicode(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [valid_unicode(v) for v in obj]
    return obj


class Redactor:
    """Replaces secrets in text. The secrets and patterns never change after creation, so the same text always
    gives the same result, and the result is remembered: a checkpoint holds the whole conversation, and
    without this every step would search all of it again. The remembered texts stay in this process's
    memory, where the conversation already is; they are never written anywhere.
    """

    def __init__(
        self,
        secrets: Mapping[str, str] | None = None,
        patterns: Iterable[re.Pattern[str]] = DEFAULT_PATTERNS,
    ) -> None:
        # Longest first, so a secret that contains another secret is replaced whole.
        items = [(n, v) for n, v in (secrets or {}).items() if v and len(v) >= MIN_SECRET_LENGTH]
        self._secrets = sorted(items, key=lambda nv: len(nv[1]), reverse=True)
        self._patterns = tuple(patterns)
        self._remembered: dict[str, str] = {}
        self._remembered_chars = 0
        self._lock = threading.Lock()  # agents that work at the same time share one Redactor

    @classmethod
    def from_env(cls, names: Iterable[str]) -> Redactor:
        return cls({name: os.environ.get(name, "") for name in names})

    def text(self, value: str) -> str:
        known = self._remembered.get(value)
        if known is not None:
            return known
        result = self._redact(value)
        size = len(value) + len(result)
        if size <= MAX_REMEMBERED_CHARS:
            with self._lock:
                if self._remembered_chars + size > MAX_REMEMBERED_CHARS:
                    self._remembered.clear()
                    self._remembered_chars = 0
                if value not in self._remembered:
                    self._remembered[value] = result
                    self._remembered_chars += size
        return result

    def _redact(self, value: str) -> str:
        value = _BROKEN.sub("\N{REPLACEMENT CHARACTER}", value)
        for name, secret in self._secrets:
            if secret in value:
                value = value.replace(secret, f"[REDACTED:{name}]")
        for pattern in self._patterns:
            value = pattern.sub("[REDACTED]", value)
        return value

    def found(self, value: str) -> list[str]:
        """What ``value`` contains that would be redacted, described without the secret itself."""
        found = [f"the value of {name}" for name, secret in self._secrets if secret in value]
        found += [_DESCRIPTIONS.get(id(p), "a secret pattern") for p in self._patterns if p.search(value)]
        return found

    def value(self, obj: Any) -> Any:
        """Redact every string, keys too, inside nested dicts/lists/tuples."""
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {self.value(k): self.value(v) for k, v in obj.items()}
        if isinstance(obj, list | tuple):
            return [self.value(v) for v in obj]
        return obj
