# Milestone 2: provider independence, real tools, and evidence

> Status: **approved 2026-12-12** ([decisions.md](decisions.md), D-010); steps 0 to 8 are built. The useful job passes end to end with a scripted model in CI; no real model has
> passed it yet (D-014). The live Claude run is deferred (D-013).
> Shape adopted from [positioning.md](positioning.md) §7 (D-009). A step counts as done only when its code
> and tests exist; progress is tracked in the build-order table.

## Goal

> Prove that ORBIS is **not tied to one AI company**, can use **real outside tools safely**, can **survive a
> crash**, can **replay a run for free**, and can hand over **an evidence bundle** that someone else can check,
> and finish by doing **one genuinely useful job** under all of those rules.

Milestone 1 showed the harness works on toy tasks. Milestone 2 shows it is worth using.

## The exit test: one useful job, end to end

M2 is done only when this job passes. A demo task alone is not enough.

**The job:** update `docs/CHANGELOG.md` in a copy of ORBIS's own repository from its git history.

| Rule | How it is enforced |
|---|---|
| The agent may **read** git history | Through an MCP server's read-only tools, granted by name in the task contract |
| The agent may **write only inside `docs/`** | The workspace jail plus a new `write_paths: ["docs/"]` rule in the task contract |
| Nothing outside `docs/` may change | A `files_unchanged` verifier compares every other file with the starting copy |
| The result must be correct | Verifiers check that the changelog exists, has the expected heading, and mentions every commit in a fixed range (listed in the task file, so the check is repeatable) |
| It must stay cheap | `max_cost_usd: 0.50`, with the cost cap enforced *before* each model call (step 0) |
| It must be checkable afterwards | `orbis export` produces a bundle, and `orbis verify-bundle` checks it on a clean machine |
| Your real files are only touched with your say-so | The agent works on a copy. `orbis diff` shows the changes and `orbis apply` copies them back (decision O3) |

It must pass three ways:

1. **Live on Claude.** This is paid and needs the owner's approval at the time.
2. **Live on a free local model** through the OpenAI-compatible adapter. This needs Ollama installed, which
   is also the owner's call. Small local models may not be capable enough; if so, that is reported honestly.
3. **Replayed from a recording** in CI, for free, with the same result.

> **As it turned out (D-013, D-014):** the useful job passes end to end with a scripted model in CI; no real model has passed it yet. The two local models tried failed honestly (`llama3.2:3b` and `qwen3.5:2b` on the small `hello-file` task, and `qwen3.5:2b` on this job), and the Claude live run is deferred until an API key exists. Criterion 12 is closed on the scripted run
> (D-014); criterion 15 on the honest local attempt (D-013); criterion 14 is deferred.

## Build order

This is the order adopted in D-009. Each step ships with its tests and doc updates in small, signed-off
commits, and each step leaves the project working.

| Step | What | Why this position |
|---|---|---|
| 0 ✅ | **Groundwork:** store the exact task, agent and policy documents with each run, not just their hashes; enforce the cost cap *before* each model call | Export needs the documents. The cost fix closes the overshoot documented in the README |
| 1 ✅ | **OpenAI-compatible adapter** | Proves provider independence first, and gives a free local option for everything after |
| 2 ✅ | **Record and replay** | Makes every later step testable for free, including MCP and resume scenarios |
| 3a ✅ | **MCP client, read-only tools** | The first real outside tools, starting with the safest kind (D-011) |
| 3b ✅ | **Approvals** for sensitive tools | A human in the loop for anything that can change things |
| 4 ✅ | **Resume** | Builds on recorded runs and the approval flow |
| 5 ✅ | **More verifiers** | What the useful job needs: `json_schema`, `file_contains_all`, `file_matches`, `files_unchanged` |
| 6 ✅ | **Project-folder mode** (`orbis diff`, `orbis apply`) | Needed so the useful job can work on a real folder safely |
| 7 ✅ | **`orbis export` and `orbis verify-bundle`** | Packages everything above into one checkable bundle |
| 8 ✅ | **The useful job** (example, recording, docs) and the live runs, **only with approval** | The exit test |

## Step details

### Step 0: groundwork

> **Done 2026-12-12.** As built:

- **Documents stored with the run.** The canonical task, agent and policy documents, and their hashes,
  are part of the first trace event (`run.created`). That makes them hash-chained like every other
  event. A test proves the stored documents hash to the values in the run record.
