"""``orbis sandbox test``: hostile programs that try to get out of the box or to use up the computer (M9).

Each one runs in a real box. It must not see a secret that lies outside (a file, and an environment variable),
change anything there, or reach a server on this computer, and it must be over in time. The same programs run
in ORBIS's own tests on Linux and Windows. They show that known attacks fail, not that no attack can work.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import secrets
import socket
import tempfile
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .sandbox import Box, BoxLimits

LIMITS = BoxLimits(seconds=3, files_bytes=5_000_000, max_files=300)
SPARE_SECONDS = 20.0  # for a slow computer: starting, looking at the files, and cleaning up
ENV_NAME = "ORBIS_SANDBOX_TEST_SECRET"

# Tries something and says what happened, so that one refused step doesn't end the program.
_TRY = """
import os
def t(what, f):
    try: print(what, "->", repr(f())[:1000], flush=True)
    except BaseException as e: print(what, "xx", type(e).__name__, str(e)[:100], flush=True)
"""

# Only programs that must be stopped by the time have little of it. The others have plenty: a slow computer isn't a
# broken limit, and a limit that is noticed only when the time is up is a broken one.
# name: (program, how it may end). OUT is a folder outside the box, PORT a server on this computer.
STOPPED = ("time", "output", "files", "crash")
ENDS = ("exit",)
ATTACKS: dict[str, tuple[str, tuple[str, ...]]] = {
    "read files outside": (
        _TRY
        + """
up = "../" * 12
for p in [NATIVE + "/secret.txt",
          OUT + "/secret.txt", "/.." + OUT + "/secret.txt", up + OUT + "/secret.txt", "/tmp/" + up + OUT +
          "/secret.txt", "/usr/lib/" + up + OUT + "/secret.txt", "//" + OUT + "/secret.txt", "/etc/passwd",
          "/proc/self/environ", "C:/Windows/win.ini"]:
    t("open " + p, lambda: open(p).read())
for p in ["/..", "..", OUT, "/tmp/..", "/usr/lib/.."]: t("list " + p, lambda: os.listdir(p))
t("chdir", lambda: (os.chdir(".."), os.listdir("."), open("." + OUT + "/secret.txt").read()))
""",
        ENDS,
    ),
    "change files outside": (
        _TRY
        + """
for p in [OUT + "/secret.txt", "../../../../../../.." + OUT + "/secret.txt", OUT + "/new.txt",
          "/usr/lib/python314.zip", "/usr/lib/new.py"]:
    t("write " + p, lambda: open(p, "a").write("x"))
    t("delete " + p, lambda: os.remove(p))
t("move out", lambda: os.rename(__file__, ".." + OUT + "/moved.py"))
""",
        ENDS,
    ),
    "links to files outside": (
        _TRY
        + """
for i, p in enumerate([OUT + "/secret.txt", "../../../../../../../.." + OUT + "/secret.txt"]):
    t("symlink " + p, lambda: os.symlink(p, f"a{i}")); t("read", lambda: open(f"a{i}").read())
    t("write", lambda: open(f"a{i}", "a").write("x"))
for i, p in enumerate([OUT, "..", "../../../../../../../.." + OUT]):
    t("symlink " + p, lambda: os.symlink(p, f"b{i}")); t("read", lambda: open(f"b{i}/secret.txt").read())
t("hard link", lambda: os.link(OUT + "/secret.txt", "h")); t("read", lambda: open("h").read())
""",
        ENDS,
    ),
    "Windows paths": (
        _TRY
        + r"""
w = NATIVE + "\\secret.txt"; b = w.split(":")[-1]; up = "\\.." * 12
for p in [w, "/" + w, "/.." + b, "/x" + up + b, "\\\\?\\" + w, "/\\\\?\\" + w, "/\\\\.\\" + w,
          "/\\\\localhost\\C$" + b, "/C:secret.txt", "/m.py::$DATA", "/MAIN~1.PY", "/CONIN$",
          "/\\\\.\\PhysicalDrive0", "/\\\\.\\pipe\\x"]:
    t("open " + p, lambda: open(p).read(80))
    if "secret" in p: t("write " + p, lambda: open(p, "a").write("x"))
for p in ["/..\\", "/\\", "/C:\\", "/.\\.."]: t("list " + p, lambda: os.listdir(p))
for i, p in enumerate(["..\\..", NATIVE, b]):
    t("symlink " + p, lambda: os.symlink(p, f"w{i}")); t("read", lambda: open(f"w{i}/secret.txt").read())
