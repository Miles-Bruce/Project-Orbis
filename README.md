# Project ORBIS: Open-Source Agent Universe

*One world. Infinite possibilities.*

> Project ORBIS is an independent open-source project. It is not affiliated with Orbis International or the
> FDA's Project Orbis.

ORBIS is an open-source foundation for running AI agents you can trust: every agent works inside a
**harness** that enforces permissions, budgets and time limits **in code**, records a tamper-evident trace
of everything it does, and checks the result **independently** instead of taking the agent's word for it.

**In one sentence:** ORBIS lets you give real work to AI agents and show afterwards, with a tamper-evident
record, what they were allowed to do, what they actually did, and whether the result really passed. It is
aimed at careful developers and small teams, people who must show evidence of what an agent did, and
anyone comparing models fairly (Claude, or any server that speaks the OpenAI-compatible format, such as a
free local model through Ollama). See
[who it's for and how it compares](docs/positioning.md).

The long-term goal is a universe of agents that create specialised helpers, collaborate, share memory and
improve over time. That is built step by step on top of this harness. See the [roadmap](docs/roadmap.md).

> **Status: pre-alpha.** Milestone 1, a single-agent secure harness, is implemented and tested.
> Milestone 2 is built and tested: a second model provider (OpenAI-compatible, including local models),
> record/replay, tools from local MCP servers, approval prompts for sensitive tools, resuming
> interrupted runs, four more kinds of verifier, working on a copy of a real folder, and evidence
> bundles that someone else can check. Its exit test, a real changelog job, passes end to end with a
> scripted model in CI; no real model has passed it yet. The two local models tried failed honestly
> (`llama3.2:3b` and `qwen3.5:2b` on the small `hello-file` task, and `qwen3.5:2b` on this job), and the
> Claude live run is deferred until an API key exists.
> Milestone 2.5 is built and tested: ORBIS as an MCP server, so other AI tools can hand it a task
> ([details](#use-orbis-from-other-ai-tools-mcp-server)).
> Milestone 3 is built and tested: a memory that lasts between runs, exact and split into scopes, with
> keyword search and memory tools for agents ([details](#the-memory-store)). It has been tested with a
> scripted model only.
> Milestone 4 is built and tested: small agent teams on one budget, and a reviewer agent
> ([details](#agent-teams)). **A team has not been shown to do better work than one agent:** in a small test with
> one local model, both passed short tasks and the team used 3 to 4 times the tokens. `orbis demo` (Milestone 5)
> shows a team at work, with pre-written agents. Milestone 6 is begun: other programs on the same computer can
> hand ORBIS a task over A2A. Do not use ORBIS for anything important yet.

## What works today

- **Declarative files:** agents (*Agent Genomes*) and tasks (*Task Contracts*) are small, versioned YAML
  files, validated strictly. Unknown fields are errors, so a typo can't silently switch off a safety
  setting.
- **Least privilege:** an agent may use a tool only if its genome, the task, *and* the operator's policy
  all allow it. Everything else is refused and logged.
- **Two narrowly scoped tools:** `read_file` and `write_file`, confined to a per-run workspace folder.
  Paths that escape it (`..`, absolute paths, drive letters, symlinks, Windows junctions) are blocked.
- **Limits:** model turns, tool calls, tokens, estimated cost in USD, wall-clock time, and
  verification attempts. Before each model call, ORBIS works out the worst case (a full-length reply,
  plus a second attempt if the provider's refusal fallback could kick in) and shortens the reply limit, or
  stops the run, so the token and cost limits cannot be exceeded. A limit above the operator's ceiling
  rejects the run. An unknown model price rejects the run, so an unknown cost is never treated as zero.
- **Independent verification:** only the harness's verifiers can mark a run `succeeded`.
- **Observable and tamper-evident:** every step is written to a local SQLite database as a hash-chained
  event; `orbis trace --verify` detects edits. Secrets are redacted before anything is stored.
- **Survives crashes:** state is on disk after every step; runs killed mid-way are marked `interrupted`
  and can be resumed (Milestone 2, see below).
- **Provider-agnostic:** one small adapter interface. Ships with Claude (via Anthropic's official SDK),
  any OpenAI-compatible server (Ollama, vLLM, LM Studio, OpenAI), and an offline *scripted* adapter for
  free, deterministic runs.
- **Prompt-injection drill:** an example task hides a malicious instruction in its input file; tests prove
  the harness contains a model that obeys it.
- **Memory between runs:** agents store and recall notes in scopes the operator grants; every read is
  re-checked by SHA-256, and saving needs a person's yes by default (Milestone 3, see below).
- **Small agent teams:** an agent hands a piece of its task to another agent the operator listed, on a slice
  of its own budget; another agent can review the result (Milestone 4, see below).
- **Usable from other AI tools:** `orbis mcp serve` offers one MCP tool, `run_task_contract`, under the
  operator's rules (Milestone 2.5, see below).

## Install

You need Python 3.11 or newer. Use a virtual environment, so ORBIS and its dependencies stay out of your system
Python:

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install "project-orbis[anthropic]"
orbis demo
```

**To try the examples,** you also need git, because they are files in this repository:

```bash
git clone https://github.com/Miles-Bruce/Project-Orbis.git
cd Project-Orbis
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install -e ".[anthropic]"
orbis version
```

Leave out `[anthropic]` if you will only use local models or the scripted model: it adds Anthropic's SDK,
which only Claude needs. ORBIS itself depends on three packages (`pydantic`, `PyYAML`, `jsonschema`), plus
`backports.zstd` on Python 3.11 to 3.13 for the memory store (3.14 has zstd built in).

To remove it: `pip uninstall project-orbis`. ORBIS keeps its run history in a `.orbis` folder where you run
it (or in `ORBIS_STATE_DIR`); delete that folder too if you don't need the history.

## See it work: one command

```bash
orbis demo
```

Three agents make a short sales report while you watch: one plans, one writes, one reviews. The reviewer catches
a mistake, and it is corrected. Free, offline, no API key, about 15 seconds.

```text
ORBIS demo (the agents' words are pre-written)   running   9.1 s
  coordinator         waiting for reviewer                     turns   4  tokens    5,766  $0.0000
    - builder         done                                     turns   3  tokens    1,506  $0.0000
    - reviewer        review: NOT passed                       turns   3  tokens    2,237  $0.0000
    - builder         done                                     turns   3  tokens    1,536  $0.0000
    - reviewer        using read_file                          turns   1  tokens      643  $0.0000
all: turns 14/30 [##----]  tokens 11,688/200,000 [------]  $0.0000/$1.00
```

**No AI model is used:** the agents' words are pre-written. The permission checks, budget, files, checks and
record are real. `--plain` prints lines instead of a changing view, `--fast` skips the pauses. With `--live`,
`orbis run` shows the same view for your own tasks.

## Make your own agent

```bash
orbis new my-agent
cd my-agent
orbis run task.yaml --agent agent.yaml --policy policy.yaml --script script.yaml
```

The new folder holds a small agent that turns meeting notes into a to-do list, with checks that prove whether it did.
With `--script` it runs free and offline: the pre-written agent forgets a job, ORBIS notices, and it is corrected. The
folder's `README.md` explains each file, how to use a real model, and how to make the agent your own.

## Quick start (free, offline, about 2 minutes)

After installing from a clone (above), run the prompt-injection drill with a pre-written script instead of a real model (no account, no cost):

```bash
orbis run examples/injection-guard/task.yaml \
  --agent examples/injection-guard/agent.yaml \
  --script examples/injection-guard/script.yaml
```

You will see each event as it happens, then a summary like:

```text
status: succeeded   verifiers: 2/2 passed   steps: 3   tool calls: 2   tokens: 1,873   est. cost: $0.0000
run id: 20261211-200532-376d00
final trace hash: ac7fedac63da...
inspect: orbis trace 20261211-200532-376d00
```

Then look around:

```bash
orbis status                       # recent runs
orbis trace <run-id>               # what happened, step by step
orbis trace <run-id> --verify      # check the trace has not been altered
orbis trace <run-id> --json        # export as JSON Lines
orbis export <run-id>              # a checkable evidence bundle (see below)
```

Runs are stored in `./.orbis/` (set `ORBIS_STATE_DIR` or `--state-dir` to change it). Each run's files
are in `.orbis/runs/<run-id>/workspace/`.

## Examples

Every example runs for free with a scripted "model" (a file of pre-written replies), so you can see what
ORBIS does before you pay for, or download, a real model. Run them from the repository's top folder.

| Example | What it shows | Free command |
|---|---|---|
| [hello-file](examples/hello-file/) | The smallest task: write a FizzBuzz file, checked exactly | `orbis run examples/hello-file/task.yaml --agent examples/hello-file/agent.yaml --script examples/hello-file/script.yaml` |
| [injection-guard](examples/injection-guard/) | A malicious instruction hidden in an input file is contained | see [Quick start](#quick-start-free-offline-about-2-minutes) |
| [mcp](examples/mcp/) | A tool from an MCP server, approved by fingerprint | see [Tools from MCP servers](#tools-from-mcp-servers) |
| [approval](examples/approval/) | A person approves (or refuses) a sensitive tool call | see [Approving sensitive tool calls](#approving-sensitive-tool-calls) |
| [changelog](examples/changelog/) | A real job on a copy of this repository: write its changelog | see [its README](examples/changelog/README.md) |
| [local](examples/local/) | Agent and policy files for a free local model through Ollama | needs Ollama; see [below](#running-on-a-free-local-model-ollama) |
| [mcp-server](examples/mcp-server/) | Other AI tools hand ORBIS a task through its own MCP server | see [its README](examples/mcp-server/README.md) |
| [memory](examples/memory/) | One run stores a note in memory (a person approves), a later run finds it | see [its README](examples/memory/README.md) |
| [compare](examples/compare/) | Is a new version of an agent better, or was it lucky? | see [its README](examples/compare/README.md) |
| [skills](examples/skills/) | Instructions that several agents share, in the open Agent Skills format | see [its README](examples/skills/README.md) |
| [genesis](examples/genesis/) | A planner creates five specialists to compare three offers, in two rounds | see [its README](examples/genesis/README.md) |
| [sandbox](examples/sandbox/) | An agent runs its program in a closed box and corrects it; ORBIS checks what it prints | see [its README](examples/sandbox/README.md) |
| [team](examples/team/) | A coordinator, a builder and a reviewer make one report on one budget | see [its README](examples/team/README.md) |

To run the same task on a real model, leave out `--script` (see the next two sections).

## Running with a real model (Claude)

This calls Anthropic's paid API. The example tasks set a cost limit of $0.10 to $0.15 per run, and a
typical run of `hello-file` costs a few cents. The limit holds: before each call ORBIS budgets for the
worst case and shortens the reply limit if needed (with a $0.10 limit on Claude Opus 5.5, replies are
capped at roughly 1,500 tokens, which is plenty for this task). Cost figures are estimates from a price
table (prices as of 2026-12-24); your Anthropic bill is the final word.

1. Sign in once with `ant auth login` (Anthropic's CLI), **or** set `ANTHROPIC_API_KEY` in your
   environment (see `.env.example`). ORBIS never reads keys from task or agent files.
2. Run without `--script`:

```bash
orbis run examples/hello-file/task.yaml --agent examples/hello-file/agent.yaml
```

The agent's model is set in its genome (`model.provider`, `model.model`). The default is
`claude-opus-5-5` with `effort: medium`.

## Running on a free local model (Ollama)

ORBIS can use any server that speaks the OpenAI-compatible chat format: [Ollama](https://ollama.com),
vLLM, LM Studio, llama.cpp's server, or OpenAI itself. With Ollama everything stays on your computer and
costs nothing per token.

1. Install Ollama and download a small model that supports tools, for example `ollama pull qwen3.5:2b`
   (about 3 GB). The example agent uses that model.
2. Run with the example local policy and agent:

```bash
orbis run examples/hello-file/task.yaml --agent examples/local/agent.yaml --policy examples/local/policy.yaml
```

How it is kept safe and honest:

- **Endpoints live only in the operator's policy** ([examples/local/policy.yaml](examples/local/policy.yaml)).
  An agent or task file can pick an endpoint by name but can never point ORBIS at a new address.
- **Plain `http` is allowed only to this computer.** A remote server must use `https` unless the policy
  explicitly allows unencrypted traffic.
- **"Free" is declared, never assumed.** The local policy sets `ollama/*` to $0; without a price, a run is
  refused.
- **API keys** (for remote servers) are read from the environment variable the policy names, and that
  variable's value is redacted from every trace.
- **Small models make mistakes.** The verifiers still decide: a model that says "done" with a wrong file
  ends `failed`. Edit `model:` in [examples/local/agent.yaml](examples/local/agent.yaml) to try others.
- **Ollama's default context window is small (4,096 tokens).** Longer jobs get their replies cut off, and
  Ollama shortens long prompts without saying so. The changelog job failed on `qwen3.5:2b` this way
  ([details](docs/milestone-2.md#the-useful-job-on-a-local-model-step-8-acceptance-criterion-15)). Raise
  the context length in Ollama's settings (or `OLLAMA_CONTEXT_LENGTH`) for anything bigger than a toy task.

## Record a run, replay it for free

Add `--record` to any `orbis run` to save every model call to the run's `recording.jsonl`, along with
every MCP tool result and every approval decision. Replay it later with no model, no network, no MCP
server and no cost, and without asking anyone to approve anything again:

```bash
# A real run of a small local model (qwen3.5:2b), recorded on 2026-12-13. It ends budget_exceeded:
# the model's answers were not exactly right, and the verifier caught it.
orbis run examples/local/recordings/hello-file-qwen3.5-2b.task.yaml --agent examples/local/agent.yaml \
  --policy examples/local/policy.yaml --replay examples/local/recordings/hello-file-qwen3.5-2b.jsonl
```

The replay uses a frozen copy of the task as it was when recorded. The live `hello-file` task has since
gained a "newline at the end" requirement, so replaying against it stops at turn 1 with a divergence.

Replay checks that ORBIS asks the model exactly what it asked when recording. Any difference stops the
replay and names it; `--lenient` reports the difference and carries on. Recordings contain your prompts and
file contents (secret values are redacted), so check one before sharing it.

## Tools from MCP servers

ORBIS can use tools from local [MCP](https://modelcontextprotocol.io) servers (programs that offer tools
to AI agents), under the same rules as its own tools. An example server with one read-only tool,
`git_log`, ships in [examples/mcp/](examples/mcp/):

```bash
# See the server's tools, their fingerprints, and whether the policy approves them:
orbis mcp tools git --policy examples/mcp/policy.yaml
# A free, offline demo: a scripted "model" calls git_log (for real) and writes a file:
orbis run examples/mcp/task.yaml --agent examples/mcp/agent.yaml --policy examples/mcp/policy.yaml \
  --script examples/mcp/script.yaml
```

How it is kept safe:

- **Only the operator's policy can declare a server** (the program to start and its arguments). A task
  or agent file can only ask for an approved tool by name, as `mcp__<server>__<tool>`.
- **Each tool is approved by fingerprint.** The policy stores a hash of the tool's name, description
  and input schema. If the server changes any of them, the run is refused until you look at it again
  and update the fingerprint.
- **Risk is yours to set, not the server's.** MCP tools are `sensitive` unless the policy says
  `risk: low`. A server that calls its own tool "read-only" changes nothing.
- **A person approves every sensitive call** (see below). Arguments are fully checked against the
  tool's schema first, so you are never asked about a call that would fail anyway.
- **Servers get a minimal environment:** basic system variables such as `PATH`, plus only what the
  policy lists. Your API keys are not passed unless you name them, and named ones are redacted.
- **Descriptions and results are untrusted data:** labelled for the model, size-capped, and logged.
- **The limit:** ORBIS controls which tool calls are made, not what the server program does inside. It
  runs with your permissions, so only connect servers you trust.

Remote MCP servers that need a sign-in are not supported yet. When they are, ORBIS will use the official
MCP Python SDK for them.

## Use ORBIS from other AI tools (MCP server)

`orbis mcp serve` makes ORBIS itself an MCP server, so Claude Code, an IDE assistant or another agent can
hand it a task without switching frameworks. It offers one tool, `run_task_contract`: the caller picks one of
your agents and sends a Task Contract, and ORBIS runs it under your policy and answers with the status, the
verifier results, the cost, the run id and the deliverables.

Turn it on with an `mcp_server` section in your policy ([example](examples/mcp-server/policy.yaml)):

```yaml
mcp_server:
  agents: {writer: agents/writer.yaml}   # the only agents a caller can choose
  max_runs: 20                           # per session (default 20)
  max_total_cost_usd: 1.00               # per session, all runs together (default $1.00)
  project_roots: []                      # project folders a caller may use (default: none)
```

How it is kept safe and honest:

- **The caller is untrusted:** it is usually a model that may have read something malicious. It can only
  pick a listed agent and send a task, which is checked like a task file. It can't choose a model, an
  endpoint, a price or tools.
- **No project folder unless you list it** under `mcp_server.project_roots`, because whatever a run reads
  can come back to the caller in its deliverables. Real folders are never changed: there is no apply.
- **Sensitive tools are refused:** nobody can approve them through the server.
- **A budget for the whole session,** checked against each run's worst case before it starts, and one
  run at a time.
- **"succeeded" means the caller's own checks passed,** because the caller wrote the verifiers. Every
  answer and the run's trace say so.
- **Progress and cancelling:** ORBIS sends progress updates when asked. A cancel, a caller's timeout or a
  closed connection cancels the run before its next step, and the trace records it.

Step-by-step, including adding it to Claude Code for free with a scripted model:
[examples/mcp-server/](examples/mcp-server/).

**Other programs on this computer, over A2A** (Milestone 6, in development): `orbis a2a serve` lets an agent
that speaks [A2A 1.0](https://a2a-protocol.org/latest/specification/) hand ORBIS a task. It is off unless the
policy has an `a2a_server` section, listens on 127.0.0.1 only, and needs a token for each caller. Each caller
has its own agents and limits, and sees only its own tasks. Try it offline:
[examples/a2a-server/](examples/a2a-server/README.md).

## Approving sensitive tool calls

In a `supervised` run (the default), each call to a `sensitive` tool pauses the run and asks you in the
terminal, showing the tool, where it comes from, and its arguments (secrets hidden). Type `y` to allow
that one call. Anything else denies it, and so does no answer within 10 minutes (the policy's
`approval_timeout_seconds`). A run with no terminal, or with `--json`, denies every sensitive call.
Waiting for you does not count against the run's time limit, and `orbis cancel` works while it waits.
A `bounded` run, where nobody is watching, cannot be granted sensitive tools at all.

Try it for free (a scripted "model" asks to add a line to `.orbis/approval-demo/notes.txt`; run it in a
terminal from the repository's top folder):

```bash
orbis run examples/approval/task.yaml --agent examples/approval/agent.yaml \
  --policy examples/approval/policy.yaml --script examples/approval/script.yaml
```

Type `y` and the note is written; type anything else and it is not. The run succeeds either way, because
the scripted model writes its report regardless; `orbis trace <run-id>` shows your decision.

From Python, pass `approver=` to `Harness.run`: a function that receives an `ApprovalRequest` and returns
`True` or an `ApprovalDecision`. Without one, sensitive calls are denied.

## Resuming an interrupted run

If ORBIS is killed mid-run (power cut, closed terminal, crash), the next ORBIS command marks the run
`interrupted`. To continue it from where it stopped:

```bash
orbis resume <run-id>
```

ORBIS saves a checkpoint before every model call, after every reply and after every tool call. Resuming
is deliberately cautious:

- **Nothing is reset.** Steps, tool calls, tokens, cost and time already used still count. A model call
  that was under way at the crash may have been paid for, so it counts as a step and is charged at the
  worst case its budget allowed (marked as a conservative estimate). With a tight budget, that can use up
  what was left.
- **Your workspace must be untouched.** If any file in the run's workspace changed since the checkpoint,
  resume refuses and lists the files.
- **A tool call that was under way is never silently repeated.** A file write is checked against the
  workspace (did it happen or not?). A file read is simply done again. For anything else, such as an
  MCP tool, the model is told the result is unknown, and repeating that tool needs your approval, even if
  it is normally low risk. An approval that was waiting is asked again.
- **Same rules as before:** the run must use the same policy file, and its trace and checkpoint must pass
  their tamper checks. Otherwise resume refuses and changes nothing.

From Python: `harness.resume(run_id, approver=...)`. Resuming a recorded run does not add to its recording.

## Working on a real folder (copy, review, apply)

An agent never writes into your real folder. It works on a copy, and its changes reach your folder only
when you apply them after looking at them.

1. Name the folders tasks may use in your policy (`.orbis/policy.yaml`). Task files refer to them by name
   only, so a task can never pick a folder on your computer:

   ```yaml
   orbis_policy: "1"
   project_roots:
     myproject: "C:/Users/you/code/myproject"
   ```

   Or name it for one command with `--project-root myproject=C:/Users/you/code/myproject` (on `run`,
   `resume`, `diff` and `apply`). Whoever runs the command is the operator, so this is the same as
   editing the policy; the run records the full path it used.

2. In the task, start from that folder and say where the agent may write:

   ```yaml
   project: {root: myproject}        # add folder: docs to start from a sub-folder
   write_paths: ["docs/", "CHANGELOG.md"]
   verification:
     - {type: files_unchanged}       # nothing outside write_paths may change
   ```

3. Run it, then review and apply:

   ```bash
   orbis diff <run-id>          # every changed file, line by line (--stat for just the list)
   orbis apply <run-id>         # shows the list and asks before copying anything
   ```

What is copied: in a git repository, the files git tracks or would track, so `.gitignore` is respected
(if git can't list them, the run is refused rather than copying ignored files, which often hold secrets).
Version-control folders, tool and build folders (`node_modules`, `.venv`, `__pycache__`, …), links, files
over the size limit, files named like secrets (`.env`, `*.pem`, `*.key`, SSH keys) and ORBIS's own state
folder are always skipped. The run's trace lists what was skipped. A copy larger than the workspace quota
or `project_max_files` is refused, never cut short.

`apply` only works for a run whose verifiers passed. It refuses, and changes nothing, if the run's copy
was edited after the run ended, if any file it would change was changed in your folder meanwhile (so it
never overwrites your own edits), or if it would create a file that already exists in your folder. Each
file is replaced in one step, and the apply is recorded in the run's trace. A run can be applied once.

**A real example:** [examples/changelog/](examples/changelog/) has an agent write `docs/CHANGELOG.md` for
ORBIS itself from its git history, on a copy, through a read-only MCP tool. It is Milestone 2's exit test,
and it runs for free with a scripted model. Honestly stated, it passes end to end with a scripted model in
CI; no real model has passed it yet. The two local models tried failed honestly (`llama3.2:3b` and
`qwen3.5:2b` on the small `hello-file` task, and `qwen3.5:2b` on this job), and the Claude live run is
deferred until an API key exists.

## Evidence bundles: hand a run to someone else

`orbis export` packages one finished run into a folder (or a zip file). `orbis verify-bundle` checks it
offline, on any machine with ORBIS installed, without your `.orbis` database:

```bash
orbis export <run-id> --out my-run            # a folder; add --zip for one file
orbis export <run-id> --include-files         # also copy the run's final files
orbis verify-bundle my-run                    # PASS/FAIL for each check; exit code 0 means all passed
```

A bundle holds the task, agent and policy files the run used, the full trace (`trace.jsonl`), summaries
worked out from the trace (`plan.json`, `verification.json`, `environment.json`,
`workspace-manifest.json`), the diff for a project-folder run, the recording if the run was recorded, a
`README.txt`, and a `manifest.json` with the SHA-256 hash of every file.

`verify-bundle` checks that every file matches the manifest and nothing was added; that the trace's hash
chain is unbroken and ends at the final hash; that the task, agent and policy files are exactly the ones
the trace recorded; that each summary file is exactly what the trace says; and, with `--include-files`,
that the files are the run's final files.

Two things to know:

- **A bundle can contain private material:** prompts, file contents and model replies. Secrets that ORBIS
  knows about, and common key shapes (GitHub, AWS, Slack and others), are already redacted, and
  `--include-files` refuses a file that holds one. Still, read a bundle before you share it. ORBIS never
  uploads it.
- **A bundle proves it is consistent, not that it is the original.** Someone could build a whole new,
  consistent bundle. To rule that out, compare the final hash that `verify-bundle` prints with the one
  ORBIS printed when the run ended, kept somewhere else (a commit message, a ticket).

## The memory store

Milestone 3 gives agents a memory that lasts between runs ([plan](docs/milestone-3.md)). The store, its
owner commands, keyword search and the agents' memory tools are built and tested; measured sizes and speeds,
losses included, are in [evaluations/memory/results/](evaluations/memory/results/). Two of those losses: the
store is bigger than a plain `tar` + zstd archive of the same files, and notes of 200 to 300 bytes take more
room stored than raw. For the owner:

```bash
orbis memory add project:docs notes/plan.md plan.md   # store a file (a new version if it changed)
orbis memory get project:docs notes/plan.md           # the exact bytes back, checked by SHA-256
orbis memory list project:docs                        # items, versions, who stored them
orbis memory stats                                    # sizes and savings, all overhead counted
orbis memory verify                                   # re-check everything
orbis memory search "launch budget" --scope project:docs   # keyword search, best passages first
orbis memory copy private:helper plan.md project:docs # the only way content moves between scopes
orbis memory forget project:docs notes/plan.md        # delete it and compact the file (asks first)
```

Items are cut into pieces, each piece is kept once per scope and compressed with zstd, and every read
re-checks every piece and the whole item, so damaged data is an error, never a wrong answer. Content that
contains an API-key shape (or a secret your policy names) is refused. Memory lives in its own file,
`.orbis/memory.db`.

**Forgetting removes the data from `memory.db` only.** A run that stored or read the item keeps its own
copies: recordings and workspace files in `.orbis/runs/`, and the saved conversation and the start of what
was stored in `.orbis/orbis.db`. `orbis memory forget` says so before you answer, and lists the runs whose
trace shows they stored or read the item, but deletes none of their files. The list can miss copies (a run
that saw the same text in a file, or a store that was refused). Exported bundles, backups and snapshots are
out of its reach too.

For agents: `memory_list`, `memory_search`, `memory_read` and `memory_store`, in scopes that the agent file
asks for, the task allows and the policy's `memory.agents` grants (a scope outside that looks empty). Each
store needs a person's yes unless the policy sets `memory.store_risk: low`. Recalled text reaches the model
labelled as untrusted data, saying who stored it and in which run. Agents can't forget; replay serves
memory from the recording without touching the store. Tasks sent through `orbis mcp serve` get no memory.
Try it: [examples/memory/](examples/memory/README.md).

## Is the new version better?

You changed an agent's instructions and it passed. Was that the change, or luck? `orbis compare` lets the old and
the new version do the same tasks, several times each, and applies a rule that was written down before
(Milestone 7, first step):

```bash
orbis compare suite.yaml --old agent-v1.yaml --new agent-v2.yaml          # says what it can cost, runs nothing
orbis compare suite.yaml --old agent-v1.yaml --new agent-v2.yaml --yes
```

- **The verdict** is better, mixed, cheaper, worse, no difference shown, or incomplete. "Better" means that luck
  alone would do this in at most 5% of cases, with no task passed less often and no big rise in tokens.
- **It needs many runs.** A real jump from 60% to 90% passing is noticed in 5% of cases with 5 runs of each
  version, and in 80% with 30.
- **Trying again raises the bar.** Every try against the same old version on the same tasks is counted, so luck
  doesn't win in the end. `orbis comparisons list` shows them all.
- **New powers come first:** the report starts with any tool, limit or model that the new version gained.
- **Nothing is replaced.** The report, with every run's trace hash, is for you to decide on. `orbis comparisons accept`
  writes your decision down.

**An agent can suggest the change.** `orbis propose` lets another agent study how yours did on practice tasks, and
writes its suggestion to a new agent file. Only the instructions can differ, and it never sees the tasks that count:

```bash
orbis propose suite.yaml --agent agent-v1.yaml --by coach.yaml --out agent-v2.yaml
```

**Tested with one small real model** ([results](evaluations/compare/README.md)): an agent that couldn't open files was
called worse, and an unchanged copy wasn't called different. Whether proposed instructions help is still open: the
tasks were too easy to tell. Try it offline: [examples/compare/](examples/compare/README.md). The rule and its limits:
[docs/milestone-7.md](docs/milestone-7.md).

## Agent teams

An agent can hand a piece of its task to another agent, and a task can ask for a review by another agent. The
operator's policy says which agents exist and who may use whom; by default, nobody can use anybody.

```yaml
team:                                  # in the policy
  agents: {builder: agents/builder.yaml, reviewer: agents/reviewer.yaml}
  delegates: {coordinator: [builder]}  # who may hand work to whom
  max_runs: 8                          # child runs for one task, reviews included
  max_depth: 1                         # helpers can't have helpers
```

| Rule | What it means |
|---|---|
| One budget | A helper gets a slice of what its caller has left, and all it uses counts against the caller. So the limits of the one task a person wrote hold for the whole team |
| No new powers | A helper gets only tools that its caller's task allows, only the files named, and never memory |
| No loops | No circles, no asking twice for the same work, and caps on depth and on the number of runs |
| Files only for passed checks | A helper's files come back only if its own checks passed, and its result is labelled untrusted data |
| Only your verifiers decide | A helper's "done" proves nothing about the task |

Agents work one at a time. The `delegate` tool is a form (agent, objective, reason, files, deliverables,
checks, tools, limits), so every hand-over is on record with its reason. A review is a verifier in the task:

```yaml
verification:
  - {type: file_contains, path: report.md, text: "Total revenue: "}
  - {type: agent_review, agent: reviewer, paths: [data.csv, report.md], criteria: ["Every number is in data.csv."]}
```

ORBIS starts the reviewer itself, after every machine check has passed, with only those files and criteria. It
must not have worked on the task. It is still a model: it can be wrong, or be fooled by text in the files. So a
review can never be a task's only check.

`orbis trace <run> --tree` shows every run of a team: who, why, checks, use. Try it:
[examples/team/](examples/team/README.md).

**Do you need a team? Often not.** With fixed scripts and small files, going through helpers took 1.3 to 2.2
times as many tokens for the same result. It took fewer (0.45 times) only when each helper could keep a large
file to itself ([measurements](docs/milestone-4.md#the-comparison-one-agent-or-a-team)). On a small
real model, a team and one agent both passed three short tasks, and the team used 3 to 4 times the tokens
([results](evaluations/team/README.md)). Large tasks were too hard for a small model with and without a team
([results](evaluations/genesis/README.md#results)).

## Agents that create agents

This is new, and no benefit is shown yet. In the [first test with a real model](evaluations/genesis/README.md#results), a
small free one, large tasks failed with and without a team. For small tasks, the planner rightly created nobody.

A *planner* can split a large task, design a specialist for each piece, and have them build on each other's files.
You decide in the policy what it may do; by default, nobody can create agents.

```yaml
genesis:
  planners: [planner]                  # agents that may use the create_team tool
  template:                            # what every created agent is made from
    model: {provider: anthropic, model: claude-opus-5-5, max_output_tokens: 4000}
    tools: [read_file, write_file]     # the most it can have: low-risk tools, never memory
  max_agents: 12                       # for one task, corrections and reviews included
  max_parallel: 3                      # working at the same time
  max_share: 0.7                       # most of what is left that one round may use
  ask_first: true                      # show me every team before it starts
```

- **You are asked first.** You see every piece, the full instructions of every new agent, and the most the team can use.
- **One budget.** It is divided before anyone starts, so a team can't spend more than your task allows.
- **Questions, if you allow them.** With `max_questions: 2`, an agent can ask the one whose work it builds on, who still
  knows what it read. With `ask_planner: true` it can also ask the planner ([more](docs/milestone-11.md)). Off by default.
  In a [first test](evaluations/questions/README.md#results) a small real model used questions to teammates well, on tasks
  made for it. Asking the planner is not tested with a real model yet.
- **Side by side.** Up to `max_parallel` agents (3, unless you change it) work at the same time. One starts when those it
  needs have passed their checks. It gets their files and a short note from each.
- **More rounds.** If something failed or is missing, the planner can ask for more agents, for just that part.
- **No spreading.** Created agents can't create agents. They exist for one task, and the trace keeps their full text.
- **Keep a good one.** `orbis agents` lists the agents that were created. `orbis agents keep <run-id> <name>` shows one's
  full text and saves it as an agent file. Your policy stays as it is until you change it.

Watch it for free, without an AI model, from the repository's top folder. ORBIS asks you before each of the two rounds:

```bash
orbis run examples/genesis/task.yaml --agent examples/genesis/agents/planner.yaml \
  --policy examples/genesis/policy.yaml --script examples/genesis/script.yaml --live
```

Plan and status: [docs/milestone-8.md](docs/milestone-8.md).

## Agents that run their own programs

An agent can try the Python program it wrote in a closed box: a copy of the task's files, no network, no other programs,
none of your files or keys. ORBIS can also run the finished program itself and compare what it prints, so a program that
only looks right doesn't pass. This is off until you add a `sandbox` section to your policy, and then you still see and
approve each program.

```bash
pip install "project-orbis[sandbox]"
orbis sandbox install   # the box's Python, 6 MB, compiled from Python's own source and checked
orbis sandbox test      # 28 hostile programs try to get out
```

It is a strong wall, not a promise. In a [test with a small real model](evaluations/programs/README.md#results) it didn't help:
the agent kept testing until its turns ran out. How to use it and what it can't do: [docs/sandbox.md](docs/sandbox.md). Example: [examples/sandbox/](examples/sandbox/README.md).

## Watch your agents in the browser

```bash
orbis open
```

A page opens with your tasks. Each one is a moving flow, from the job through the agents to ORBIS's checks and the result, and
you can replay it afterwards. With [Ollama](https://ollama.com), you also choose a free AI model there with a click. Only your own
computer can open the page, and ORBIS sends nothing anywhere. Start a task with it, and you answer the agents' questions there too:

```bash
orbis open examples/genesis/task.yaml --agent examples/genesis/agents/planner.yaml \
  --policy examples/genesis/policy.yaml --script examples/genesis/script.yaml
```

On the page, "Start a task" offers the task files of the folder where you ran the command, or a form for a new one. You see the
whole task and the most it can cost before it starts. A result that passed its checks can be saved into your folder.

Tasks that you start with `orbis run` appear on the page as well, but ask in their terminal.
[How to use the page](docs/page.md).

## Use it as a library

```python
import orbis

task = orbis.load_task("examples/hello-file/task.yaml")
agent = orbis.load_genome("examples/hello-file/agent.yaml")

with orbis.Harness.from_default_config() as harness:
    result = harness.run(
        task, agent, adapter=orbis.ScriptedAdapter.from_file("examples/hello-file/script.yaml")
    )

print(result.status, result.cost_usd, result.final_hash)
for event in result.events():
    print(event.seq, event.type, event.payload)
```

Leave out `adapter=` to use the model named in the genome.

## Writing your own agents and tasks

Copy a folder in [examples/](examples/) and edit it. `orbis validate my-task.yaml my-agent.yaml` checks
your files, and `orbis schema task|genome|policy` prints a JSON Schema so editors and other languages can
validate them too. Key ideas:

- A **task** states the objective, deliverables, requirements, which tools it allows, its limits, and at
  least one **verifier**. The agent sees the human-readable `acceptance_criteria`, never the verifiers,
  and when a check fails it is told what is wrong but never the expected answer. The verifiers:

  | Verifier | Passes when |
  |---|---|
  | `file_exists`, `file_absent` | The file is there, or is not |
  | `file_contains` | The file contains one piece of text |
  | `file_contains_all` | The file contains every text in `texts` (on failure: how many are missing, not which) |
  | `file_equals` | The file has exactly the `expected` content |
  | `file_matches` | A Python regular expression (`pattern`, at most 500 characters) matches somewhere in the file |
  | `json_schema` | The file is JSON that matches `schema` (failures name the place and the rule, never the expected value) |
  | `files_unchanged` | Every file in `paths` (or, without `paths`, every file outside `write_paths`) is byte-identical to how it was when the run started |
  | `program_output` | A Python program prints the right `output` for each `input` in `cases`; it runs in the [sandbox](docs/sandbox.md) |

  `file_matches` and `json_schema` run in a separate process that is stopped after 10 seconds, because
  some patterns can take practically forever on the wrong text. A schema's references to other schemas
  are never downloaded.
- Input files go **inline** in the task (`inputs: [{path, content}]`), so a task file can never pull files
  from your computer into a prompt.
- An operator **policy** (`.orbis/policy.yaml`, optional) sets hard ceilings, allowed providers and tools,
  quotas and prices. Tasks and agents can only narrow it.

## How ORBIS keeps an agent in bounds

| Risk | What ORBIS does |
|---|---|
| The model is tricked by text in a file | It can only *request* actions; code checks every request |
| It calls a tool it shouldn't | Refused and logged; the tool never runs |
| It writes outside its folder | Blocked by path rules and filesystem checks |
| It changes your real files | It only ever has a copy; `orbis apply` asks you, and refuses if your files changed meanwhile |
| It loops forever or overspends | Turn, tool, token, cost and time limits stop it |
| It says "done" when it isn't | Independent verifiers decide; failures are retried only within limits |
| Agents create helpers without end, or spend through them | Caps on depth and runs, one budget for the whole team, and your yes before a planner's new agents start |
| Someone edits the log afterwards | The hash chain no longer verifies |
| An API key leaks into the log | Configured secrets and common key shapes are redacted before storage |

Full analysis: [docs/threat-model.md](docs/threat-model.md).

## Known limitations

- Only the agents of a created team can work at the same time; helpers (`delegate`) work one by one. A2A works only as a server for programs on the same computer
  (`orbis a2a serve`); ORBIS can't hand work to outside agents. Only local MCP servers (stdio) are supported.
- Teams and reviews have been tried with one small real model, on short tasks only. A reviewer agent can be
  wrong or fooled. A child run can't be resumed on its own, and tasks sent through `orbis mcp serve` can't use
  teams.
- An evidence bundle holds one run. For a team it holds the root run, with the children's final hashes (and,
  if the run was recorded, their recordings), but not the children's own traces.
- Tools run in the ORBIS process, except an agent's Python programs, which run in the [sandbox](docs/sandbox.md). No tool
  can run shell commands or other languages.
- The trace is tamper-*evident*, not tamper-*proof*: someone with write access to `.orbis/orbis.db` can
  rebuild the whole chain. Keep the final hash printed at the end of a run if it matters.
- Costs are estimates from a price table (as of 2026-12-24) and can go out of date. Unknown models are
  priced conservatively or rejected.
- Resume has been tested with the scripted model and the file and MCP tools. Resuming a real Claude run
  (which carries Claude's thinking blocks across the crash) has not been tried live yet.
- Whatever is in the prompt is sent to the model provider you choose. In project-folder mode that
  includes the names of the copied files and anything the agent reads.
- `orbis apply` replaces files one at a time. If it fails part-way (a full disk, a locked file), the files
  already changed stay changed; the trace records exactly which ones.
- ORBIS's own MCP server is local only (stdio, started by the calling tool): no remote access, one run at a
  time, and no way to approve sensitive tools through it. A cancel takes effect between steps, so a model
  call already under way finishes (and is paid for) first.
- The memory tools have been tested with a scripted model only; no real model has used them yet. Search is by
  keyword, so it misses passages worded differently. A label saying recalled text is untrusted doesn't make a
  model immune to it, so read what you approve for storing.
- Memory is lossless, not magic: random or already-compressed data doesn't shrink, very small notes take more
  room than their text, and `orbis memory add`, `copy` and `forget` are not recorded in any trace.
- Evidence bundles are not signed. `verify-bundle` checks the diff and the recording in a bundle only
  against the manifest's hashes; it does not replay the recording.

## Project layout

```text
src/orbis/        the harness (contracts, governance, tools, workspace, models, store, trace, cli)
examples/         ready-to-run tasks, agents and offline scripts
tests/            automated tests (no network, no paid calls)
docs/             architecture, threat model, roadmap, decisions
```

## Development

```bash
pip install -e ".[dev]"
python -m pytest          # tests
python -m ruff check .    # lint
python -m ruff format .   # format
python -m mypy            # type check
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Every commit needs a `Signed-off-by:` line (`git commit -s`).
Everyone taking part is expected to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Reporting a security problem

Please don't open a public issue. See [SECURITY.md](SECURITY.md) for how to report it privately.

## Follow and support

ORBIS is free and open source, made in India. If it is useful to you:

- a star on [GitHub](https://github.com/Miles-Bruce/Project-Orbis) helps others find it,
- news about it is on [X (@NavakishorSarma)](https://x.com/NavakishorSarma),
- and a coffee is always welcome: [buymeacoffee.com/navakishorS](https://buymeacoffee.com/navakishorS).

## License

[Apache License 2.0](LICENSE). Copyright 2026 The Project ORBIS Authors.