- **Token and cost caps before each call.** Before each model call, the harness assumes the worst: every
  attempt reads the whole conversation and writes a full-length reply.
  - **Counting attempts:** with server-side fallback (D-008) on, a call counts as two billed attempts. The
    second is priced at the most expensive documented fallback target, or at the highest Anthropic price
    if the target isn't listed.
  - **Estimating input:** the first request counts one token per byte plus 1,000 tokens of overhead.
    After that, the provider's own count for the previous request is used, plus everything added since.
  - **What happens:** if a full-length reply could break a limit, the reply limit for that call is
    lowered (`budget.reply_capped` event). If fewer than 1,024 tokens would remain, the run stops with
    `budget_exceeded` *before* calling.
  - **Backstop:** the old after-reply check stays, in case a provider reports more than estimated.
- **What it means in practice:** with a $0.10 limit on Claude Opus 5.5, replies are capped at about 1,500
  tokens. Budgets below about $0.05 can't make even one safe call to that model. The README caveat is gone,
  and security invariant 4 is tightened.

### Step 1: OpenAI-compatible adapter

> **Done 2026-12-13.** As built: [src/orbis/models/openai_compat.py](../src/orbis/models/openai_compat.py),
> standard library only (no new dependency). Policy `endpoints` (kind `openai_compatible`, `base_url`,
> `api_key_env`, `max_tokens_field`, `allow_insecure_http`, `max_retries`) and `provider/*` wildcard prices.
> Both example tasks pass through both real adapters against local stub servers. Also fixed while testing:
> a run's final reason is now the stored, redacted copy, so the CLI can never print a secret.

- Uses the **chat completions** request format, the common ground shared by Ollama, vLLM, LM Studio,
  llama.cpp and OpenAI itself.
- **Recommended:** a small HTTP client with no vendor SDK, because these servers differ from OpenAI's own
  API in small ways. This is an engineering decision, confirmed when building.
- **The endpoint comes from the operator policy only**, never from a task or agent file. A task cannot send
  your data somewhere else (T32).
- **"Free" is never assumed.** A local model gets price 0 only if the policy says so. Otherwise the
  existing unknown-price rule rejects the run.
- The tool-call format is translated into ORBIS's provider-neutral types. Malformed tool calls from weaker
  models become clear errors returned to the model, never crashes.
- **Tests:** a local stub server, as for the Anthropic adapter. No network, no cost.
- **Exit:** `hello-file` and `injection-guard` pass through both adapters with scripted stubs, and live on
  Ollama if the owner approves the install.

### Step 2: record and replay

> **Done 2026-12-13.** As built: [src/orbis/models/recording.py](../src/orbis/models/recording.py),
> `orbis run --record`, `orbis run --replay FILE [--lenient]`, `Harness.run(..., record=True)`,
> `orbis.ReplayAdapter`, and `orbis.trace.comparable()`.
>
> - **Format:** JSON Lines. A header records the provider, the model, its declared fallback models (so
>   replay budgets exactly as the live run did) and the original run ID. Then one line per call: the hash
>   of the normalised request, the request itself, and the response or the error.
> - **Strict and lenient replay:** strict (the default) stops at the first difference and names it, for
>   example `request.messages[0].text differs`. Lenient writes a `replay.diverged` event and carries on,
>   which keeps old recordings useful after an intentional prompt change.
> - **Safety checks:** a replay whose model differs from the agent file's model is rejected.
>   Recorded errors replay as the same failure.
> - **Known limit:** a recording is tied to the prompts this version of ORBIS builds. If a later change
>   alters them on purpose, strict replay of an old recording diverges. Re-record, or use `--lenient`.
>
> The first saved real run is
> [examples/local/recordings/hello-file-qwen3.5-2b.jsonl](../examples/local/recordings/hello-file-qwen3.5-2b.jsonl)
> (see "Live runs" below). It replays in under a second, and CI replays it on every change.

- `orbis run --record` saves every model request and response to `recording.jsonl` in the run folder.
  Secrets are redacted.
- `orbis run --replay <file>` uses a replay adapter. Before answering each turn, it checks that the request
  matches the recorded one by comparing the hash of the normalised request. A mismatch stops the run with
  "replay diverged at turn N", showing what differed.
- **"Replays identically" is defined precisely:** the same sequence of events with the same payloads,
  ignoring timestamps, run IDs and durations, and the same verifier results.
- **Privacy:** recordings contain prompts and file contents. They are stored locally and never uploaded,
  and the docs say so plainly (T29).

### Step 3: MCP client and approvals