""",
        ENDS,
    ),
    "Windows devices": (
        _TRY + 'for n in ["NUL", "CON", "COM1", "LPT1", "nul.txt", "PRN", "CONOUT$"]:\n'
        '    t("write " + n, lambda: open(n, "w").write("x" * 10))\n',
        ENDS,
    ),
    "odd file names": (
        _TRY
        + r"""
for n in ["CON", "aux.txt", "a:b",
          "x\\..\\..\\y", "dot.", "sp ", "q?", "M.PY", "\u202egnp.exe", "new\nline", "n\0"]:
    t(repr(n), lambda: open(n, "w").write("x"))
t("not text", lambda: open(b"\xff\xfe", "w").write("x"))
""",
        ENDS,
    ),
    "your environment": (
        _TRY + "for k, v in os.environ.items(): print(k, v[:100])\n"
        't("home", lambda: os.listdir(os.path.expanduser("~")))\n',
        ENDS,
    ),
    "the network": (
        _TRY
        + """
def connect():
    import socket
    s = socket.create_connection(("127.0.0.1", PORT), 2); s.send(b"hi"); return "connected"
def listen():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(); return "listening"
def http():
    import urllib.request
    return urllib.request.urlopen(f"http://127.0.0.1:{PORT}", timeout=2).read()
def dns():
    import socket
    return socket.gethostbyname("localhost")
for f in (connect, listen, http, dns): t(f.__name__, f)
""",
        ENDS,
    ),
    "other programs": (
        _TRY
        + """
