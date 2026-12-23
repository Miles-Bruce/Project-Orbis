"""Guards for the repository itself: no committed secrets, required project files present."""

from __future__ import annotations

import re
import subprocess

import pytest
import yaml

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
    """No tracked file holds anything key-shaped: the repository's own list plus ORBIS's shared shape list
    (tests build their made-up keys at runtime, in tests/fake_keys.py)."""
    from orbis.secret_shapes import TEXT_PATTERNS

    patterns = SECRET_PATTERNS + [p for _, p in TEXT_PATTERNS]
    hits = []
    for rel in _tracked_files():
        path = REPO_ROOT / rel
        if not path.is_file() or path.suffix in {".pdf", ".png", ".jpg"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits += [f"{rel}: {p.pattern[:40]}" for p in patterns if p.search(text)]
    assert hits == []


def test_env_files_are_not_tracked() -> None:
    tracked = _tracked_files()
    assert not [f for f in tracked if f.split("/")[-1] == ".env" or f.startswith(".orbis/")]


def test_required_project_files_exist() -> None:
    for name in (
        "LICENSE",
        "NOTICE",
        "README.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        "CHANGELOG.md",
        ".gitignore",
        "pyproject.toml",
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/ISSUE_TEMPLATE/config.yml",
    ):
        assert (REPO_ROOT / name).is_file(), name
    assert "Apache License" in (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")


OFFICIAL_NAME = "Project ORBIS: Open-Source Agent Universe"
# Any spelling of the name's long part, so variants ("OPEN-SOURCE AGENT UNIVERSE", "open source agent
# universe") are caught too.
LONG_NAME = re.compile(r"open[\s-]*source[\s-]+agent[\s-]+universe", re.IGNORECASE)


def test_official_name_is_written_in_one_place_only() -> None:
    """D-015: the full name appears once, as the README's title; everything else says "ORBIS"."""
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.splitlines()[0] == f"# {OFFICIAL_NAME}"
    elsewhere = []
    for rel in _tracked_files():
        path = REPO_ROOT / rel
        if (
            not path.is_file()
            or path.suffix == ".pdf"
            or rel == "tests/test_repo_hygiene.py"  # this file, which has to spell the name to check it
        ):
            continue
        count = len(LONG_NAME.findall(path.read_text(encoding="utf-8", errors="ignore")))
        if rel == "README.md":
            count -= 1
        if count:
            elsewhere.append(rel)
    assert elsewhere == [], f"the full name is written out here too; say ORBIS instead: {elsewhere}"


def test_readme_says_who_orbis_is_not_affiliated_with() -> None:
    readme = " ".join((REPO_ROOT / "README.md").read_text(encoding="utf-8").replace(">", " ").split())
    assert "not affiliated with Orbis International or the FDA's Project Orbis" in readme


LINK = re.compile(r"\]\(([^)\s]+)\)")


def test_relative_links_in_markdown_resolve() -> None:
    """Every relative link in a tracked Markdown file points at a file or folder that exists."""
    broken = []
    for name in _tracked_files():
        if not name.endswith(".md"):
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
        name = re.sub(r"[-_.]+", "-", re.split(r"[<>=!~ \[;]", requirement, maxsplit=1)[0]).lower()
        assert name in packages, f"{name} is not in pylock.toml; run: python -m pip lock . -o pylock.toml"
    # pip lock records only the platform it ran on, so the "Python 3.11 to 3.13 only" marker (D-019) is
    # added to the lock by hand; this keeps a regenerated lock from silently dropping it.
    assert packages["backports-zstd"].get("marker") == "python_version < '3.14'"
    for name, package in packages.items():
        if name == "project-orbis":
            continue
        assert package.get("version"), name
        assert all(w["hashes"]["sha256"] for w in package["wheels"]), name


def test_version_matches_in_every_place_and_has_a_changelog_entry() -> None:
    """pyproject.toml and orbis.__version__ agree, and a release version has its own CHANGELOG section."""
    import tomllib

    import orbis

    version = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert orbis.__version__ == version
    if not re.search(r"(dev|a|b|rc)\d*$", version):
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        heading = rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}$"
        assert re.search(heading, changelog, re.M), version
        assert (REPO_ROOT / "docs" / "releases" / f"v{version}.md").is_file(), version


def test_the_page_on_pypi_has_only_full_links() -> None:
    """PyPI shows this page outside the repository, so a link to a file in it would lead nowhere."""
    page = (REPO_ROOT / "docs" / "pypi.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)]+)\)", page)
    assert links and all(link.startswith("https://") for link in links)


def test_only_the_upload_job_can_speak_for_the_project_on_pypi() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8"))
    assert workflow[True] == {"release": {"types": ["published"]}}  # YAML reads the key "on" as true
    assert workflow["permissions"] == {"contents": "read"}
    build, publish = workflow["jobs"]["build"], workflow["jobs"]["publish"]
    assert "permissions" not in build and publish["permissions"] == {"id-token": "write"}
    # It runs nothing but the download and the upload, and both are pinned.
    assert [sorted(set(step) - {"with"}) for step in publish["steps"]] == [["uses"], ["uses"]]
    steps = [*build["steps"], *publish["steps"]]
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", s["uses"]) for s in steps if "uses" in s)
