"""M5's exit test, run by CI and before every upload to PyPI (not by pytest: it needs the network).

Builds the packages, installs each into a new environment, and runs ``orbis demo`` in an empty folder with no
API key. The other tests use the source folder, so they can't notice a file that is missing from a package.

``--out FOLDER`` keeps the packages, and ``--tag v1.2.3`` refuses a version that isn't the release's.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import tomllib
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    parser.add_argument("--tag")
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if args.tag is not None and args.tag != f"v{version}":
        print(f"the release is {args.tag}, but the package says {version}")
        return 1
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        dist = (args.out or Path(tmp, "dist")).resolve()
        if dist.exists() and any(dist.iterdir()):
            print(f"{dist} is not empty")
            return 1
        subprocess.run([sys.executable, "-m", "build", "--outdir", str(dist), str(ROOT)], check=True)
        packages = sorted(dist.iterdir())
        name = f"project_orbis-{version}"
        assert [p.name for p in packages] == [f"{name}-py3-none-any.whl", f"{name}.tar.gz"], packages
        for number, package in enumerate(packages):
            check(package, version, Path(tmp, str(number)))
    print("clean install: ok")
    return 0


def check(package: Path, version: str, folder: Path) -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.endswith("_API_KEY") and k not in ("PYTHONPATH", "ORBIS_STATE_DIR")
    }
    home, empty = folder / "env", folder / "empty"
    empty.mkdir(parents=True)
    venv.create(home, with_pip=True)
    scripts = home / ("Scripts" if os.name == "nt" else "bin")
    subprocess.run([str(scripts / "python"), "-m", "pip", "install", "-q", str(package)], check=True)

    def orbis(*command: str) -> str:
        done = subprocess.run(
            [str(scripts / "orbis"), *command],
            cwd=empty,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=120,
        )
        print(package.name, done.stdout[-3000:], done.stderr[-3000:])
        assert done.returncode == 0, done.returncode
        return done.stdout

    assert orbis("version").strip() == f"orbis {version}"
    assert "| Total revenue: 12200" in orbis("demo")
    assert [p.name for p in empty.iterdir()] == [".orbis"]
    page = "from orbis.page import PageServer; print(PageServer(__import__('pathlib').Path('.orbis')).link())"
    found = subprocess.run(
        [str(scripts / "python"), "-c", page], cwd=empty, env=env, capture_output=True, text=True
    )
    assert "http://127.0.0.1:" in found.stdout, found.stderr  # the page's files are in the package
    orbis("new", "mine")
    started = ("--agent", "mine/agent.yaml", "--policy", "mine/policy.yaml", "--script", "mine/script.yaml")
    assert "status: succeeded" in orbis("run", "mine/task.yaml", *started)


if __name__ == "__main__":
    raise SystemExit(main())
