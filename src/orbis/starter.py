"""``orbis new``: a folder with a small agent that works at once, to change into your own.

The files are plain copies of ``starter_files``: nothing is filled in, so what a person reads here is what the
tests run.
"""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from .errors import ContractError

FILES = ("README.md", "task.yaml", "agent.yaml", "policy.yaml", "script.yaml")


def create(folder: Path) -> None:
    """Never replaces a file: if one of the names is taken, nothing is written."""
    taken = [name for name in FILES if (folder / name).exists() or (folder / name).is_symlink()]
    if taken:
        raise ContractError(f"{folder} already has {', '.join(taken)}; choose a new folder")
    source = files("orbis") / "starter_files"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name in FILES:
            with (folder / name).open("xb") as file:
                file.write((source / name).read_bytes())
    except OSError as exc:
        raise ContractError(f"cannot create {folder}: {exc.strerror or exc}") from None