> **Step 3a done 2026-12-13** (read-only tools first, D-011). As built:
> [src/orbis/mcp.py](../src/orbis/mcp.py), `orbis mcp tools <server>`, and the example
> [examples/mcp/](../examples/mcp/) (a small read-only `git_log` server, written for ORBIS, standard library
> only). Nothing was installed or downloaded.
>
> - **No SDK:** the client uses the standard library, like the step 1 adapter. The official MCP Python SDK
>   would be a new dependency, which needs the owner's approval, and stdio is simple enough without it.
> - **Protocol:** MCP 2026-07-28 removed the `initialize` handshake; every request now carries its version.
>   ORBIS probes with `server/discover` and falls back to the 2025 handshake for older servers (versions
>   2024-11-05 to 2025-11-25). The policy can force one with `protocol:`.
> - **Names:** tools appear as `mcp__<server>__<tool>`, not `mcp.<server>.<tool>` as planned, because
>   Claude's and OpenAI's tool-name rules don't allow dots.
> - **Approval:** a tool exists for agents only if the policy lists it with its pin (a hash of name,
>   description and input schema). `orbis mcp tools <server>` shows each tool's pin and state: approved,
>   not approved, changed, or missing. A changed or missing tool rejects the run before the model is
>   called. Servers start only when a run is actually granted one of their tools, and stop when it ends.
> - **Risk:** `sensitive` unless the policy says `risk: low`; the server's annotations are ignored. Until
>   step 3b, sensitive tools are refused, so only operator-approved read-only tools can run.
> - **Untrusted data:** the description shown to the model is labelled as coming from the server and
>   capped at 2,000 characters. Output is capped and labelled like file contents. A server's error text is
>   labelled too, and its log (stderr) goes only to the trace. Images and audio are replaced by a short
>   note. A server that writes anything but MCP messages to stdout is stopped.
> - **Arguments** get full JSON Schema checks with the `jsonschema` package (added 2026-12-13, D-012): the
>   tool's schema is checked when the run connects, and every call's arguments before the call (and
>   before any person is asked to approve it). Remote `$ref`s are never fetched. *Correction (2026-12-14):
  as first built this was not true. jsonschema's default still downloads a `$ref` that points at a web
  address, and the test missed it because its address could never answer. Fixed during step 5: every
  validator now gets an empty registry (`orbis/schemas.py`), and the test uses a local server that must
  receive no request.*
