"""The Redactor remembers what it has checked. That may save time, but must never change a result."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from orbis import redaction
from orbis.redaction import Redactor
from orbis.store import Store, new_run_id

from .fake_keys import FAKE_KEYS

GITHUB_TOKEN = FAKE_KEYS["a GitHub token"]
PASSWORD = "correct-horse-battery"


class CountingPattern:
    """Stands in for a compiled pattern and counts the characters it had to search."""

    def __init__(self) -> None:
        self.pattern = re.compile("never-in-the-text")
        self.searched = 0

    def sub(self, new: str, text: str) -> str:
        self.searched += len(text)
        return self.pattern.sub(new, text)


def counting() -> tuple[Redactor, CountingPattern]:
    pattern: Any = CountingPattern()
    return Redactor(patterns=[pattern]), pattern


def test_the_second_time_gives_the_same_result() -> None:
    redactor = Redactor({"DB_PASSWORD": PASSWORD})
    text = f"token {GITHUB_TOKEN}, password {PASSWORD}, broken \ud800"
    first = redactor.text(text)
    assert GITHUB_TOKEN not in first and PASSWORD not in first
    assert redactor.text(text) == first == "token [REDACTED], password [REDACTED:DB_PASSWORD], broken \ufffd"


def test_a_text_that_grew_a_secret_is_checked_anew() -> None:
    redactor = Redactor({"DB_PASSWORD": PASSWORD})
    assert redactor.text("the password is ") == "the password is "
    assert redactor.text("the password is " + PASSWORD) == "the password is [REDACTED:DB_PASSWORD]"


def test_redactors_do_not_share_what_they_remember() -> None:
    text = f"it is {PASSWORD}"
    assert Redactor().text(text) == text
    assert Redactor({"DB_PASSWORD": PASSWORD}).text(text) == "it is [REDACTED:DB_PASSWORD]"


def test_the_memory_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redaction, "MAX_REMEMBERED_CHARS", 1_000)
    redactor = Redactor({"DB_PASSWORD": PASSWORD})
    for n in range(500):
        assert redactor.text(f"{n} {PASSWORD}") == f"{n} [REDACTED:DB_PASSWORD]"
        remembered = sum(len(k) + len(v) for k, v in redactor._remembered.items())
        assert remembered == redactor._remembered_chars <= 1_000
    before = dict(redactor._remembered)
    assert redactor.text("x" * 2_000 + PASSWORD).endswith("[REDACTED:DB_PASSWORD]")
    assert redactor._remembered == before  # too long to remember, but still redacted


def test_agents_at_the_same_time_get_right_results(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redaction, "MAX_REMEMBERED_CHARS", 2_000)  # so that it often starts afresh
    redactor = Redactor({"DB_PASSWORD": PASSWORD})

    def work(_: int) -> bool:
        return all(redactor.text(f"{n} {PASSWORD}") == f"{n} [REDACTED:DB_PASSWORD]" for n in range(300))

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(work, range(16)))
    assert (
        sum(len(k) + len(v) for k, v in redactor._remembered.items()) == redactor._remembered_chars <= 2_000
    )


def test_checkpoints_search_each_message_once(tmp_path: Path) -> None:
    """Counts the work instead of measuring time, so a slow computer can't make it fail."""
    redactor, pattern = counting()
    messages: list[dict[str, str]] = []
    with Store(tmp_path, redactor) as store:
        run_id = new_run_id()
        store.create_run(run_id)
        for step in range(40):
            messages.append({"role": "assistant", "text": f"{step} " + "x" * 5_000})
            store.save_checkpoint(run_id, {"messages": messages}, {"step": step})
        saved = store.load_checkpoint(run_id)
    assert saved is not None and saved.data["messages"] == messages
    written = sum(len(m["text"]) for m in messages)
    assert written <= pattern.searched < 1.2 * written  # without remembering: about 20 times as much
