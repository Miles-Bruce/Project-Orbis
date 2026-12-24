# The sandbox: agents that run their own programs

Without this, an agent can write a program, but nobody runs it. With it, the agent can try its Python program in a
**closed box** and correct it, and ORBIS can check what the program really prints.

It is **off** until you switch it on.

## Switch it on

*Newer than v0.6.1. Until the next version, install ORBIS from a copy of the repository, with `pip install -e ".[sandbox]"`.*

```sh
pip install "project-orbis[sandbox]"   # ORBIS with the package wasmtime, about 8 MB
orbis sandbox install                  # the box's Python, 6 MB, checked and prepared
orbis sandbox test                     # 28 hostile programs try to get out
```

Then add a section to your policy:

```yaml
sandbox:
  run_risk: sensitive   # you see each program and say yes before it runs; "low": nobody is asked
  max_seconds: 10       # for one program
  max_memory_mb: 256
```

An agent also needs the tool `run_python` in its own file, and the task must allow it.
Try it for free: [examples/sandbox](../examples/sandbox/README.md).

## What a program gets

| It has | It doesn't have |
|---|---|
| A **copy** of the task's files, as its current folder | Your files, or any other folder of your computer |
| Python 3.14 and most of its standard library | Packages from pip, such as `numpy` |
| Text you or the agent give it as input | The network |
| A folder for temporary files, a clock, random numbers | Other programs, threads, your environment variables and keys |

It is about 8 times slower at calculating than normal Python, and starts in about a third of a second.

**What comes back:** new and changed files, if the program ended by itself, and only through the same checks as
`write_file`: the task's `write_paths`, the size of a file, the quota. Links and unusable file names never come back, and
the agent is told. What the program deleted stays in the workspace.

## Let ORBIS check a program

```yaml
verification:
  - type: program_output
    path: slugify.py
    cases:
      - {input: "Hello World", output: hello-world}
      - {input: "3 ideas, 2 days", output: 3-ideas-2-days}
```

ORBIS runs the program itself, in a fresh box for each case, and compares the output outside of it. So a program can't
declare itself correct. The agent learns which input went wrong, never what the right answer is. Line endings and empty
space at the end don't count. This check runs the agent's program without asking you, because your task asks for it.

## How the box works

The box's Python is compiled to **WebAssembly**. Such a program can do only what it is handed, and it is handed two
folders to write in, its own library, and files for its input and output. [Wasmtime](https://wasmtime.dev) runs it.
Around that is a second wall: a process of its own, without your environment variables, which ORBIS ends when the program
uses too much time, prints too much or writes too much.

- **Where its Python comes from:** [a workflow](../.github/workflows/sandbox-python.yml) in this repository compiles it from
  Python's own source. Two builds gave exactly the same files. ORBIS knows the fingerprints of the result and refuses any other file, each time it is used.
- **No way around it:** if the box is missing or changed, the run is rejected before it starts.
- **Everything is in the trace:** which program ran (SHA-256), how it ended, and which files came back. A replay uses the
  recorded result and runs nothing.
- **Callers from outside** (`orbis mcp serve`, `orbis a2a serve`) can't use the box.
- **Agents made by other agents** get `run_python` only if your template names it and `run_risk` is `low`.

## What it is not

- **Not a promise.** It is a strong wall against mistakes and ordinary attacks. Wasmtime had critical holes in 2026, and
  somebody may know one that nobody else does. An agent can't choose the WebAssembly code, only the Python text that the
  known Python reads, which makes such holes much harder to use. `orbis sandbox test` shows that known attacks fail, not
  that no attack can work.
- **Not quite the same on Windows.** There, a program can't delete a file while it is open, so Python's
  `tempfile.TemporaryFile` fails in the box. `NamedTemporaryFile` works.
- **Not exact about disk space.** ORBIS looks at the folder many times a second. A fast program can write some more than
  its limit before it is stopped (up to 46 MB with a limit of 5 MB in our trial). Hiding doesn't help it: files that are
  deleted but still open count too, and a folder that ORBIS can't look into (a path of more than 500 characters, or a
  folder that moves at every look) ends the program.
- **A file from the box is still untrusted.** A program can write anything into the files it gives back. Read them before
  you run them outside the box.
