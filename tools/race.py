"""Do honest programs ever fail because ORBIS looks at their files? Temporary."""
import collections, sys, time
from orbis.sandbox import Box, BoxLimits
box = Box.open(); box.prepare()
P = """
import os, shutil, tempfile
bad = 0
with tempfile.NamedTemporaryFile() as f:
    f.write(b'x' * 10**6); f.flush()
    for i in range(400):
        try:
            with tempfile.TemporaryDirectory(dir='.') as d:
                os.makedirs(d + '/a/b/c')
                for k in range(5):
                    with open(d + f'/a/b/{k}', 'w') as g: g.write('hello')
                os.replace(d + '/a/b/1', d + '/a/b/2'); os.rename(d + '/a/b/c', d + '/a/b/d')
        except OSError as e: bad += 1; print(repr(e)[:150])
    f.seek(0); assert len(f.read()) == 10**6
print('bad', bad)
"""
seen = collections.Counter(); T0 = time.monotonic()
while time.monotonic() - T0 < 60:
    r = box.run("p.py", {"p.py": P.encode()}, limits=BoxLimits(seconds=60))
    seen[(r.ended, r.stdout[-300:], r.stderr[-200:])] += 1
print(sum(seen.values()), "runs"); [print(v, k) for k, v in seen.items()]
