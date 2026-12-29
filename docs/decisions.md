# Decision log

Each entry records what was decided, by whom, when, and why. Newest first.

## D-035: work is checked even if the agent never said it was done (owner, 2026-12-30)

In [a test](../evaluations/programs/README.md#why), 22 of 36 runs of a small model used up their turns without saying that they
were done, and 17 of those programs were right. ORBIS had counted them all as failed. Now a run that stops **before it goes over
a limit** of turns, tool calls, tokens or cost is checked once more. Only the checks decide, as before, and the record says that the
agent did not finish by itself. Two things stay strict: a run that went over a limit doesn't pass, and a reviewer's
verdict counts only if the reviewer finished. Recordings made before this replay as they did then.

## D-034: plan for Milestone 11 accepted, agents that ask each other (owner, 2026-12-25)

The [plan](milestone-11.md) is accepted, after a first test with a small real model. It comes into the main version after
v0.7.0 is published. **Questions stay off by default,** until a test with tasks that weren't built for them shows that they help.

## D-033: a real browser tests the page (owner, 2026-12-24)

**Playwright** opens the page of `orbis open` in a real browser on GitHub's computers, with every change. It is a tool for that
one job, pinned to one version. People who install ORBIS don't get it. The owner also agreed to merge the page after v0.6.1
and Milestone 9.

## D-032: next comes a page to watch and steer your agents (owner, 2026-12-24)

The owner chose [Milestone 10](milestone-10.md) from three suggestions: `orbis open`, a page in the browser, on this computer
only. It needs no new package.

## D-031: plan for Milestone 9 accepted, agents run programs in a closed box (owner, 2026-12-24)

The [plan](milestone-9.md) is accepted. The owner first allowed only a trial, then the rest if it also held on Windows,
which it did:

1. **Programs run in Python compiled to WebAssembly,** never directly on the computer. Off unless the policy says so.
2. **The package `wasmtime` is an optional extra:** `pip install "project-orbis[sandbox]"`.
3. **A person approves each program** unless the operator switches that off.
4. **ORBIS builds the box's Python itself,** from Python's own source, on GitHub's computers.

## D-030: plan for Milestone 8 accepted, agents that create agents (owner, 2026-12-24)

The [plan](milestone-8.md) is accepted with its recommendations:

1. **A planner agent may create specialists** from a template in the operator's policy, within one budget. At first at
   most 12 for one task, 3 of them at the same time.
2. **ORBIS asks a person before each new team starts.** The operator can switch that off.
3. **A created agent is gone after its task,** unless a person keeps it.
4. **Agents work together through files, notes and the planner,** not in an open chat.
5. **Which real model tests it is decided later.** It needs a download or money.

## D-029: v0.6.0 published, and easy installing comes next (owner, 2026-12-24)

1. **v0.6.0 is published** as a pre-release.
2. **ORBIS shall be easy to install:** `pip install project-orbis`. Registering on PyPI and publishing there stay the
   owner's own steps ([releasing.md](releasing.md)).

## D-028: results added, and v0.6.0 prepared (owner, 2026-12-23)

The results of the real-model test are merged, and **v0.6.0 is prepared** with all of Milestone 7
([notes](releases/v0.6.0.md)). The owner publishes it.

## D-027: a real-model test of comparisons, and skills in an open format (owner, 2026-12-23)

1. **Two versions of an agent are compared with a real, free local model.** It is downloaded for the test and deleted
   afterwards. The method was written down before the download.
2. **Skills use the open [Agent Skills](https://agentskills.io/specification) format** ([plan](milestone-7-skills.md)).
   ORBIS uses only a skill's text: it can't allow a tool, and its scripts are never run.

## D-026: plan for Milestone 7 accepted (owner, 2026-12-23)

1. **The [plan](milestone-7.md) is accepted:** measure first (`orbis compare`), and only then let anything propose
   changes. An agent may propose instructions only, and a person accepts them.
2. **Steps 0, 2 and 3 are merged** after v0.5.0 is published, so they aren't part of that release.
3. **The comparison with a real model is not decided yet.** It needs a download of about 3.3 GB.

## D-025: v0.5.0 published (owner, 2026-12-23)

**v0.5.0 is published** as a pre-release ([notes](releases/v0.5.0.md)), with M4, M5 and M6's first part. The reason not to
wait: v0.4.0 can show a disguised file name in an approval question, and v0.5.0 fixes that.

## D-024: v0.4.0 published; plans for M4, M5 and M6 accepted (owner, 2026-12-23)

1. **v0.4.0 is published** as a pre-release, with two bug fixes that v0.3.1 also needs.
2. **The plans for M4, M5 and M6 are accepted** with all their recommendations. M4 was merged first; M5, the
   review fixes and M6's first part after the owner had seen the demo and said yes the same day.
3. **A team is compared with one agent on a free local model,** which is deleted after the test.
4. **Changes reach `main` through pull requests,** as the rule "protect main branch" asks. The commit of v0.4.0
   was still pushed directly, by Claude, using the owner's right to bypass the rule. It had passed every
   required check.

## D-023: memory step 5 accepted; automatic dictionary training postponed (owner, 2026-12-23)

1. **Step 5, the agents' memory tools, is accepted**, including that tasks sent through `orbis mcp serve` get
   no memory.
2. **Automatic dictionary training (part 3 of the shrink round) is postponed.** It was measured, not built:
   notes shrink from 1,292 to 835 bytes per version, but forgetting something a dictionary learned from
   takes 1,212 ms instead of 125 ms and leaves the file 54.7% bigger until a new one is trained
   ([third results](../evaluations/memory/results/2026-12-22-win11-laptop-index.md), and the table in
   [milestone-3.md](milestone-3.md)).

## D-022: three fixes before step 3; v0.3.1 prepared from a release branch (owner, 2026-12-22)

The owner found three gaps, each fixed with tests that failed first:

1. **Credential shapes:** trace redaction hid only Anthropic- and OpenAI-shaped keys. One shared list
   ([secret_shapes.py](../src/orbis/secret_shapes.py)) is now used for traces, checkpoints, recordings,
   evidence bundles, errors on screen or returned to an MCP caller, and the memory store.
2. **Memory scope limit:** it counted only piece data, so identical content under many names grew the file
   without limit. It now counts names, provenance and manifest rows too, and versions per scope are capped.
3. **Memory names and provenance** are checked for secrets, not only the content.

v0.3.0 has gap 1, so **v0.3.1** fixes it. It is cut from a `release/0.3.x` branch made from the `v0.3.0` tag,
with only fix 1 backported, so the patch release doesn't ship the unfinished memory store or its new
dependency. CI runs on `release/**` branches too. The owner reviews the release notes before it is
published. `main` is now version `0.4.0.dev0`.

## D-021: two additions to Milestone 3; step 0 before step 2 (owner, 2026-12-22)

1. **Small notes:** the benchmark gets a `notes` corpus (many short notes, 200 bytes to 8 KB, with small
   edits), and the chunk-size sweep adds 1 KiB and 2 KiB averages (minimum a quarter, maximum 8 times the
   average). Small-note results are reported in their own table with all overhead counted, and the report
   says plainly if dedup doesn't help them.
2. **API-key shapes:** `memory_store` also refuses text containing common API-key or credential shapes, not
   only the secrets the policy names.
3. **Order:** step 0 is built now, before step 2. The search questions and the expected results are
   committed before any benchmark code or run.
4. `backports.zstd` stays approved for Python 3.11 to 3.13 only (D-019).

## D-020: Milestone 3 approved with the recommended answers; v0.3.0 published (owner, 2026-12-22)

[milestone-3.md](milestone-3.md) is approved, with these answers to its owner decisions:

1. **Approved** as written.
2. **Saving to memory needs approval by default:** `memory_store` is a sensitive tool unless the operator's
   policy sets `store_risk: low` (because of memory poisoning, T40).
3. **Summaries and embeddings come later,** in a future milestone; M3 has keyword search only, so it needs
   no model download and no paid API.
4. **The AI-judge verifier moves to M4,** next to the reviewer agent (it was deferred to M3 by D-010, O5).
5. **Benchmark data is local or generated only** for now. A downloaded codebase, JPEG or MP4 needs the
   owner's approval later.
6. **The chunker is plain Python,** with its measured speed reported honestly. A compiled chunker needs a
   new package and the owner's approval.

The owner also asked Claude to publish v0.3.0, which it did with the GitHub CLI as a pre-release
(<https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.3.0>); the tag `v0.3.0` points at commit
`16e4aa2`, the commit CI passed on. No other GitHub setting was changed.

## D-019: `backports.zstd` approved; Milestone 3 planned first; v0.3.0 prepared (owner, 2026-12-22)

1. **`backports.zstd` approved** as a runtime dependency for the memory store, **only on Python 3.11 to
   3.13** (`python_version < "3.14"`), with its exact version and hashes pinned in
   [pylock.toml](../pylock.toml). Python 3.14 has the same module in its standard library
   (`compression.zstd`, PEP 784), so nothing extra is installed there. Checked on PyPI on 2026-12-22:
   version 1.9.0, PSF-2.0 licence, wheels for CPython 3.11 to 3.13 on Windows and Linux. It is added in
   Milestone 3's step 0, after the plan is approved; it is not added yet.
2. **Plan before building:** the Milestone 3 plan, [milestone-3.md](milestone-3.md), including the benchmark
   plan, waits for the owner's approval before anything is built.
3. **v0.3.0 prepared, not published:** a [changelog](../CHANGELOG.md) and
   [release notes](releases/v0.3.0.md). The owner publishes the release and its tag on GitHub; Claude
   doesn't create tags or releases.

## D-018: Milestone 2.5 approved with three changes (owner, 2026-12-22)

[milestone-2-5.md](milestone-2-5.md) is approved, with:

1. A caller can use only project folders listed under `mcp_server.project_roots` in the policy; the default
   is none. New threat-model row T39: data leaving through returned deliverables.
2. Every result and every served run's trace says the verifiers were written by the caller, so
   "succeeded" means the caller's own checks passed.
3. MCP progress updates during a run; a caller's timeout cancels the run and is recorded.

Default session limits: 20 runs and $1.00. Everything else as written.

## D-017: ORBIS as an MCP server comes next, before the memory store (owner, 2026-12-22)

Resolves O1 (D-010). After Milestone 2, the owner chose to build the local `run_task_contract` MCP server
first, as Milestone 2.5, and then Milestone 3 (the memory store). Reason: it is the cheapest way to let
people use ORBIS from the tools they already have ([positioning.md](positioning.md) §7 item 4). The plan,
[milestone-2-5.md](milestone-2-5.md), waits for the owner's approval before anything is built. The other
settings chosen when the repository went public: first-time contributors' pull requests still need the
owner's approval before tests run.

## D-016: planning material removed before going public (owner, 2026-12-18)

1. The original vision brief (a PDF written as instructions for an AI coding assistant) is replaced by
   [vision.md](vision.md), a short public summary of the same vision and principles without the
   assistant instructions.
2. The alternative plan folder (`docs/alt-plan-from-project-thread/`, D-007) is removed.
3. Both are removed from the current files only. The git history is **not** rewritten, so earlier
   commits still contain them.
4. Conduct reports go through GitHub's private reporting for now, like security reports
   ([CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md)). The owner has switched private vulnerability reporting
   on.
5. The local backup of the history from before the 2026-12-14 rewrite (`refs/original`, never pushed) is
   deleted.

## D-015: the official name, and preparing to go public (owner, 2026-12-16)

1. **Name:** the official name stays the one at the top of the [README](../README.md). It is written out in
   full only there; everywhere else says "ORBIS" (a test checks this). The README states that the project
   is not affiliated with Orbis International or the FDA's Project Orbis. Trademarks and domains have not
   been checked.
2. **Package name:** `project-orbis`, which was free on PyPI when checked on 2026-12-16
   ([tech-stack.md](tech-stack.md#8-naming)). Nothing is registered yet.
3. **Public-release preparation:** install steps and an examples table in the README, a
   [security policy](../SECURITY.md), a [code of conduct](../CODE_OF_CONDUCT.md) (Contributor Covenant 3.0),
   and issue and pull request templates. The owner reviews all of it before the repository is made public;
   only the owner changes its visibility.

## D-014: criterion 12 closed on the scripted run (owner, 2026-12-15)

Milestone 2's acceptance criterion 12 ("the changelog example passes from its recording in CI") is closed on
the scripted run. Stated plainly: the useful job passes end to end with a scripted model in CI; no real model has passed it yet. The two local models tried failed honestly (`llama3.2:3b` and `qwen3.5:2b` on the small `hello-file` task, and `qwen3.5:2b` on this job), and the Claude live run is deferred until an API key exists.

What the scripted run proves: the harness, the read-only `git_log` MCP tool (called for real), the
workspace rules, the four verifiers, the diff and the evidence bundle work together end to end. What it does
not prove: that any model can do the job. The failed local run's recording is replayed in CI too, with the
same failed result.

## D-013: the useful job's live runs (owner, 2026-12-14)

1. **Local model:** the owner approved downloading `qwen3.5:2b` once, running the changelog job once with a
   recording, reporting the result honestly, and deleting the model. Done: the run **failed** (Ollama's
   default 4,096-token context window; see [milestone-2.md](milestone-2.md#live-runs)). Criterion 15 asks for
   an honest attempt, not a pass, so it is met.
2. **Claude:** the live Claude run (criterion 14) is **deferred**, as in D-011: it happens when there is an
   API key, with the owner's approval at the time. Until then the job's passing evidence is the scripted
   run in CI, which proves the harness, the tool and the verifiers, not a model's skill.

## D-012: `jsonschema` added; replay serves recorded MCP results; SDK for remote MCP (owner, 2026-12-13)

1. **`jsonschema` approved** as a runtime dependency, for full JSON Schema checks of every MCP tool's
   arguments before any sensitive tool can run. It brings four small packages of its own (`attrs`,
   `referencing`, `rpds-py`, `jsonschema-specifications`). Exact versions and hashes of every runtime
   dependency are pinned in [pylock.toml](../pylock.toml), made with `python -m pip lock .` (the standard
   lock format, PEP 751). Honest limits: `pip lock` is marked experimental, and a lock it makes is only
   guaranteed for the Python version and operating system it was made on (here Python 3.13 on Windows).
   CI still installs from `pyproject.toml`; a test checks that every runtime dependency is in the lock.
2. **Replay never calls an MCP server.** Recordings now keep the tool definitions a run used, each MCP
   call's result or error, and each approval decision. Replay serves them, still checks the recorded
   definitions against the pins the current policy approves, and stops at the first call that differs
   (strict mode).
3. **Remote MCP servers with sign-in (OAuth) will use the official MCP Python SDK**, added with the
   owner's approval when that work starts. Local servers over stdio keep the standard-library client.

## D-011: M1 criterion 17 closed on the local runs; `hello-file` asks for a final newline (owner, 2026-12-13)

1. **Criterion 17** (a live run with a real adapter, trace reviewed) is closed on the evidence of the two
   live local runs through the OpenAI-compatible adapter ([milestone-2.md](milestone-2.md#live-runs)). The
   live Claude run is **deferred**, not dropped: it happens when there is an API key, with the owner's
   approval at the time. Stated plainly: neither local run passed the task. What they showed is that the
   harness drives a real model end to end (tool calls, limits, workspace, verifier, trace) and catches a
   model's false claims of success.
2. **`hello-file`** now says in its requirements that the file must end with a newline. The verifier stays
   strict (exact bytes). The task as it was when the qwen run was recorded is kept, unedited, next to the
   recording ([hello-file-qwen3.5-2b.task.yaml](../examples/local/recordings/hello-file-qwen3.5-2b.task.yaml)),
   so that replay still matches; a test checks its hash against the recording's header.
3. **Step 3** starts with read-only MCP tools. Installing or downloading any MCP server or package needs
   the owner's approval first.

## D-010: Milestone 2 approved, with answers to O1 to O5 (owner, 2026-12-12)

The owner approved [milestone-2.md](milestone-2.md) as written, and answered its open questions:

| ID | Question | Decision |
|---|---|---|
| O1 | Move "ORBIS as an MCP server" earlier than M6? | **No, not now.** It stays in M6 and is revisited after M2 |
| O2 | Exit-test job | **The changelog job** on a copy of ORBIS's own repository |
| O3 | How agents touch real folders | **Copy-and-apply:** agents work on a copy, and changes reach the real folder only after the owner reviews them (`orbis diff`, then `orbis apply`) |
| O4 | Live runs | **Approved:** one live `hello-file` run on Claude now (M1 criterion 17). Downloading Ollama still needs the owner's go-ahead at the time |
| O5 | AI-judge verifier | **Deferred to M3** |

## D-009: Milestone 2 shape adopted from the positioning review (owner, 2026-12-12)

From [positioning.md](positioning.md) §7, the owner adopted three changes to Milestone 2:

1. **Useful-job exit test:** M2 is not done until one genuinely useful job runs end to end under
   governance, on real files, within budget, and passes its verifier.
2. **Build order:** OpenAI-compatible adapter, then record/replay, then MCP client with approvals, then
   resume, then more verifiers.
3. **Evidence bundle:** `orbis export <run-id>` writes one folder (or zip) with everything needed to check a
   run afterwards.

Not adopted yet: moving "ORBIS as an MCP server" earlier than M6. That is an open owner decision; until it
is made, the roadmap keeps it in M6. Detailed plan: [milestone-2.md](milestone-2.md) (not yet approved for
building).

## D-008: Server-side refusal fallback enabled by default for Claude (engineering, 2026-12-11)

When a Claude model declines a request for safety reasons, Anthropic's API can re-run it on a
recommended fallback model inside the same call (`fallbacks: "default"`). The Anthropic adapter turns this
on by default so a run is not lost to a classifier false positive. Effects:

- The trace records which model actually answered each turn.
- Cost is computed per attempt from the API's per-attempt usage, at each model's own price.
- An agent genome can turn it off with `model.options.fallbacks: "off"`.

## D-001 to D-006: Plan approval (owner, 2026-12-11)

| ID | Decision | Notes |
|---|---|---|
| D-001 | **Base plan:** the planning package in `docs/` is approved, plus three ideas from an alternative package written in another session (removed in D-016; still in the git history) | See D-002 to D-004 |
| D-002 | **Planted "bad instruction" test:** the Milestone 1 examples include an input file containing a prompt-injection attempt, and tests prove the harness contains it | Adopted from the alternative plan |
| D-003 | **Tamper-evident trace:** each trace event includes the hash of the previous event (a hash chain), and `orbis trace --verify` checks it | Tamper-*evident*, not tamper-*proof*: someone with write access to the database can recompute the chain. The final hash is printed at the end of each run so it can be noted elsewhere |
| D-004 | **Read-and-write file tools:** Milestone 1 ships `read_file` and `write_file`, both confined to the run workspace | Adopted from the alternative plan; previously `read_file` was M2 |
| D-005 | **First real model provider:** Claude through Anthropic's official Python SDK. The free OpenAI-compatible adapter (Ollama and others) follows in Milestone 2 | Live runs cost roughly $0.02 to $0.05 each and only happen with the owner's approval. Tests never call a paid API |
| D-006 | **License:** Apache-2.0. **Contributions:** Developer Certificate of Origin, with a `Signed-off-by:` line on every commit | |
| D-007 | **Alternative plan folder:** kept in `docs/alt-plan-from-project-thread/` as reference, to be deleted later once nothing in it is still needed | Deleting it requires the owner's go-ahead. Removed in D-016 |
