"""M5's exit test, run by CI (not by pytest: it needs the network to install the dependencies).

Builds the package, installs it into a new environment, and runs ``orbis demo`` in an empty folder with no
API key.
The other tests use the source folder, so they can't notice a file that is missing from the package.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.endswith("_API_KEY") and k not in ("PYTHONPATH", "ORBIS_STATE_DIR")
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        dist, home, empty = Path(tmp, "dist"), Path(tmp, "env"), Path(tmp, "empty")
        empty.mkdir()
        pip = [sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(dist), str(ROOT)]
        subprocess.run(pip, check=True)
        venv.create(home, with_pip=True)
        scripts = home / ("Scripts" if os.name == "nt" else "bin")
        wheel = next(dist.glob("*.whl"))
        subprocess.run([str(scripts / "python"), "-m", "pip", "install", "-q", str(wheel)], check=True)
        done = subprocess.run(
            [str(scripts / "orbis"), "demo"],
            cwd=empty,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=120,
        )
        print(done.stdout[-3000:], done.stderr[-3000:])
        assert done.returncode == 0, done.returncode
        assert "| Total revenue: 12200" in done.stdout
        assert [p.name for p in empty.iterdir()] == [".orbis"]
    print("clean install: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
