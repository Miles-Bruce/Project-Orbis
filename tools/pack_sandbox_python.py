"""Pack Python for the sandbox: what ``orbis sandbox install`` downloads. Run by
.github/workflows/sandbox-python.yml, with the same Python version as the one that was compiled.

    python tools/pack_sandbox_python.py <Python's source> <python.wasm> <its _sysconfigdata> <the new .zip>

The same input gives the same bytes: fixed dates, sorted names, and compiled files without real paths or
dates in them.
"""

from __future__ import annotations

import hashlib
import importlib._bootstrap_external as pyc  # type: ignore[import-not-found]
import importlib.util
import io
import sys
import zipfile
from pathlib import Path

# Not useful in the box, or not able to work there: windows, installing, other programs, Python's own tests.
LEFT_OUT = {
    *(
        "__phello__",
        "curses",
        "ensurepip",
        "idlelib",
        "lib2to3",
        "multiprocessing",
        "pydoc_data",
        "site-packages",
    ),
    *("test", "tkinter", "turtle.py", "turtledemo", "venv"),
}
DATE = (2025, 1, 1, 0, 0, 0)


def add(target: zipfile.ZipFile, name: str, data: bytes, how: int) -> None:
    info = zipfile.ZipInfo(name, DATE)
    info.compress_type = how
    info.external_attr = 0o644 << 16
    target.writestr(info, data)


def library(folder: Path, extra: Path) -> bytes:
    """Python's own library, compiled. Not compressed: this Python is built without zlib."""
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*.py")}
    files = {n: p for n, p in files.items() if not LEFT_OUT & {n.split("/")[0], *n.split("/")[1:-1]}}
    files[extra.name] = extra
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as target:
        for name in sorted(files):
            source = files[name].read_bytes()
            code = compile(source, f"/usr/lib/{name}", "exec", dont_inherit=True, optimize=0)
            compiled = pyc._code_to_hash_pyc(code, importlib.util.source_hash(source), checked=False)
            add(target, f"{name}c", bytes(compiled), zipfile.ZIP_STORED)
    return packed.getvalue()


def main() -> None:
    source, wasm, sysconfig_data, out = (Path(a) for a in sys.argv[1:])
    contents = {
        "python.wasm": wasm.read_bytes(),
        f"python{sys.version_info.major}{sys.version_info.minor}.zip": library(
            source / "Lib", sysconfig_data
        ),
        "LICENSE": (source / "LICENSE").read_bytes(),
    }
    with zipfile.ZipFile(out, "w") as target:
        for name, data in contents.items():
            add(target, name, data, zipfile.ZIP_DEFLATED)
            print(f"{name}  {len(data):,} bytes  sha256 {hashlib.sha256(data).hexdigest()}")
    data = out.read_bytes()
    print(f"{out.name}  {len(data):,} bytes  sha256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
