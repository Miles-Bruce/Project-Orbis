# How the worker ended, many times: exit code and the raw answer.
import collections, json, sys, time, subprocess, os
from concurrent.futures import ThreadPoolExecutor
import orbis.sandbox as s
from orbis.sandbox_check import ATTACKS, LIMITS
import dataclasses
seen=collections.Counter(); real=subprocess.Popen
class P(real):
    def __init__(self,*a,**k):
        super().__init__(*a,**k); self._o=k["stdout"].name
    def kill(self):
        code=self.poll()
        if code is not None:
            raw=open(self._o,"rb").read(); seen[(hex(code&0xffffffff),raw[:300])]+=1
        else: seen["killed"]+=1
        super().kill()
s.subprocess.Popen=P
box=s.Box.open(); box.prepare(); seen.clear()
name,n,sec=sys.argv[1],int(sys.argv[2]),float(sys.argv[3])
prog=ATTACKS[name][0].encode()
def one(i):
    try: return box.run("m.py",{"m.py":prog},limits=dataclasses.replace(LIMITS,seconds=sec,max_files=10**9 if sec<3 else 300)).ended
    except s.SandboxError as e: return str(e)
t=time.time()
with ThreadPoolExecutor(int(sys.argv[4])) as p: ends=collections.Counter(p.map(one,range(n)))
print(name,dict(ends),round(time.time()-t)); [print("  ",k,v) for k,v in seen.items()]
