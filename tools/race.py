"""Where does the time go? Temporary."""
import sys, time
import orbis.sandbox as s
from orbis.sandbox_check import ATTACKS
box = s.Box.open(); box.prepare()
walk, usage, rm, job = s._walk, s._usage, s.shutil.rmtree, s.Box._job
def timed(name, f, log):
    def g(*a, **k):
        t = time.monotonic(); r = f(*a, **k); log.append((name, round(t - T0, 2), round(time.monotonic() - t, 2), r if name == "usage" else "")); return r
    return g
for name in ["a folder that keeps moving", "very deep folders", "a file too deep to see", "a deleted file that grows", "a deleted file with a huge hole"]:
    log = []; T0 = time.monotonic()
    s._usage = timed("usage", usage, log); s.shutil.rmtree = timed("rmtree", rm, log); s.Box._job = timed("job", job, log)
    p = ATTACKS[name][0].replace("f = open('a/big'", "import time; print('dirs made', time.process_time(), time.monotonic(), flush=True)\nf = open('a/big'")
    r = box.run("m.py", {"m.py": ("import time; print(time.monotonic(), flush=True)\n" + p).encode()}, limits=s.BoxLimits(seconds=30, files_bytes=5_000_000, max_files=300))
    print("==", name, r.ended, r.code, r.seconds, r.stdout[:300], r.stderr[-300:], round(time.monotonic() - T0, 1))
    print("  ", len(log), *(log if len(log) < 14 else log[:5] + ["..."] + log[-8:]), sep="\n   ", flush=True)
