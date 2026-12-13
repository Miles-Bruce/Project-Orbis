"""Guards for the repository itself: no committed secrets, required project files present."""

from __future__ import annotations

import re
import subprocess

import pytest

from .conftest import REPO_ROOT

SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
]


def _tracked_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [line for line in out.stdout.splitlines() if line]


def test_no_secrets_in_tracked_files() -> None:
    hits = []
    for rel in _tracked_files():
        path = REPO_ROOT / rel
        if not path.is_file() or path.suffix in {".pdf", ".png", ".jpg"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits += [f"{rel}: {p.pattern}" for p in SECRET_PATTERNS if p.search(text)]
    assert hits == []


def test_env_files_are_not_tracked() -> None:
    tracked = _tracked_files()
    assert not [f for f in tracked if f.split("/")[-1] == ".env" or f.startswith(".orbis/")]


def test_required_project_files_exist() -> None:
    for name in ("LICENSE", "NOTICE", "README.md", "CONTRIBUTING.md", ".gitignore", "pyproject.toml"):
        assert (REPO_ROOT / name).is_file(), name
    assert "Apache License" in (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")


LINK = re.compile(r"\]\(([^)\s]+)\)")


def test_relative_links_in_markdown_resolve() -> None:
    """Every relative link in a tracked Markdown file points at a file or folder that exists."""
    broken = []
    for name in _tracked_files():
        if not name.endswith(".md") or name.startswith("docs/alt-plan-from-project-thread/"):
            continue
        path = REPO_ROOT / name
        for target in LINK.findall(path.read_text(encoding="utf-8")):
            if "://" in target or target.startswith(("#", "mailto:")):
                continue
            file_part = target.split("#", 1)[0]
            if file_part and not (path.parent / file_part).exists():
                broken.append(f"{name}: {target}")
    assert not broken, "broken links:\n" + "\n".join(broken)


def test_lock_file_pins_every_runtime_dependency() -> None:
    """pylock.toml (made with `pip lock .`) pins an exact version and a hash for each runtime package."""
    import tomllib

    lock = tomllib.loads((REPO_ROOT / "pylock.toml").read_text(encoding="utf-8"))
    packages = {p["name"]: p for p in lock["packages"]}
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    for requirement in project["dependencies"]:
        name = re.split(r"[<>=!~ \[;]", requirement, maxsplit=1)[0].lower()
        assert name in packages, f"{name} is not in pylock.toml; run: python -m pip lock . -o pylock.toml"
    for name, package in packages.items():
        if name == "project-orbis":
            continue
        assert package.get("version"), name
        assert all(w["hashes"]["sha256"] for w in package["wheels"]), name
