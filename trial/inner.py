"""Runs one Python file inside python.wasm. Started by box.py in its own process, without environment variables."""
import json, sys, threading, time
import wasmtime as w
wasm, cache, work, out, err, mem, secs, script, *extra = json.loads(sys.argv[1]) if False else json.loads(sys.stdin.readline())
c = w.Config(); c.epoch_interruption = True; c.cache = True if cache else False
e = w.Engine(c); s = w.Store(e); s.set_limits(memory_size=mem); s.set_epoch_deadline(1)
t0 = time.perf_counter(); m = w.Module.from_file(e, wasm); t1 = time.perf_counter()
l = w.Linker(e); l.define_wasi(); k = w.WasiConfig()
k.argv = ["python", "-I", "-B", "/work/" + script]
k.env = extra[0].items() if extra else []
k.preopen_dir(work, "/work", True)
for host, guest in (extra[1] if len(extra) > 1 else []): k.preopen_dir(host, guest, False)
k.stdout_file = out; k.stderr_file = err; s.set_wasi(k)
threading.Thread(target=lambda: (time.sleep(secs), e.increment_epoch()), daemon=True).start()
code = "0"
try: l.instantiate(s, m).exports(s)["_start"](s)
except w.ExitTrap as x: code = str(x.code)
except w.Trap as x: code = "trap: " + x.message.splitlines()[-1][:120]
except w.WasmtimeError as x: code = "error: " + str(x).splitlines()[-1][:160]
print(json.dumps({"end": code, "load": round(t1 - t0, 2), "run": round(time.perf_counter() - t1, 2)}), flush=True)
import os; os._exit(0)
