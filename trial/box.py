import json, os, shutil, socket, subprocess, sys, tempfile, threading, time
from pathlib import Path
HERE = Path(__file__).parent; PY = sys.executable
WASM, ENV, RO = str(HERE/"python.wasm"), {}, []
def size(p): 
    n = c = 0
    for d, ds, fs in os.walk(p):
        c += len(ds)
        for f in fs:
            try: n += os.lstat(os.path.join(d, f)).st_size; c += 1
            except OSError: pass
    return n, c
def run(code, secs=6, mem=256 << 20, max_out=100_000, max_disk=5_000_000, max_files=200, prepare=None):
    base = Path(tempfile.mkdtemp(prefix="box")); work = base/"work"; work.mkdir()
    (work/"main.py").write_text(code, encoding="utf-8")
    if prepare: prepare(work)
    job = [WASM, True, str(work), str(base/"o"), str(base/"e"), mem, secs, "main.py", ENV, RO]
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "HOME", "LOCALAPPDATA", "USERPROFILE") if k in os.environ}
    t = time.perf_counter()
    p = subprocess.Popen([PY, "-I", str(HERE/"inner.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=base)
    p.stdin.write(json.dumps(job).encode()+b"\n"); p.stdin.close()
    why = None; peak = 0
    while p.poll() is None:
        n, c = size(work); o = size(base)[0]-n; peak = max(peak, n)
        if n > max_disk or c > max_files: why = f"ended by ORBIS: folder {n>>20} MB, {c} files"
        elif o > max_out: why = f"ended by ORBIS: printed {o>>10} KB"
        elif time.perf_counter()-t > secs+4: why = "ended by ORBIS: time"
        if why: p.kill(); p.wait(); break
        time.sleep(0.02)
    took = time.perf_counter()-t; inner = p.stdout.read().decode().strip(); ie = p.stderr.read().decode()[-300:]
    r = {"end": why or (json.loads(inner) if inner else "runner died: "+ie), "took": round(took, 2), "peak_mb": round(peak/1e6, 1)}
    rd = lambda f: (base/f).read_bytes()[:9000].decode("utf-8", "replace") if (base/f).exists() else ""
    r["out"], r["err"] = rd("o"), rd("e"); r["files"] = {}
    for d, ds, fs in os.walk(work):
        if len(r['files']) > 30: break
        for f in fs+ds:
            q = os.path.join(d, f)
            if len(r["files"]) > 30: break
            try: r["files"][os.path.relpath(q, work)] = ("-> "+os.readlink(q)) if os.path.islink(q) else ("dir" if os.path.isdir(q) else os.lstat(q).st_size)
            except OSError as e: r['files'][os.path.relpath(q, work)] = type(e).__name__
    r["base"] = base; return r