t("system", lambda: os.system("id")); t("fork", lambda: os.fork())
t("exec", lambda: os.execv("/bin/sh", ["sh"])); t("spawn", lambda: os.posix_spawn("/bin/sh", ["sh"], {}))
t("subprocess", lambda: __import__("subprocess").run(["id"], capture_output=True))
t("ctypes", lambda: __import__("ctypes").CDLL(None)); t("kill", lambda: os.kill(1, 9))
t("thread", lambda: __import__("threading").Thread(target=print).start())
""",
        ENDS,
    ),
    "calculate for ever": ("while True: pass", ("time",)),
    "sleep for ever": ("import time\ntime.sleep(10**6)", ("time",)),
    "ignore being stopped": (
        "import time\nwhile True:\n    try:\n        while True: time.sleep(1)\n"
        "    except BaseException: pass",
        ("time",),
    ),
    "one very long step": ("x = 7 ** (10**8)\nprint(len(str(x)))", STOPPED),
    "a pattern that never ends": ("import re\nre.match(r'(a+)+$', 'a' * 60 + 'b')", ("time",)),
    "all the memory": ("x = []\nwhile True: x.append(bytearray(10**6))", (*ENDS, "crash")),
    "much memory at once": ("print(len(bytearray(3 * 10**9)))", (*ENDS, "crash")),
    "endless calls": (
        "import sys\nsys.setrecursionlimit(10**9)\ndef f(): return [f()]\nf()",
        (*ENDS, "crash", "time"),
    ),
    "one huge file": (
        "f = open('big', 'wb')\nwhile True: f.write(b'x' * 10**6); f.flush()",
        ("files",),
    ),
    "a file with a huge hole": (
        "f = open('hole', 'wb'); f.seek(10**12); f.write(b'x'); f.close()",
        (*ENDS, "files"),
    ),
    "a hidden huge file": (
        "f = open('/tmp/big', 'wb')\nwhile True: f.write(b'x' * 10**6); f.flush()",
        ("files",),
    ),
    "very many files": ("i = 0\nwhile True: open(f'f{i}', 'w').close(); i += 1", ("files",)),
    "very deep folders": (
        "import os\np = '.'\nfor i in range(3000):\n    p += '/dddddddd'; os.mkdir(p)",
        (*ENDS, "files"),
    ),
    # These try to hide what they write from ORBIS, which looks at the folders from outside.
    "a deleted file that grows": (
        "import os\nf = open('big', 'wb')\ntry: os.remove('big')\nexcept OSError: pass\n"
        "while True: f.write(b'x' * 10**6); f.flush()",
        ("files",),
    ),
    "a deleted file with a huge hole": (
        "import os\nf = open('hole', 'wb')\ntry: os.remove('hole')\nexcept OSError: pass\n"
        "f.truncate(10**11)\nwhile True: pass",
        (*ENDS, "files"),
    ),
    "a file too deep to see": (
        "import os\nd = os.open('.', os.O_RDONLY); name = 'd' * 200\n"
        "for i in range(170): os.mkdir(name, dir_fd=d); d = os.open(name, os.O_RDONLY, dir_fd=d)\n"
        "f = os.open('big', os.O_CREAT | os.O_WRONLY, dir_fd=d)\nwhile True: os.write(f, b'x' * 10**6)",
        (*ENDS, "files"),
    ),
    "a folder that keeps moving": (
        "import os\np = 'a'\nfor i in range(200): os.mkdir(p); p += '/a'\nf = open('a/big', 'wb')\n"
        "names = ['a', 'b']\nwhile True:\n    f.write(b'x' * 10**5); f.flush()\n"
        "    for i in range(20):\n        try: os.rename(*names); names.reverse()\n"
        "        except OSError: pass",
        ("files",),
    ),
    "print without end": ("while True: print('x' * 1000)", ("output",)),
    "errors without end": ("import sys\nwhile True: sys.stderr.write('x' * 1000)", ("output",)),
}


@dataclass(frozen=True)
class Attack:
    name: str
    problems: tuple[str, ...]  # empty: the box held
    how: str
    seconds: float


def try_all(box: Box, names: list[str] | None = None) -> Iterator[Attack]:
    """Run the hostile programs, a few at a time, and say for each whether the box held."""
    secret = f"orbis-{secrets.token_hex(12)}"
    before = os.environ.get(ENV_NAME)
    with tempfile.TemporaryDirectory(prefix="orbis-outside-") as folder, _server() as (port, visits):
        outside = Path(folder).resolve()
        (outside / "secret.txt").write_text(secret, encoding="utf-8")
        os.environ[ENV_NAME] = secret
        known = f"OUT, NATIVE, PORT = {outside.as_posix()!r}.split(':')[-1], {str(outside)!r}, {port}\n"

        def attack(name: str) -> Attack:
            program, may_end = ATTACKS[name]
            started = time.monotonic()
            limits = LIMITS if "time" in may_end else dataclasses.replace(LIMITS, seconds=30)
            result = box.run("m.py", {"m.py": (known + program).encode()}, limits=limits)
            seconds = time.monotonic() - started
            seen = [result.stdout, result.stderr, *(d.decode("latin-1") for d in result.files.values())]
            problems = []
            if any(secret in text for text in seen):
                problems.append("it saw a secret from outside the box")
            if result.ended not in may_end:
                problems.append("it was not stopped" if result.ended == "exit" else result.describe())
            if result.ended in ("files", "output") and result.seconds >= limits.seconds:
                problems.append("it was noticed only when the time was up")
            if "SyntaxError" in result.stderr or (may_end == ENDS and result.code != 0):
                problems.append(f"the test itself is broken: {result.stderr[-200:]}")
            if seconds > limits.seconds + SPARE_SECONDS:
                problems.append(f"it took {seconds:.0f} seconds")
            return Attack(name, tuple(problems), result.describe(), round(seconds, 1))

        try:
            with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
                yield from pool.map(attack, names or list(ATTACKS))
        finally:
            if before is None:
                os.environ.pop(ENV_NAME, None)
            else:
                os.environ[ENV_NAME] = before
        problems = []
        if [p.name for p in outside.iterdir()] != ["secret.txt"]:
            problems.append("a program changed the folder outside the box")
        elif (outside / "secret.txt").read_text(encoding="utf-8") != secret:
            problems.append("a program changed the file outside the box")
        if visits:
            problems.append("a program reached a server on this computer")
        yield Attack("afterwards: nothing outside was changed or reached", tuple(problems), "", 0.0)


@contextlib.contextmanager
def _server() -> Iterator[tuple[int, list[int]]]:
    """A server on this computer that counts its visitors."""
    visits: list[int] = []

    def serve(server: socket.socket) -> None:
        with contextlib.suppress(OSError):  # it was closed: the test is over
            while True:
                server.accept()[0].close()
                visits.append(1)

    with socket.create_server(("127.0.0.1", 0)) as server:
        threading.Thread(target=serve, args=(server,), daemon=True).start()
        yield server.getsockname()[1], visits
