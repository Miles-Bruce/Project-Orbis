"""Runs one Python program inside the box: Python itself, compiled to WebAssembly, under Wasmtime.

Started by ``sandbox.py`` as ``python -I sandbox_worker.py``, in a process of its own without your
environment variables, which ORBIS kills when a limit is reached. Reads one JSON job on stdin. Writes how the
program ended as JSON on stdout. The program's own output goes to files.

What the program gets is exactly what is named here: two folders it may write (its copy of the task's files,
and an empty one for temporary files), Python's library to read, three files for its input and output, a clock
and random numbers. No environment, no network, no other program.
"""

from __future__ import annotations

import ctypes
import json
import os
import stat
import sys
import threading
import time
from typing import Any

GRACE_SECONDS = 1.0
LOOK_SECONDS = 0.05
# For deeply nested calls inside the box. Wasmtime allows at most 2 MB here (more makes it crash instead of
# answering), and the thread around it needs clearly more, which a main thread on Windows doesn't have.
STACK_BYTES = 2 << 20
THREAD_STACK_BYTES = 16 << 20
_answering = threading.Lock()


def run(job: dict[str, Any]) -> dict[str, Any]:
    sys.path.append(job["packages"])  # -I leaves out a user's own site-packages, where wasmtime may be
    import wasmtime

    config = wasmtime.Config()
    config.epoch_interruption = True
    config.max_wasm_stack = STACK_BYTES
    config.cache = job["cache"]  # the prepared machine code, so only the very first start is slow
    engine = wasmtime.Engine(config)
    module = wasmtime.Module.from_file(engine, job["wasm"])
    if job["program"] is None:  # only prepare
        return {"ended": "exit", "code": 0}
    store = wasmtime.Store(engine)
    store.set_limits(memory_size=job["memory_bytes"])
    store.set_epoch_deadline(1)
    linker = wasmtime.Linker(engine)
    linker.define_wasi()

    wasi = wasmtime.WasiConfig()
    wasi.argv = ["python", "-B", "/" + job["program"]]
    wasi.env = [("PYTHONHOME", "/usr"), ("PYTHONUTF8", "1")]
    wasi.preopen_dir(job["work"], "/", True)
    wasi.preopen_dir(job["temporary"], "/tmp", True)  # noqa: S108 - a path inside the box
    wasi.preopen_dir(job["library"], "/usr/lib", False)
    wasi.stdin_file = job["stdin"]
    wasi.stdout_file = job["stdout"]
    wasi.stderr_file = job["stderr"]
    store.set_wasi(wasi)
    start = linker.instantiate(store, module).exports(store)["_start"]
    assert isinstance(start, wasmtime.Func)

    def out_of_time() -> None:
        time.sleep(job["seconds"])
        engine.increment_epoch()  # ends a program that calculates
        time.sleep(GRACE_SECONDS)
        answer({"ended": "time"})  # it is asleep, or it waits for something: only ending the process helps

    def watch_deleted() -> None:
        own = deleted_bytes()  # what Python and Wasmtime themselves have open
        while deleted_bytes() - own <= job["files_bytes"]:
            time.sleep(LOOK_SECONDS)
        answer({"ended": "files"})

    threading.Thread(target=out_of_time, daemon=True).start()
    threading.Thread(target=watch_deleted, daemon=True).start()
    try:
        start(store)
    except wasmtime.ExitTrap as exc:
        return {"ended": "exit", "code": exc.code}
    except wasmtime.Trap as exc:
        if exc.trap_code == wasmtime.TrapCode.INTERRUPT:
            return {"ended": "time"}
        return {"ended": "crash", "why": exc.trap_code.name.lower() if exc.trap_code else "unknown"}
    return {"ended": "exit", "code": 0}


def deleted_bytes() -> int:
    """The size of the files that are deleted but still open. They fill the disk, and ORBIS, which looks at
    the folders from outside, can't see them."""
    if sys.platform == "win32":
        return _deleted_bytes_on_windows()
    total = 0
    for number in os.listdir("/dev/fd"):
        try:
            info = os.fstat(int(number))
        except OSError:  # closed in the meantime
            continue
        if stat.S_ISREG(info.st_mode) and info.st_nlink == 0:
            total += info.st_size
    return total


if sys.platform == "win32":
    import msvcrt

    class _FileInfo(ctypes.Structure):  # FILE_STANDARD_INFO
        _fields_ = (
            ("allocated", ctypes.c_longlong),
            ("size", ctypes.c_longlong),
            ("links", ctypes.c_ulong),
            ("delete_pending", ctypes.c_ubyte),
            ("directory", ctypes.c_ubyte),
        )

    _kernel = ctypes.WinDLL("kernel32")
    _kernel.GetCurrentProcess.restype = ctypes.c_void_p
    _kernel.GetProcessHandleCount.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    _kernel.GetFileType.argtypes = (ctypes.c_void_p,)
    _kernel.GetFileInformationByHandleEx.argtypes = (
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_ulong,
    )
    _most_handles = 0

    def _deleted_bytes_on_windows() -> int:
        """Windows has no list of a process's open files, but their numbers are small multiples of 4."""
        global _most_handles
        count = ctypes.c_ulong()
        _kernel.GetProcessHandleCount(_kernel.GetCurrentProcess(), ctypes.byref(count))
        _most_handles = max(_most_handles, count.value)
        waiting = msvcrt.get_osfhandle(0)  # asking about a pipe that another thread reads from would wait too
        total, info = 0, _FileInfo()
        for handle in range(4, 4 * (_most_handles + 1000), 4):
            if handle == waiting or _kernel.GetFileType(handle) != 1:  # 1: a file or folder
                continue
            if not _kernel.GetFileInformationByHandleEx(handle, 1, ctypes.byref(info), ctypes.sizeof(info)):
                continue
            if not info.directory and (info.delete_pending or info.links == 0):
                total += max(info.size, info.allocated)
        return total


def work(job: dict[str, Any]) -> None:
    try:
        result = run(job)
    except Exception as exc:
        result = {"ended": "failed", "why": f"{type(exc).__name__}: {str(exc)[-300:]}"}
    answer(result)


def answer(result: dict[str, Any]) -> None:
    # Never released: the time can be up just as the program ends, and only one of the two may answer.
    _answering.acquire()
    os.write(1, json.dumps(result).encode("utf-8"))
    os._exit(0)  # at once, whatever the other thread is doing


def end_with_orbis() -> None:
    """ORBIS keeps stdin open while it watches the program. Without ORBIS nobody would, so nothing goes on."""
    sys.stdin.buffer.read()
    os._exit(1)


def main() -> None:
    job = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
    threading.Thread(target=end_with_orbis, daemon=True).start()
    threading.stack_size(THREAD_STACK_BYTES)
    thread = threading.Thread(target=work, args=(job,))
    thread.start()
    thread.join()


if __name__ == "__main__":
    main()
