import hashlib, io, urllib.request, zipfile
from pathlib import Path
U="https://files.pythonhosted.org/packages/d3/46/eae5d4058bfac3b0e1935c3a5ab052d8cf5ed8c4bf921d0adfb54ca90cdc/llm_wasm_sandbox-0.4.4-py3-none-any.whl"
data=urllib.request.urlopen(U).read()
assert hashlib.sha256(data).hexdigest()=="b3408d282d41135408668cbf3774a8a6c891ad4344cad330729e4ab337755b34"
Path(__file__).with_name("python.wasm").write_bytes(zipfile.ZipFile(io.BytesIO(data)).read("bin/python.wasm"))
