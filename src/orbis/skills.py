"""Skills: instructions that several agents can share. (Milestone 7, docs/milestone-7-skills.md)

The format is the open Agent Skills one (https://agentskills.io/specification): a folder with a SKILL.md.
ORBIS takes only the text of that file. It never runs a skill's scripts, and a skill can't allow a tool.

An agent names the exact text it uses by its SHA-256, so a skill can't change behind your back.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .redaction import show_hidden

FILE_NAME = "SKILL.md"
MAX_CHARS = 20_000  # the same as an agent's own instructions; the format advises less than 5,000 tokens
MAX_SKILLS = 5  # in one agent
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class SkillError(ValueError):
    """A folder or a text that isn't a usable skill."""


@dataclass(frozen=True)
class SkillText:
    name: str
    description: str
    body: str
    head: dict[str, Any]  # everything in the front matter, for a person to read


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse(text: str) -> SkillText:
    # A person reads a skill before trusting it, and a model follows it. Both must see the same.
    if len(text) > MAX_CHARS:
        raise SkillError(f"longer than {MAX_CHARS:,} characters")
    if show_hidden(text) != text or _CONTROL.search(text):
        raise SkillError("contains hidden characters")
    found = re.fullmatch(r"---\n(.*?\n)---(?:\n(.*))?", text, re.DOTALL)
    if found is None:
        raise SkillError("must start with a block between two lines '---' that holds name and description")
    try:
        head = yaml.safe_load(found[1])
    except (yaml.YAMLError, ValueError, RecursionError):
        raise SkillError("the block at the top is not valid YAML") from None
    if not isinstance(head, dict):
        raise SkillError("the block at the top must hold name and description")
    name, description, body = head.get("name"), head.get("description"), (found[2] or "").strip()
    if not isinstance(name, str) or len(name) > 64 or not _NAME.fullmatch(name):
        raise SkillError("name must be 1 to 64 lower-case letters, digits and single hyphens")
    if not isinstance(description, str) or not 0 < len(description.strip()) <= 1024:
        raise SkillError("description must be text of 1 to 1,024 characters")
    if not body:
        raise SkillError("holds no instructions")
    return SkillText(name, " ".join(description.split()), body, head)


def read(folder: Path) -> str:
    """The text of a skill folder. Line ends are made the same, so Windows and Linux agree on the SHA-256."""
    file = folder / FILE_NAME
    try:
        with file.open("rb") as stream:
            data = stream.read(MAX_CHARS * 4 + 1)
    except OSError as exc:
        raise SkillError(f"cannot read {file}: {exc.strerror or exc}") from None
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        # Also a file that was cut in the middle of a character, which is far too long anyway.
        raise SkillError(f"{file} is not UTF-8 text, or too long") from None
    try:
        name = parse(text).name
    except SkillError as exc:
        raise SkillError(f"{file}: {exc}") from None
    if name != folder.resolve().name:
        raise SkillError(f"{file}: the name '{name}' must be the same as the folder's name")
    return text


def left_out(folder: Path) -> list[str]:
    """What else is in the folder. ORBIS uses none of it, so a skill that needs it won't work."""
    found = sorted(p.name + ("/" if p.is_dir() else "") for p in folder.iterdir() if p.name != FILE_NAME)
    return [name for name in found if not name.lower().startswith("license")]