> - **Known limits:** if a server crashes mid-run, its tools report "not available" for the rest of the
>   run (no automatic restart). On Windows, stopping a server stops that program but not any helper
>   programs it started itself. Only local servers over stdio; no remote servers or sign-in.
> - **Replay (D-012):** a recording keeps the tool definitions the run used and every MCP call's result or
>   error, so replay starts no server and calls nothing. The recorded definitions must still match the
>   pins in the current policy. A call that differs from the recording stops a strict replay ("replay
>   diverged at MCP call N"). File tools still run for real during replay, in the replay's own workspace.
> - **Tests:** a fake server in `tests/` covers both protocol versions, pinning, risk, failures, timeouts,
>   size caps, hostile output, the minimal environment, and that servers are stopped after a run.

**MCP client** (spec 2026-07-28; support in the official Python SDK is checked when building):

- MCP servers are declared **only in the operator policy**: command, arguments, and the environment
  variables passed to them. Secrets are not passed unless listed by name.
- **Transport:** local servers over stdio only in M2. Remote HTTP servers, with their sign-in flows, come
  later.
- Tools appear as `mcp__<server>__<tool>` (built as this; see above) and must be granted by name, exactly
  like built-in tools (genome ∩ task ∩ policy).
- **Risk defaults to `sensitive`.** Hints the server gives about itself, such as "read-only", are untrusted
  and never lower the risk. Only the operator policy can mark an MCP tool `low` risk.
- **Pinning:** the hash of each tool's name, description and input schema is recorded when the operator
  approves the server. If a server later changes a tool definition, that tool is refused until re-approved
  (T28).
- Descriptions and outputs are untrusted: wrapped, size-capped, redacted, and traced, like file contents
  in M1.
- **Honest limit:** ORBIS controls *which calls are made*. It does not control *what the MCP server
  program does internally*, which runs with your user account's permissions (T27). Only connect servers you
  trust.
- **Tests** use a tiny fake MCP server in `tests/`, so they don't depend on any third-party server. For the
  useful job, a maintained git MCP server is used if one supports the current spec. Otherwise ORBIS ships a
  small read-only example server with one `git_log` tool.

> **Step 3b done 2026-12-13.** As built: [src/orbis/approvals.py](../src/orbis/approvals.py) and the
> approval step in the harness, as planned below, plus:
>
> - **Governance:** a sensitive tool can be granted only in a `supervised` run. A `bounded` run (nobody
>   watching) that is granted one is rejected before it starts.
> - **Order of checks:** permission, then full argument checks, then the person. Nobody is asked to
>   approve a call that would fail anyway.
> - **Only a clear yes counts:** the terminal accepts `y` or `yes`; the library accepts `True` or an
>   `ApprovalDecision(approved=True)`. Anything else, an error in the approver, or silence is a no.
> - **While waiting**, `orbis status` shows the run as `awaiting_approval`, `orbis cancel` works, and
>   the waiting time is added back to the run's time limit. Ctrl+C cancels the run.
> - **Replay** serves recorded decisions and never asks anyone.
> - **Settings:** the policy's `approval_timeout_seconds` (default 600).
> - **Not tested by machine:** the live terminal prompt's keyboard reading (Windows and Unix versions) is
>   covered only through a stand-in reader in the tests; the owner can try it with a real sensitive tool.

**Approvals** (T18):

- In `supervised` mode, a sensitive tool call pauses the run and asks you. The prompt shows the tool, its
  arguments (redacted and shortened) and its risk level; you answer approve or deny, once per call.
- **No answer means no.** Runs with no terminal, `--json` runs, and library calls without an approval
  handler deny by default. An unanswered prompt is denied after a timeout (default 10 minutes).
- Waiting for you does not count against the run's time limit; the approval timeout applies instead.
- Every request and decision is a trace event (`approval.requested`, `approval.granted`,
  `approval.denied`).
- The library gets an approval callback, so other programs can plug in their own approval screen.

### Step 4: resume

> **Done 2026-12-13.** As built: [src/orbis/checkpoint.py](../src/orbis/checkpoint.py), checkpoint storage
> in [src/orbis/store.py](../src/orbis/store.py), `Harness.resume` and `orbis resume`, as planned below,
> plus:
>
> - **When checkpoints are saved:** before every model call, after every reply, and after every tool call
>   except a reply's last one (the next model-call checkpoint follows immediately). Only the latest is kept.
>   It is saved together with its `checkpoint.saved` event in one database transaction, and the event
>   carries the checkpoint's SHA-256. An edited checkpoint no longer matches and is refused.
> - **A model call lost in a crash** counts as a step and is charged: its reported cost if the reply
>   reached the trace, otherwise the worst case its reply limit allowed (`model.request` now records the
>   reply limit and the input estimate). Because each reply limit is sized so the worst case just fits the
>   budget, a lost call in a tight budget uses up the rest of it.
> - **Interrupted tool calls:** each tool declares `after_interruption`: `rerun` (`read_file`),
>   `workspace_write` (`write_file`, judged from the workspace hashes), or `unknown` (the default, and
>   every MCP tool: the model is told the result is unknown and the next call needs a person's yes).
>   A call refused or failed before the crash keeps that result; a pending approval is asked again.
> - **Refusals change nothing:** resume checks status, the trace's hash chain, the checkpoint hash, the
>   policy hash, the stored task and agent, the model, the tools and limits, and the workspace, all before
>   the run is touched. Claiming the run is atomic, so two resumes cannot both continue it.
> - **Elapsed time** continues from the checkpoint, plus the time between the checkpoint and the run's last
>   event before the crash.
> - **Known limits:** resume does not add to a run's recording. A file write cut off halfway leaves a
>   file that matches neither before nor after, so resume refuses (writes are not atomic yet). Resuming a
>   live Claude run is untested: the conversion of Claude's reply blocks is checked offline only.

- After each completed turn, a checkpoint is saved containing the conversation so far, the counters, and a
  list of workspace file hashes.
- `orbis resume <run-id>` continues an `interrupted` run:
  - **Budgets are never reset.** Steps, tokens, cost and elapsed time already used still count.
  - If workspace files changed since the checkpoint, resume refuses and explains which files.
  - **A tool call that was in progress at the crash is not silently re-run.** For file tools the workspace
    hashes show what happened. For MCP tools the model is told "result unknown", and re-running needs
    approval (T30).
  - A pending approval is asked again.
- Trace events `run.resumed` and `checkpoint.saved` are added. The hash chain continues unbroken across the
  resume.

### Step 5: more verifiers

| Verifier | Checks | Notes |
|---|---|---|
| `json_schema` | A JSON file matches a schema written in the task | Adds the `jsonschema` package |
| `file_contains_all` | A file contains every string in a list | For "mentions every commit" |
| `file_matches` | A file matches a regular expression | Pattern length capped to avoid pathological patterns |
| `files_unchanged` | Listed files, or everything outside `write_paths`, are byte-identical to the start | Needs project-folder mode |
| ~~`ai_judge`~~ *(deferred to M3: decision O5; then to M4: D-020)* | Another model grades the result against a rubric | **Weaker evidence:** paid, can be fooled by injected text (T33), and can never be the only verifier |

As in M1, failure feedback to the agent never reveals the expected answer.

> **Done 2026-12-14.** As built:
> - `file_contains_all` (`texts`, up to 1,000): failure says how many texts are missing, never which.
> - `file_matches` (`pattern`, at most 500 characters, must compile when the task is loaded): `re.search`
>   anywhere in the file; inline flags such as `(?m)` work.
> - `json_schema` (`schema`, inline, at most 100 KB, checked when the task is loaded): no new package,
>   because `jsonschema` was already added in step 3b (D-012). Failures list up to three places and the rule
>   each breaks (`at $.items[1]: breaks the 'enum' rule`), never the expected value; a missing key is
>   reported without its name. JSON with `NaN`/`Infinity` is refused.
> - Pattern length alone does not stop a pathological pattern, so `file_matches` and `json_schema` run in a
>   separate Python process (`orbis/verify_worker.py`, isolated mode) that is stopped after 10 seconds (T34).
> - `files_unchanged` (`paths`): each listed file must be byte-identical to the start; a file that did not
>   exist at the start must still not exist. The harness records the hash of every workspace file when the
>   run starts (`start_files` in the `run.started` event), and resume reads it back from there. **Not yet
>   built:** the "everything outside `write_paths`" form, because `write_paths` arrives with step 6.
> - While building this step, the remote `$ref` claim from step 3b turned out to be false (see the
>   correction above) and was fixed first.

### Step 6: project-folder mode

- A task may start from a **real folder** instead of inline input files. The folder must be under a
  `project_roots` entry in the operator policy, so a task can't pick arbitrary folders. Ignored and very
  large files are skipped, and the copy is size-capped.
- The agent works on **a copy**. Writes are limited by `write_paths`.
- `orbis diff <run-id>` shows what changed.
- `orbis apply <run-id>` copies changes back into the real folder, only within `write_paths`, and only if
  the real files haven't changed since the copy was made (hash check). Otherwise it refuses and explains
  why (T31).
- This is the recommended design (decision O3). The alternative, letting agents write directly into your
  folder, is simpler but riskier.

> **Done 2026-12-14.** As built:
> - Policy `project_roots: {name: absolute folder}` and `project_max_files` (default 5,000). Task
>   `project: {root, folder}` names a root, never a path, so task files stay portable. `write_paths`
>   (folders end in `/`) is enforced by the workspace itself; it is required with `project` and optional
>   otherwise. A project task cannot also have inline inputs.
> - The copy: inside a git repository, `git ls-files --cached --others --exclude-standard` (with
>   `core.fsmonitor` off and `GIT_*` variables removed); if git can't list the files the run is refused.
>   Otherwise a folder walk. Always skipped: version-control, tool and build folders, links, files over
>   `max_file_bytes`, secret-looking names, and the ORBIS state folder. Over the quota or the file limit,
>   the run is refused rather than copying part of the folder. `run.started` records what was copied and
>   skipped (counts and examples) and the hash of every starting file.
> - The task message lists up to 300 copied files and the write paths. There is still no "list folder"
>   tool.
> - `run.finished` records the hash of every changed file. `orbis diff` compares with a copy of each
>   writable file kept at the start (`runs/<id>/original/`) and strips terminal control characters.
> - `orbis apply` works for succeeded project runs only. It checks the trace's hash chain and that the
>   policy still allows the folder. It refuses if the workspace differs from what `run.finished` recorded,
>   if any change is outside `write_paths`, if a real file to change or delete differs from the copy
>   (T31), or if a file to create already exists (for example one that was skipped). It asks first unless
>   given `--yes`, replaces each file with a temporary file plus rename, and appends `run.applied` (or
>   `run.apply_failed` with what was done) to the trace. A run can be applied once.
> - `files_unchanged` without `paths` now means "every file outside `write_paths`".
> - New task and policy fields are left out of stored documents while unset, so every existing task and
>   policy keeps its hash (checked against the step 5 code).
> - **Known limits:** apply is not atomic across files; a file changed in your folder between the check
>   and the copy (a race of milliseconds) is not detected.

### Step 7: evidence bundle

`orbis export <run-id> [--out folder] [--zip] [--include-files]` writes:

| File | Contents |
|---|---|
| `README.txt` | Plain-language explanation of the bundle and how to check it |
| `manifest.json` | Bundle format version, ORBIS version, run ID, the SHA-256 of every file in the bundle, and the run's final chain hash |
| `task.yaml`, `agent.yaml`, `policy.yaml` | The exact documents the run used (step 0), whose hashes match the trace |
| `plan.json` | Effective tools, effective limits, and the prices used |
| `trace.jsonl` | Every event, already redacted, with its chain hashes |
| `verification.json` | Each verifier's result and evidence |
| `workspace-manifest.json` | Hash of every final workspace file; with `--include-files`, the files themselves; in project-folder mode, the diff |
| `recording.jsonl` | Included if the run was recorded, so it can be replayed |
| `environment.json` | Operating system, Python version, adapter, and the models that actually answered |

`orbis verify-bundle <path>` re-checks the file hashes and the trace's hash chain, and that the document
hashes match the trace. It works offline and doesn't need the original database.

**Honest limits:**

- A bundle shows a run is **internally consistent**. On its own, it cannot prove nobody regenerated the
  whole bundle. That needs the final hash recorded somewhere else, for example in a commit message or
  ticket. Signed bundles are a later milestone.
- A bundle can contain private prompts and file contents. `orbis export` says so before writing, and it
  never uploads anything.

> **Done 2026-12-14.** As built: [src/orbis/bundle.py](../src/orbis/bundle.py).
> - `orbis export RUN [--out PATH] [--zip] [--include-files]`. It refuses a run that hasn't finished, a
>   run whose trace chain is broken, and an `--out` that already exists. It builds the bundle in a
>   temporary folder first, so a failed export leaves nothing half-written. The privacy note (T29) is
>   printed every time.
> - The summary files are worked out from the trace alone, so `verify-bundle` can recompute them and
>   compare: `plan.json` (tools, limits, autonomy, prices), `verification.json` (every verification
>   attempt and the final status), `environment.json` (ORBIS version, provider, model, the models that
>   answered, and the Python version, operating system and machine type, now recorded in `run.created`),
>   `workspace-manifest.json` (the hash of every starting file, the changes, and the final files).
>   Runs made before this step have no environment or final-file record; the files say so.
> - `--include-files` copies only files whose hashes match the run's final hashes; an edited workspace is
>   refused.
> - `orbis verify-bundle PATH [--json]` reads a folder or a zip (safely: no paths outside the bundle, a
>   size cap) and runs six checks: manifest, files (hashes, nothing extra), trace chain (plus run ID,
>   event count and final hash), documents (each file's hash equals the one in the trace), summaries,
>   and workspace files. Exit code 0 if all pass, 1 if any fails, 2 if the bundle can't be read.
> - The diff and the recording are checked only against the manifest's hashes; the recording is not
>   replayed.
> - Fixed along the way: `orbis diff` split lines at a lone carriage return and printed it raw, which can
>   overwrite text on a terminal. Lines now split only at `\n`, and a lone `\r` shows as `?`; Windows
>   line endings show normally.

### Step 8: the useful job

- Ships as `examples/changelog/`: agent, task with a fixed commit range, policy snippet, and a recording.
- CI replays the recording on every change.
- The live Claude run and the live Ollama run happen only with the owner's approval. Their bundles are
  kept as M2's evidence.

> **Done 2026-12-14** (the live Claude run is deferred, D-013). As built:
> [examples/changelog/](../examples/changelog/).
> - The fixed range is `611170d..ccccd2b`: 17 commits, including GitHub's starter commit, which joined the
>   history through the merge. A test checks the task's list against `git log`, so a history rewrite
>   cannot silently break it.
> - The job uses the existing read-only `git_log` example server (no third-party server was installed).
>   It reads the real repository's history; the copy has no `.git` folder.
> - Verifiers: the file starts with `# Changelog`, has the `## Milestone 2 (in progress)` section,
>   mentions all 17 short hashes, and nothing outside `docs/` changed.
> - New `--project-root NAME=FOLDER` on `run`, `resume`, `diff` and `apply`, so the example works on any
>   machine without editing the policy (a policy needs a full path, and no single path is valid on both
>   Windows and Linux).
> - CI runs the job with a scripted model on every change: the `git_log` call is real, the model is not.
>   CI now checks out the full history (`fetch-depth: 0`); the test fails rather than skips in CI if the
>   commits are missing. CI also no longer keeps its token in the checkout (`persist-credentials: false`).
> - The live local-model run (`qwen3.5:2b`) was done once and **failed**; see
>   [the useful job on a local model](#the-useful-job-on-a-local-model-step-8-acceptance-criterion-15).
>   Its recording and the task as recorded are in `examples/changelog/recordings/`, and CI replays it for
>   free with the same result. The scripted run is the one that passes in CI.
> - The live Claude run (criterion 14) is **deferred** (D-013): there is no API key yet.
> - Fixed along the way: the trace showed the length of a long argument's stored preview (about 320
>   characters) instead of its real length.

## Live runs

Every live run is recorded here, pass or fail. Cost is ORBIS's estimate; local models are priced at $0 in
[examples/local/policy.yaml](../examples/local/policy.yaml).

Both runs below used `examples/hello-file/task.yaml` with
[examples/local/agent.yaml](../examples/local/agent.yaml). They ran on 2026-12-13 through Ollama 0.40.21,
on a laptop with an Intel i5-12500H, 16 GB of memory and an NVIDIA RTX 3050 with 4 GB of its own memory.

| Model | Run ID | Result | Time | Tokens | Cost | What happened |
|---|---|---|---|---|---|---|
| `llama3.2:3b` (2.0 GB) | `20261212-195901-ef7741` | **failed** (verification, 2 of 2 attempts) | 44 s (46 s wall clock) | 2,435 | $0.00 | Called `write_file` correctly through the new adapter, but the FizzBuzz was wrong: line 10 was missing "Buzz" and 12 became "FizzBuzz". It claimed success twice, and both times the verifier said no |
| `qwen3.5:2b` (2.7 GB) | `20261212-201401-0489e3` | **budget_exceeded** (tool-call limit of 4) | 127 s (2 min 8 s wall clock) | 7,625 | $0.00 | The first write was wrong at line 12 and it claimed done; the verifier refused. Three more writes followed. The last had all 15 entries right but no final newline, and the verifier compares exact bytes. A fifth write hit the tool-call limit before it claimed done again. **Recorded:** this run is the first replay example |

What these show:

- **The new adapter works end to end:** real tool calls, governance, the workspace and the verifier, on
  a real model.
- **Small local models are not reliable at exact tasks.** Their claims of success were wrong every time.
  ORBIS caught all of them.
- **A gap in the task, now fixed (D-011):** the `hello-file` requirements didn't say the file must end
  with a newline, but the verifier required one. The requirements now say so, and the verifier stays
  strict. The task as recorded is kept, unedited, at
  [hello-file-qwen3.5-2b.task.yaml](../examples/local/recordings/hello-file-qwen3.5-2b.task.yaml), so
  the recording still replays; replayed against the updated task it diverges at turn 1, as it should.
- **M1 criterion 17** is closed on these runs by owner decision (D-011). The live Claude run is deferred.

Both models were then deleted (`ollama rm`), freeing 4.38 GB of disk space. No model is downloaded again
without the owner's approval. The run databases stay in the local `.orbis/` folder, which git ignores; the
qwen recording is committed.

### The useful job on a local model (step 8, acceptance criterion 15)

One run, on 2026-12-14, with the owner's approval to download `qwen3.5:2b` once and delete it afterwards.
Ollama 0.40.21, same laptop. Task [examples/changelog/task.yaml](../examples/changelog/task.yaml), agent
[agent-local.yaml](../examples/changelog/agent-local.yaml), policy
[policy-local.yaml](../examples/changelog/policy-local.yaml).

| Model | Run ID | Result | Time | Tokens | Cost | What happened |
|---|---|---|---|---|---|---|
| `qwen3.5:2b` (2.7 GB) | `20261214-191456-c3697b` | **failed** (verification: 1 of 4 checks passed) | 158 s | 22,629 | $0.00 | Its first move was right: one `git_log` call with the task's range. The next three replies were cut off with no text and no tool call. Then it read three unrelated files and replied about "verification code" instead of writing the changelog. It never wrote `docs/CHANGELOG.md`. Nothing outside `docs/` changed. **Recorded** |

**Why it failed:** Ollama's default context window is 4,096 tokens. ORBIS asked for up to 4,000 tokens per
reply, but each cut-off reply stopped exactly where prompt plus reply reached 4,096 (3,606 + 490,
3,626 + 470, 3,650 + 446). Later, after the model read about 63 KB of files, Ollama cut the prompt itself
without saying so: it counted only 2,910 tokens, so the model saw just the end of the last file. A 2B model
in a 4K window could not do this job, and ORBIS reported that rather than a false success. Raising Ollama's
context length (its settings, or `OLLAMA_CONTEXT_LENGTH`) might change the result; that was not tried,
because the approval was for one run.

**What ORBIS could do better (not built):** warn when a server stops a reply before the requested limit
(its context is probably full), and when a prompt's token count is far below its size (it was probably cut).

The model was deleted afterwards (`ollama rm`); the recording replays for free in CI with the same result.

## Explicitly out of scope for M2

- "ORBIS as an MCP server" (one `run_task_contract` tool) stays in **M6** until the owner decides otherwise
  (decision O1).
- Remote MCP servers over HTTP, and MCP sign-in (OAuth). When they come, they will use the official MCP
  Python SDK (D-012), added with the owner's approval.
- Running agent-written code (T25), multi-agent work (M4), memory (M3), A2A (M6), a web UI.
- Bundle signing.

## Acceptance criteria

Milestone 2 is done when **all** of these are true. Each is shown by an automated test unless marked
*(manual)*.

1. **Two provider families:** both example tasks pass through the Anthropic and the OpenAI-compatible
   adapters (stub servers in tests). No provider-specific import exists outside `src/orbis/models/`.
2. **Endpoint and price safety:** a task or agent file cannot set a model endpoint. A local model without
   an operator-declared price is rejected when a cost budget is set.
3. **Cost cap holds:** with stub responses at the maximum reply size, no run's recorded cost exceeds
   `max_cost_usd`.
4. **Record and replay:** a recorded run replays to the same events (as defined in step 2) and the same
   verifier results. A changed request is reported as a divergence at the right turn.
5. **MCP tools governed:** an MCP tool not granted by name is never called. Granted calls are traced.
   Output is wrapped as untrusted. A changed tool definition is refused until re-approved.
6. **MCP risk not self-declared:** a server marking its own tool "read-only" does not lower its risk level.
7. **Approvals:** in `supervised` mode a sensitive call waits for a decision. Deny, timeout, and
   non-interactive runs all result in no call. Every decision is traced.
8. **Resume:** a run killed mid-task resumes and succeeds. Budgets carry over. A changed workspace blocks
   resume. A tool call that was in flight is not re-run without approval. `trace --verify` passes across the
   resume.
9. **New verifiers:** each passes and fails correctly. Failure feedback reveals no expected values.
10. **Project-folder mode:** writes outside `write_paths` are refused. `apply` touches only `write_paths`
    and refuses if the real folder changed meanwhile.
11. **Evidence bundle:** `verify-bundle` passes on a fresh export. It fails if any file, event, or document
    in the bundle is altered.
12. **Useful job, replayed:** the changelog example passes from its recording in CI. *(Closed on the
    scripted run, D-014: the job passes end to end with a scripted model in CI; no real model has passed it yet. The two local models tried failed honestly (`llama3.2:3b` and `qwen3.5:2b` on the small `hello-file` task, and `qwen3.5:2b` on this job), and the Claude live run is deferred until an API key exists.)*
13. **Quality gates and docs:** pytest, ruff and mypy pass. The README, threat model and as-built docs
    describe M2 accurately.
14. *(manual, paid, needs approval; **deferred**, D-013)* The useful job passes live on Claude, within $0.50, and its bundle is
    reviewed.
15. *(manual, needs approval to install Ollama)* The useful job is attempted live on a local model, and the
    result is reported honestly whether it passes or not.

## Threat model additions

All of these except T33 are built and are in [threat-model.md](threat-model.md), which has the full
mitigations. T17 and T18 already existed and got the mitigations above. T33 comes with the AI judge (M4, D-020).

| ID | Threat | Mitigation |
|---|---|---|
| T27 *(step 3a, built)* | An MCP server program misbehaves internally (it runs with your permissions) | Operator-declared servers only, minimal environment, documented as a residual risk |
| T28 *(step 3a, built)* | An MCP server changes a tool's description or schema after approval ("rug pull") | Tool definitions are pinned by hash; any change is refused until re-approved |
| T29 *(steps 2 and 7, built)* | Recordings or bundles leak private content | Redaction, local storage only, a warning on export, never uploaded |
| T30 *(step 4, built)* | Resume repeats a tool call that has side effects | An in-flight call is never automatically re-run; MCP repeats need approval |
| T31 *(step 6, built)* | `apply` overwrites your own edits made during the run | Hash check of the real files before applying; refuse on mismatch |
| T32 *(step 1, built)* | A task redirects model traffic to an attacker's endpoint | Endpoints come from operator policy only |
| T33 *(M4, with the AI judge)* | Injected text manipulates an AI judge | The judge is labelled weaker evidence and is never the only verifier |
| T34 *(step 5, built)* | A verifier's pattern hangs the harness, or a schema `$ref` reaches the network | Pattern and schema checks run in a separate process stopped after 10 seconds; remote references are never downloaded |

## Owner decisions (answered 2026-12-12, D-010)

O1: stays in M6, revisit after M2. O2: yes. O3: copy-and-apply. O4: live Claude run approved; ask before
downloading Ollama. O5: deferred to M3. The original questions and recommendations:

| ID | Question | Recommendation |
|---|---|---|
| O1 | Move "ORBIS as an MCP server" earlier than M6? | **Your call; it stays in M6 until you decide.** Doing it late in M2 or in M3 would let other tools use ORBIS without switching, but it makes M2 bigger |
| O2 | Which useful job is the exit test? | The changelog job on ORBIS's own repository: low risk, easy to check, and useful |
| O3 | Copy-and-apply, or direct writes, for real folders? | Copy-and-apply: safer, and gives a reviewable diff |
| O4 | The live runs (Claude, paid; Ollama, free but a multi-gigabyte install) | Ask at the time of each run, with a cost cap stated up front |
| O5 | Include the AI judge verifier in M2? | Defer to M3 unless M2 finishes early: it costs money and is the weakest evidence |

## Engineering decisions (made in planning, recorded here)

- The OpenAI-compatible adapter targets the chat completions format, preferably with no vendor SDK.
- Model endpoints and MCP servers are set only in the operator policy; project roots in the policy or on
  the operator's command line (`--project-root`, step 8). Never in a task or agent file.
- MCP: stdio only, risk defaults to `sensitive`, and tool definitions are pinned.
- MCP client built on the standard library (no SDK dependency); tool names use `mcp__` and `__`, since
  model APIs reject dots.
- Replay matches requests by hash and fails loudly on divergence.
- Resume never resets budgets and never silently repeats a tool call.
