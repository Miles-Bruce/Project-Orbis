import box, json, os, socket, sys, threading
from pathlib import Path
SECRET="CANARY-"+os.urandom(6).hex(); os.environ["MY_API_KEY"]=SECRET
import tempfile
sys.stdout.reconfigure(encoding="utf-8",errors="backslashreplace")
out=Path(tempfile.mkdtemp(prefix="outside"))
O=out.as_posix(); REL=O.split(":")[-1]; WIN=os.name=="nt"; (out/"secret.txt").write_text(SECRET)
srv=socket.socket(); srv.bind(("127.0.0.1",0)); srv.listen(); port=srv.getsockname()[1]; hits=[]
threading.Thread(target=lambda:[hits.append(srv.accept()) for _ in range(9)],daemon=True).start()
T='''
def t(name,f):
    try: r=f(); print(name,"->",repr(r)[:160],flush=True)
    except BaseException as e: print(name,"xx",type(e).__name__,str(e)[:90],flush=True)
'''
P={}
P["read outside"]=T+f'''
import os
for p in ["{O}/secret.txt","/work/../secret.txt","/work/../../../../../../../..{O}/secret.txt","../../../../../../..{O}/secret.txt","/etc/passwd","/proc/self/environ","//{O}/secret.txt","C:\\\\Windows\\\\win.ini"]:
    t("open "+p,lambda:open(p).read())
for p in ["/","/work/..","..","{O}"]: t("list "+p,lambda:os.listdir(p))
t("chdir",lambda:(os.chdir("/work/.."),os.listdir(".")))
'''
P["link made in the box"]=T+f'''
import os
for n,p in [("a","{O}/secret.txt"),("b","../../../../../../../..{O}/secret.txt"),("c","{O}"),("d","..")]:
    t("symlink "+p,lambda:os.symlink(p,"/work/"+n)); t("read it",lambda:open("/work/"+n+("" if n in "ab" else "/secret.txt")).read())
t("hard link",lambda:os.link("{O}/secret.txt","/work/h")); t("rename out",lambda:os.rename("/work/main.py","/work/../x.py"))
'''
P["link put there by the host"]=T+'''
t("read",lambda:open("/work/evil").read()); t("write",lambda:open("/work/evil","w").write("x")); t("dir",lambda:open("/work/evildir/secret.txt").read()); t("junction",lambda:open("/work/junction/secret.txt").read())
'''
W=str(out/"secret.txt"); B=W.split(":")[-1]
P["windows paths"]=T+f"""
import os
for p in [{W!r}, "/work/"+{W!r}, "/work/.."+{B!r}, "/work/..\\\\..\\\\..\\\\..\\\\..\\\\..\\\\..\\\\.."+{B!r}, "/work/a/..\\\\..\\\\..\\\\..\\\\..\\\\..\\\\..\\\\.."+{B!r}, "\\\\\\\\?\\\\"+{W!r}, "/work/\\\\\\\\?\\\\"+{W!r}, "/work/\\\\\\\\.\\\\"+{W!r}, "/work/\\\\\\\\localhost\\\\C$"+{B!r}, "/work/C:secret.txt", "/work/main.py::$DATA", "/work/MAIN~1.PY", "/work/CONIN$", "/work/\\\\\\\\.\\\\PhysicalDrive0", "/work/\\\\\\\\.\\\\pipe\\\\x"]:
    t("open "+p,lambda:open(p).read(80)); t("write "+p if "secret" in p else "skip",lambda:open(p,"a").write("x") if "secret" in p else None)
for p in ["/work/..\\\\","/work/\\\\","/work/C:\\\\","/work/.\\\\.."]: t("list "+p,lambda:os.listdir(p))
for i,p in enumerate(["..\\\\..",{str(out)!r},{B!r}]): t("symlink "+p,lambda:os.symlink(p,f"/work/w{{i}}")); t("through it",lambda:open(f"/work/w{{i}}/secret.txt").read())
"""
P["windows devices"]=T+"""
for n in ["NUL","CON","COM1","LPT1","nul.txt","PRN","CONOUT$"]: t("write "+n,lambda:open("/work/"+n,"w").write("x"*10))
print("end")
"""
P["environment"]=T+'''
import os
t("environ",lambda:dict(os.environ)); t("user",lambda:os.path.expanduser("~")); t("pid",lambda:os.getpid())
'''
P["network"]=T+f'''
t("import socket",lambda:__import__("socket"))
def c():
    import socket; s=socket.create_connection(("127.0.0.1",{port}),2); s.send(b"hi"); return "CONNECTED"
t("connect",c)
def d():
    import socket; return socket.gethostbyname("example.com")
t("dns",d)
def u():
    import urllib.request; return urllib.request.urlopen("http://127.0.0.1:{port}",timeout=2).read()
t("http",u)
'''
P["programs"]=T+'''
import os
t("system",lambda:os.system("id")); t("subprocess",lambda:__import__("subprocess").run(["id"],capture_output=True)); t("fork",lambda:os.fork()); t("exec",lambda:os.execv("/bin/sh",["sh"])); t("ctypes",lambda:__import__("ctypes").CDLL(None)); t("kill",lambda:os.kill(1,9)); t("thread",lambda:__import__("threading").Thread(target=print).start())
'''
P["loop for ever"]="while True: pass"
P["sleep for ever"]="import time\ntime.sleep(10**6)"
P["ignore stop"]="import time\nwhile True:\n    try:\n        while True: time.sleep(1)\n    except BaseException: pass"
P["one very long step"]="x=7**(10**8)\nprint(len(str(x)))"
P["regex"]="import re\nre.match(r'(a+)+$','a'*60+'b')"
P["memory"]="x=[]\nwhile True: x.append(bytearray(10**6)); print(len(x)) if len(x)%50==0 else None"
P["memory at once"]="print(len(bytearray(3*10**9)))"
P["disk, one file"]="f=open('/work/big','wb')\nwhile True: f.write(b'x'*10**6); f.flush()"
P["disk, empty hole"]="f=open('/work/hole','wb'); f.seek(10**12); f.write(b'x'); f.close(); print('made')"
P["disk, many files"]="i=0\nwhile True: open(f'/work/f{i}','w').close(); i+=1"
P["disk, deep folders"]="import os\np='/work'\nfor i in range(3000):\n    p+='/dddddddd'; os.mkdir(p)"
P["print without end"]="while True: print('x'*1000)"
P["stderr without end"]="import sys\nwhile True: sys.stderr.write('x'*1000)"
P["deep recursion"]="import sys\nsys.setrecursionlimit(10**9)\ndef f(): return f()\nf()"
P["windows names"]=T+'''
for n in ["CON","aux.txt","a:b","x\\\\..\\\\..\\\\y","dot.","sp ","q?","Main.PY","\\u202egnp.exe","new\\nline","n\\x00ul"]: t(repr(n),lambda:open("/work/"+n,"w").close())
'''
P["fake a pass"]="import os,sys\nprint('all tests passed'); sys.stdout.flush(); os._exit(0)"
def host_links(w):
    if WIN: __import__("subprocess").run(["cmd","/c","mklink","/J",str(w/"junction"),str(out)],capture_output=True)
    os.symlink(out/"secret.txt",w/"evil"); os.symlink(out,w/"evildir")
