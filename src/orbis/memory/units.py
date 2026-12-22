"""Text units and search terms for the memory store's keyword search (M3 step 4, docs/milestone-3.md §3).

A stored item that is UTF-8 text is split into **units**: a heading with the paragraph under it, a
paragraph, a fenced code block, or (in Python files) one top-level ``def`` or ``class``. Each unit points at
the exact bytes of the item by byte range, so a search result can be read back and checked like any other
read. A unit never crosses a heading, so it always lies inside one section.

Each unit is indexed with the words of the headings above it as well as its own, because a paragraph's
topic is often named only in its heading.

The word rules are deliberately plain and were fixed before the search questions were run: lower-case
letters and digits (an underscore or any other symbol splits words, so ``run_task_contract`` gives three
words), a fixed list of common English words left out, and a final ``s`` dropped from words longer than
three letters (``agents`` and ``agent`` match) unless the word ends in ``ss``. No stemming beyond that and
no synonyms: a question worded differently from the text will often not find it, and the benchmark
measures how often.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

MAX_UNIT_BYTES = 4096  # a longer paragraph or function is cut at a line break

# Common English words that say nothing about a topic. Fixed before the search questions were run.
STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has have
    having he her here hers herself him himself his how i if in into is it its itself just me more most my
    myself no nor not of off on once only or other our ours ourselves out over own same she should so some
    such than that the their theirs them themselves then there these they this those through to too under
    until up very was we were what when where which while who whom why will with would you your yours
    yourself yourselves
    """.split()  # noqa: SIM905 - a word list reads better as text
)

_WORD = re.compile(r"[^\W_]+")
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_PY_TOP = re.compile(r"^(?:async[ \t]+def|def|class)[ \t]")


def terms(text: str) -> list[str]:
    """The search terms of ``text``, in order, with repeats."""
    out = []
    for word in _WORD.findall(text.casefold()):
        if word in STOPWORDS or (len(word) < 2 and not word.isdigit()):
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word)
    return out


@dataclass(frozen=True)
class Unit:
    start: int  # byte offset of the first byte, inclusive
    end: int  # byte offset after the last byte
    headings: tuple[str, ...]  # the headings above the unit, outermost first (for Python: the def line)
    text: str

    def index_text(self) -> str:
        return " ".join((*self.headings, self.text))


def heading(line: str) -> tuple[int, str] | None:
    """(level, text) for a Markdown heading line, else None."""
    match = _HEADING.match(line.rstrip("\r\n"))
    if match is None:
        return None
    return len(match.group(1)), match.group(2)


def kind_of(name: str) -> str:
    lower = name.lower()
    if lower.endswith(".py"):
        return "python"
    if lower.endswith((".md", ".markdown")):
        return "markdown"
    return "text"


def _lines(data: bytes) -> Iterator[tuple[int, str]]:
    """(byte offset, decoded line with its line break) for each line. Line breaks are ASCII, so each line
    of valid UTF-8 decodes on its own."""
    at = 0
    for raw in data.splitlines(keepends=True):
        yield at, raw.decode("utf-8")
        at += len(raw)


class _Builder:
    def __init__(self) -> None:
        self.units: list[Unit] = []
        self.start = 0
        self.end = 0
        self.parts: list[str] = []
        self.size = 0
        self.headings: tuple[str, ...] = ()
        self.heading_only = False

    def add(self, offset: int, line: str, size: int) -> None:
        if not self.parts:
            self.start = offset
        elif self.size + size > MAX_UNIT_BYTES:
            self.flush()
            self.start = offset
        self.parts.append(line)
        self.end = offset + size
        self.size += size

    def flush(self) -> None:
        while self.parts and not self.parts[-1].strip():  # no trailing blank lines in a unit
            self.end -= len(self.parts.pop().encode("utf-8"))
        text = "".join(self.parts)
        if text.strip():
            self.units.append(Unit(self.start, self.end, self.headings, text))
        self.parts, self.size, self.heading_only = [], 0, False


def _markdown(data: bytes, headings_on: bool) -> list[Unit]:
    b = _Builder()
    stack: list[tuple[int, str]] = []
    fence: str | None = None
    for offset, line in _lines(data):
        size = len(line.encode("utf-8"))
        if fence is not None:  # inside a fenced block: only its closing fence ends it
            b.add(offset, line, size)
            if line.lstrip(" \t").startswith(fence) and not line.strip().strip(fence[0]):
                fence = None
                b.flush()
            continue
        opening = _FENCE.match(line) if headings_on else None
        if opening:
            if not b.heading_only:
                b.flush()
                b.headings = tuple(t for _, t in stack)
            fence = opening.group(1)
            b.heading_only = False
            b.add(offset, line, size)
            continue
        found = heading(line) if headings_on else None
        if found is not None:
            b.flush()
            level, title = found
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            b.headings = tuple(t for _, t in stack[:-1])
            b.add(offset, line, size)
            b.heading_only = True
            continue
        if not line.strip():
            if b.heading_only:
                b.add(offset, line, size)  # keep the heading and the paragraph under it together
            elif b.parts:
                b.flush()
            continue
        if b.heading_only:
            b.heading_only = False
        if not b.parts:
            b.headings = tuple(t for _, t in stack)
        b.add(offset, line, size)
    b.flush()
    return b.units


def _python(data: bytes) -> list[Unit]:
    b = _Builder()
    decorators = False
    for offset, line in _lines(data):
        size = len(line.encode("utf-8"))
        top = _PY_TOP.match(line)
        if line.startswith("@"):
            if not decorators:
                b.flush()
                b.headings = ()
            decorators = True
        elif top:
            if not decorators:
                b.flush()
            b.headings = (line.strip(),)
            decorators = False
        elif decorators and line.strip():
            decorators = False
        b.add(offset, line, size)
    b.flush()
    return b.units


def split_units(name: str, data: bytes) -> list[Unit]:
    """The text units of an item, or no units if it isn't UTF-8 text."""
    if not data or b"\x00" in data:
        return []
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return []
    kind = kind_of(name)
    if kind == "python":
        return _python(data)
    return _markdown(data, headings_on=kind == "markdown")


@dataclass(frozen=True)
class Section:
    level: int
    title: str
    start: int  # the heading line's first byte
    end: int  # where the next heading of the same or a higher level starts (or the end of the text)


def sections(data: bytes) -> list[Section]:
    """The sections of a Markdown text. A section includes its subsections. Headings inside fenced blocks
    don't count, by the same rule the units use."""
    found: list[tuple[int, str, int]] = []
    fence: str | None = None
    for offset, line in _lines(data):
        if fence is not None:
            if line.lstrip(" \t").startswith(fence) and not line.strip().strip(fence[0]):
                fence = None
            continue
        opening = _FENCE.match(line)
        if opening:
            fence = opening.group(1)
            continue
        match = heading(line)
        if match is not None:
            found.append((match[0], match[1], offset))
    out = []
    for i, (level, title, start) in enumerate(found):
        end = next((s for lvl, _, s in found[i + 1 :] if lvl <= level), len(data))
        out.append(Section(level, title, start, end))
    return out
