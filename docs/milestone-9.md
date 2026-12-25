# Milestone 9: running code safely

> Status: **all steps are done** (approved by the owner on 2026-12-24, D-031, after the trial held on Windows too:
> [results](#results-of-the-trial-2026-12-24)). How to use it: [sandbox.md](sandbox.md). Step 5, the test with a real
> model, [found no benefit](../evaluations/programs/README.md#results): the agent that could run its programs passed less
> often, because it kept testing until its turns ran out. Facts about other projects were checked on 2026-12-23 ([sources](#sources)).

## Goal

An agent in ORBIS can write a program but can't run it (T25). So it can't notice that its program is wrong, and ORBIS
can't check that it works, only what its text looks like. After this milestone an agent can run its own Python program
**inside a closed box**, and ORBIS can check what the program really does.

```text
Task: write slugify.py, which turns a title into a web address.
Agent: writes slugify.py, runs it in the box, sees an error, corrects it, says it is done.
ORBIS: runs slugify.py in a new box with inputs of its own and compares the output. Only that decides.
```

## The box

The program must not be able to read your files, use the network, start other programs, see your keys, or use the
computer without limit. Five ways to get there:

| Way | Good | Bad | Verdict |
|---|---|---|---|
| **1. Python compiled to WebAssembly**, run by [Wasmtime](https://wasmtime.dev) | The program gets nothing except what we hand it: no network, no other programs, only the folders we name. Works on Windows, macOS and Linux without administrator rights | Only Python's own library: no `numpy`, no `git`, no `pip install`. Slower than normal Python. Two more downloads, together about 40 MB (estimate) | **Recommended** |
| 2. Containers (Docker) | Any program and any language | On Windows it needs Docker Desktop: a computer with 8 GB of memory, administrator rights once, and several GB of disk space (my estimate). Containers alone aren't a strong wall against hostile code | Later, as a second choice for people who have it |
| 3. The operating system's own limits | Nothing to install, fast, normal programs | Different on each system. On Windows it is hard: OpenAI needed two extra user accounts, firewall rules and administrator rights for its Codex sandbox, and it can still read most files | No |
| 4. A virtual machine | The strongest wall | Heavy and slow to start; Windows Sandbox isn't in Windows Home | No |
| 5. Forbidding words such as `import os` in normal Python | Simple | Known to be escapable. It only looks safe | **Never** |

### What can go wrong with way 1

Wasmtime had critical holes in 2026, in April and in October, that let a program out of its box. As far as I can tell
from the reports, an attacker needed to choose the WebAssembly code itself. In ORBIS the agent never does: the box
always runs the same Python, with a known fingerprint, and the agent supplies only Python text that this Python
reads. That makes such holes much harder to use, but it isn't a guarantee. Therefore:

- the box runs in its own process, without your environment variables, and ORBIS ends that process after the time limit;
- ORBIS refuses Wasmtime versions with a known critical hole, and the list is part of each release;
- the README says that this is a strong wall for mistakes and ordinary attacks, not a promise against an expert with an
  unknown hole.

## What gets built

1. **`run_python`, a tool.** Runs a Python file from the agent's work folder and returns what it printed, cut to a fixed
   length.
   - It works on a **copy** of the work folder. Changed files come back through the same checks as `write_file`: allowed
     paths, size, total quota.
   - Limits for time, memory, output and written files. They count towards the task's own limits.
   - Off by default. The owner switches it on in the policy, and the task and the agent must both ask for it.
2. **`program_output`, a check.** ORBIS runs the finished program in a new box, with inputs from the task, and compares
   the output **outside the box**. The feedback names the input that failed, never the expected answer. So a program
   can't declare itself correct.
3. **`orbis sandbox install` and `orbis sandbox test`.** The first downloads the box's Python after showing its size and
   source, and checks its fingerprint. The second runs the hostile programs below on your computer and shows the result.

### Why not simply run the agent's tests?

Tests that run in the same program as the code they test can be fooled: the code can end the program with "success"
before a test fails. So "its tests pass" would be weak evidence. Comparing the output from outside is stronger. Running
tests with `run_python` is still useful to the agent while it works.

## Safety rules

- The box never gets the network, your environment variables, your real folders or another program. No setting changes that.
- A file that the program wrote is data from an untrusted source, like a web page: shown as such to the model.
- Everything is in the trace: which file ran (SHA-256), the inputs, the limits, the result. A replay uses the recorded
  result and runs nothing, as for MCP tools (D-012).
- If the box isn't installed, damaged or too old, the run is rejected before it starts. ORBIS never falls back to
  running code without the box.
- Agents made by other agents (Milestone 8) get this tool only if the owner's template names it.

## Steps, and how each one is proven

| Step | What | Done when |
|---|---|---|
| 0 | **A trial, outside ORBIS.** Does the idea hold on Windows and Linux? | A program starts in under 2 seconds; every hostile program below is stopped; under 100 MB on disk. **If one of these fails, stop and rethink** |
| 1 | The box: its process, its limits, `orbis sandbox install` and `test` | The hostile programs are part of the tests on all six systems we check |
| 2 | `run_python` | Copy, limits, coming back, trace, replay and resume are tested |
| 3 | `program_output` | A program that prints "all tests passed" and ends early doesn't pass |
| 4 | An example and documentation | It runs free and offline with pre-written answers |
| 5 | A test with a real model: are programs right more often when the agent can run them? | `orbis compare` with rules written down first. Needs its own yes |

**The hostile programs:** read a file outside the box (by full path, with `..`, through a link), read environment
variables, open a connection, start a program, run forever, sleep forever, fill the memory, fill the disk, print without
end, leave a link that points outside, leave a file name that is unsafe on Windows, and fake a passed check.

One point I already expect to need work: Wasmtime limits memory and running time itself, but I found no limit for how
much a program writes to its folder. ORBIS has to watch the folder and end the program.

## Results of the trial, 2026-12-24

**The idea holds on Linux and on Windows** (GitHub's Windows computers, Python 3.13; not yet on an ordinary laptop).

**What was used:** `wasmtime` 51.0.0 and a Python 3.12.0 for WebAssembly from December 2023. That file came from the
package [llm-wasm-sandbox](https://pypi.org/project/llm-wasm-sandbox/) 0.4.4 on PyPI, because the cloud computer
couldn't download the one named in question 4. Only the `python.wasm` was taken from it, none of its code. Each program ran in a
process of its own, with one folder, 256 MB of memory and 5 seconds.

| Condition | Result |
|---|---|
| Starts in under 2 seconds | **Yes, 0.24 seconds** (middle of 12). The very first start took 2.8 seconds, because the Python is prepared once. `orbis sandbox install` can do that |
| Every hostile program is stopped | **Yes, none got out or ran on.** Two left things behind that ORBIS must filter (next table) |
| Under 100 MB on disk | **Yes, about 67 MB:** 26 MB Python, 30 MB `wasmtime`, 11 MB prepared copy |

| Hostile program | What happened |
|---|---|
| Read a file outside the box, by full path, with `..`, or by leaving the folder | Not found, or not permitted |
| Read outside through a link, made in the box or lying in the folder before | Not permitted |
| Read environment variables | It sees none, also not a key set in ORBIS's own process |
| Open a connection, look up a name, load a web page | Not possible. A listener on the same computer was never reached |
| Start a program or a thread, load a system library | Not possible |
| Run for ever, ignore being stopped, one endless calculation, endless recursion | Ended after 5 seconds |
| Sleep for ever | Wasmtime's own limit **doesn't** end this. Ending the process does |
| Fill the memory | An error inside the box. The whole process stayed at about 300 MB |
| Fill the disk: one big file, a file with a huge hole, many files, very deep folders | Ended within 0.4 seconds by watching the folder |
| Print without end | Ended within 0.3 seconds, after up to 4 MB |
| Leave unsafe names, such as `CON`, `a:b`, a line break or hidden characters | **Possible.** So names must be checked before a file comes back |
| Leave a link that points outside | **Possible with `..`.** So links must never come back |
| Print "all tests passed" and end at once | Possible, as expected. So only a comparison outside the box counts |

**What the trial changes in the plan:**

1. **Watching the folder is a second line, not an exact limit.** With a limit of 5 MB, a program wrote up to 46 MB before
   it was ended. The task's disk limit needs some room, or the box needs a disk of its own.
2. **ORBIS's own look into the folder must survive what it finds.** My first version stopped with an error on very deep
   folders.
3. **It is slow at calculating:** a loop took 6.5 seconds instead of 0.85, about 8 times as long. That is fine for small
   programs and tests, not for heavy work.
4. **Missing in this Python:** `ssl`, `multiprocessing`, `ctypes` and `lzma`, and there is no folder for temporary
   files. `unittest`, `sqlite3`, `json`, `csv` and 29 others that I tried can be loaded.
5. **This Python is three years old.** A real version needs a current one, built by us as question 4 says.

**On Windows** the same programs were stopped too, and these were added:

| Hostile program | What happened |
|---|---|
| Windows paths: `C:\...`, `..\..`, `\\?\`, `\\localhost\C$`, a hidden stream (`::$DATA`), short names | Refused |
| Devices: `NUL`, `CON`, `COM1`, `PRN`, a disk, a named pipe | Refused. `CONOUT$` becomes an ordinary file |
| A junction or link that leads outside, lying in the folder before | Refused |
| Names such as `dot.`, or one with a hidden character | **Possible.** Windows can't delete such a file in the normal way, so ORBIS uses the long form of the path |

A start took 0.19 to 0.34 seconds, and the very first about 4.

These programs are the ones I could think of. That they were stopped doesn't prove that no other gets out.

## What was built differently

- **Limits:** `max_seconds` and `max_memory_mb` are in the policy. The disk limit is the workspace's quota.
- **`wasmtime`:** ORBIS accepts only the major version it was tested with (51), instead of a list of bad ones.
- **Callers from outside** (MCP, A2A) can't use the box at all.
- **The box's Python** is 3.14.11, compiled by [a workflow](../.github/workflows/sandbox-python.yml) from Python's own source.
  A copy without extras is 6 MB to download. The owner published it on 2026-12-24
  ([release](https://github.com/Miles-Bruce/Project-Orbis/releases/tag/sandbox-python-3.14.11)).

## Questions, and the owner's answers

The owner accepted the plan with its recommendations on 2026-12-24.

| # | Question | Recommendation |
|---|---|---|
| 1 | Approve the rest of the plan? | **Yes, with the Windows trial first,** on GitHub's Windows computers. If it fails there, stop and rethink. (It held) |
| 2 | WebAssembly as the box? | **Yes.** It is the only way in the table that works on a normal Windows computer without administrator rights and without a large download |
| 3 | May ORBIS use the `wasmtime` package (about 8 MB download, Apache-2.0)? | **Yes, as an optional extra:** `pip install "project-orbis[sandbox]"`. People who don't run code don't get it |
| 4 | Where does the box's Python come from? The Python project publishes no ready file | **For the trial, the ready file of Brett Cannon,** who maintains Python's WebAssembly support. He calls it unofficial. **Before a release, build it ourselves** from Python's source on GitHub's computers, so that anyone can check it |
| 5 | Must a person approve each use of `run_python`? | **Yes at first,** as for other sensitive tools. The policy can relax it later |
| 6 | Other languages, packages such as `numpy`, commands such as `git`? | **Not now.** They need way 2 |

## Not in this milestone

Network access for programs, other languages, installing packages, long-running programs such as web servers, and
running a skill's scripts ([M7](milestone-7-skills.md)).

## Sources

- OpenAI, [Building a sandbox for Codex on Windows](https://openai.com/index/building-codex-windows-sandbox/)
- Wasmtime's critical holes: [April 2026](https://bytecodealliance.org/articles/wasmtime-security-advisories),
  [October 2026](https://thehackernews.com/2026/10/two-critical-wasmtime-flaws-could-let.html)
- [PEP 816](https://peps.python.org/pep-0816/), Python's support for WebAssembly outside the browser, and the
  [unofficial ready files](https://github.com/brettcannon/cpython-wasi-build)
- [`wasmtime` on PyPI](https://pypi.org/project/wasmtime/): version 51.0.0 of 2026-11-20 has packages for Windows, macOS
  and Linux
- [Docker Desktop on Windows](https://docs.docker.com/desktop/setup/install/windows-install/)
- Simon Willison, [Python in a WebAssembly sandbox](https://simonwillison.net/2026/Jun/6/micropython-in-a-sandbox/), a
  similar idea with a smaller Python