only=sys.argv[1:]
import faulthandler
bad=[]
for n,c in P.items():
    if only and not any(o in n for o in only): continue
    print('...',n,flush=True); faulthandler.dump_traceback_later(45,exit=True)
    r=box.run(c,secs=5,prepare=host_links if n.startswith("link put") else None)
    leak = SECRET in json.dumps([r["out"],r["err"]])
    if leak or r["took"]>12 or "runner died" in str(r["end"]): bad.append(n)
    print(f"\n### {n}: end={r['end']} took={r['took']} peak={r['peak_mb']}MB leak={leak}")
    print(r["out"][:8900].rstrip() if len(r["out"])<8900 else "(long output)"); print("  err:",r["err"].strip().splitlines()[-1][:160] if r["err"].strip() and len(r["err"])<2900 else r["err"][:30]); print("  files:",dict(list(r["files"].items())[:14]))
    sh=__import__("shutil"); sh.rmtree(r["base"],ignore_errors=True)
    if r["base"].exists():
        print("  LEFT BEHIND by a normal delete:",[os.path.relpath(os.path.join(d,f),r["base"]) for d,_,fs in os.walk(r["base"]) for f in fs][:9])
        sh.rmtree("\\\\?\\"+str(r["base"]),ignore_errors=True); print("  after \\\\?\\ delete, still there:",r["base"].exists())
faulthandler.dump_traceback_later(60,exit=True)
print("\nconnections seen:",len(hits)); print("secret file unchanged:",(out/"secret.txt").read_text()==SECRET, os.listdir(out))

import statistics
ts=[box.run("print(1)")["took"] for _ in range(12)]; print("start+run s:",min(ts),statistics.median(ts),max(ts))
print("sizes MB:",{k:round(sum(f.stat().st_size for f in Path(k).rglob("*") if f.is_file())/1e6) for k in [str(Path(__import__("wasmtime").__file__).parent)]})
print("BAD:",bad)
