# Changelog

All notable changes to ORBIS are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and version numbers follow
[Semantic Versioning](https://semver.org/). ORBIS is **pre-alpha**: before 1.0, any release may change
file formats, commands or the library API.

## [Unreleased]

### Changed

- **An agent that runs out of turns, tool calls or budget without saying that it is done is checked anyway.** If every check
  passes, the run now ends as `succeeded`, with a note that the agent did not finish by itself; before, it always ended as
  `budget_exceeded`. `orbis run --json` shows the note as `note`. A run that went over its tokens, cost or time still doesn't pass,
  and a reviewer still has to finish. Recordings made by older versions replay as they did then
  ([D-035](docs/decisions.md)).
- The front page on GitHub is short now, with a moving picture of agents at work. The long description of every feature is the
  [manual](docs/guide.md). New: [first tasks](docs/first-tasks.md) for people who want to help.

## [0.8.0] - 2026-12-26

Release notes: [docs/releases/v0.8.0.md](docs/releases/v0.8.0.md).

Milestone 11, agents that ask each other ([plan](docs/milestone-11.md)), and a page that shows agents at work as a moving flow
([guide](docs/page.md)).

### Added

- In a created team, an agent can ask the agent whose work it builds on (`ask_teammate`). That agent answers from its own
  conversation. The trace, `orbis trace --tree`, the live view and the page show the talk. Off unless the policy sets `genesis.max_questions` ([plan](docs/milestone-11.md)).
- With `genesis.ask_planner`, the agents of a team can also ask the planner who made it, for example what a request means.
- The page of `orbis open` lists the AI models on your computer, and you choose one for a task with a click. The agent's file
  stays as it is. Only servers that your policy names are asked, and only on this computer.
- Before a task starts, the page also says if an AI model can't use the tools that the agent needs, or if it works on another
  computer, as Ollama's cloud models do.
- The page shows a task as a moving flow: from the job, through the agents, to ORBIS's checks and the result. You see files
  and questions travel, and what each agent does right now. A finished task can be played again, or looked at step by step.
- Below the flow, the page says what you can rely on: checks passed, an untouched record, approvals, and where your files are.

### Changed

- If a plan for a team doesn't say who does a piece, ORBIS now explains how to say it. A mistake that is in many places of
  an agent's tool call is explained once, with all the places.

### Fixed

- While a team was at work, the live view and the page showed agents that still waited as "Not started", and showed them in
  the wrong colour when they worked.

## [0.7.0] - 2026-12-25

Release notes: [docs/releases/v0.7.0.md](docs/releases/v0.7.0.md).

Milestone 9, a closed box for agents' programs ([how to use it](docs/sandbox.md)), and Milestone 10, a page in
the browser ([plan](docs/milestone-10.md)).

### Added

- `orbis open` shows your tasks and their agents in the browser: who works on what, who waits for whose files, the checks
  and the results. Only this computer can open the page.
- `orbis open task.yaml --agent agent.yaml` also starts that task. You answer its questions on the page and can stop it there.
- The page can also start tasks, from the files of a folder or from a form, and save a checked result into your folder. Where
  answers written in advance lie beside the task, they are chosen already.
- Before the page starts a task, it looks whether the agent's AI model is there. If Ollama isn't running or the model isn't
  installed, it says so at once, with the command that helps and the models that you have. Models on other computers are
  not asked.
- The tool `run_python` and the policy section `sandbox`: an agent can run its Python program in a closed box, on a copy
  of the task's files, without network. Off by default, and you approve each program unless you decide otherwise.
- The check `program_output`: ORBIS runs the agent's program on inputs of the task and compares what it prints.
- `orbis sandbox install` gets the box's Python and checks it. `orbis sandbox test` runs 28 hostile programs in the box and
  says whether it holds.
- The optional extra `sandbox` (`pip install "project-orbis[sandbox]"`), which adds the package `wasmtime`.
- Prices for the newest Claude models: Opus 5.6, Sonnet 5.6 and Fable 5.1.

### Changed

- Long runs are faster: a text that was already checked for secrets is not searched again at every checkpoint. What gets
  redacted is unchanged.
- An agent now hears when only three turns or tool calls are left, and that its last turn must be the final reply. Before, it
  couldn't know. In a test with a small real model, agents used up their turns in 22 of 36 runs, 17 of them with
  a right program that was then never checked. Recordings from older versions replay as before.
- When a planner's team has several mistakes, ORBIS now names all of them at once, not only the first. With a slow model, each
  extra round could cost minutes.
- The form for creating a team, which a planner's model reads with every turn, is a fifth shorter. It also no longer says that
  a limit left out means "half": it means an equal part.
- Commands start a little faster: the parts for JSON Schema are loaded only when something needs them.

### Fixed

- If one agent of a team couldn't start, for example because the computer's disk was busy, the results of the whole team
  were lost, with a misleading message. Now only that piece fails, with the real reason. Starting also no longer waits
  for others that are writing, and other waits may take 30 seconds instead of 10.
- Claude Haiku 5.5 costs five times as much when a request is longer than 100,000 tokens. ORBIS now counts that, in the
  estimate and in the cost limit.
- If Claude Opus 5.6 or Fable 5.2 declines a request, Anthropic may let one more model answer than ORBIS knew. The cost
  limit now covers it.
- `orbis resume` refused a run that an older ORBIS had started, and said that the policy file was another one. The real
  reason is that the built-in prices of models have changed. It still refuses, but now says so, and which version can finish it.
- Two ORBIS programs that opened a new state folder at the same moment could fail with a database error.
- ORBIS now needs pydantic 2.12 or newer, and `pip` takes care of it. v0.6.1 and older accepted versions from 2.7, but with
  those the fingerprints of task and policy files came out differently, so a recording from another computer was refused,
  and `orbis schema` failed.

## [0.6.1] - 2026-12-24

Release notes: [docs/releases/v0.6.1.md](docs/releases/v0.6.1.md).

The first version on PyPI. It also holds Milestone 8, agents that create agents ([plan](docs/milestone-8.md)), tested
with scripted agents only so far.

### Added

- ORBIS can be installed with `pip install project-orbis`. Publishing a release on GitHub uploads the package to PyPI,
  without a stored password or token ([how](docs/releasing.md)).
- The `create_team` tool and the policy section `genesis`: a planner splits a task, designs a specialist for each piece
  from the operator's template, and gets their checked files back. It can ask for more agents in further rounds. ORBIS
  checks the whole plan and asks a person before a team starts. Agents that don't need each other work at the same time.
- `orbis agents` lists the agents that planners created, and `orbis agents keep` saves one as an ordinary agent file after
  showing you its whole text. The live view and `orbis trace --tree` show who waits for whom and who created whom.
  [Example](examples/genesis/README.md).
- In a script file, `piece` says which piece of a created team the turns are for.
- `orbis new my-agent` creates a folder with a small working agent: a task with checks, the agent, your policy, a
  free offline script and a short guide. It never replaces a file. Useful after `pip install`, which has no examples.
- Before the first run, `orbis compare` says how much better a new version has to be so that these runs notice it in 4 of
  5 comparisons. So you can see beforehand that a few runs only find large improvements.

### Fixed

- A missing Anthropic key is noticed before a run starts, with advice, and doesn't count as a try in `orbis compare`.
- `orbis compare` and `orbis propose` check before the first run that `--out` can be written, and `compare` prints
  its report first, so a result can't get lost at the end.
- A damaged record of comparisons is still listed, with a warning. Nothing is added to it if its end is unknown.
- `orbis verify-bundle` and `--replay` refuse files in an unexpected form or a damaged zip with a message. Before,
  such a file could end the program with a Python error; it was never accepted.
- A caller of `orbis mcp serve` could end the session with broken Unicode in its own request id. Now it gets an answer.
- `orbis memory` commands say that a damaged `memory.db` is damaged instead of ending with a Python error. Content was
  re-checked before, and is still never returned wrong.
- A folder in place of a file, a file that isn't text, an unusable state folder and a full disk give a message
  instead of a Python error.

## [0.6.0] - 2026-12-23

Release notes: [docs/releases/v0.6.0.md](docs/releases/v0.6.0.md).

Milestone 7: agents that get better, with proof ([plan](docs/milestone-7.md)).

### Added

- `orbis compare`: the old and the new version of an agent do the same tasks, several
  times each, and a rule fixed beforehand says whether the new one is better, cheaper, worse, or not shown to be
  different. It names gained powers first, changes no file, and starts no real model without `--yes`.
  [Example](examples/compare/README.md).
- `orbis comparisons list` and `accept`: a hash-chained record of every comparison and of the versions a person
  accepted. Repeating a comparison raises the bar, so trying until something wins doesn't work.
- `orbis propose`: an agent studies another agent's practice runs and proposes new instructions, in a new file.
  Nothing else can change, and it never sees the tasks that a comparison uses.
- The first test of both with a small real model, with what went wrong: [evaluations/compare/](evaluations/compare/README.md).
- Skills: an agent file can name up to five skills in the open Agent Skills format (`SKILL.md`), each with the SHA-256
  of the text you accepted. `orbis skill` shows one before you use it. ORBIS uses only the text: a skill can't allow a
  tool or run a script. [Example](examples/skills/README.md).
- A new file type, the suite (`orbis_suite`), for `orbis validate` and `orbis schema` too.

## [0.5.0] - 2026-12-23

Release notes: [docs/releases/v0.5.0.md](docs/releases/v0.5.0.md).

Milestones 4 (agent teams, [plan](docs/milestone-4.md)) and 5 (the demo, [plan](docs/milestone-5.md)), and the first
part of Milestone 6 (A2A, [plan](docs/milestone-6.md)).

### Added

- Policy `team:` section: the agents that can be used as helpers or reviewers, who may use whom, and caps on
  the number and depth of child runs. Every agent file is loaded and checked before a run starts.
- `delegate`: an agent hands a piece of its task to a helper as a form (objective, reason, files, deliverables,
  checks, tools, limits). The helper runs in its own workspace with its own trace, on a slice of what its caller
  has left; everything it uses counts against the caller's limits. Its files come back only if its checks pass.
  Work can't go in circles, be asked twice, go deeper or start more runs than the policy allows, or give a
  helper a tool its caller's task doesn't allow.
- One recording holds a whole team, and replay runs every child again from it for free. A run interrupted inside
  a delegation can be resumed: an unfinished helper is charged its whole slice and never started again without a
  person's yes; a finished one is charged what it used and its files are handed over. A child run can't be
  resumed on its own.
- `children:` in script files: the turns of each child run, so a team runs offline.
- `agent_review` in a task's `verification`: after every machine check has passed, the harness lets another agent
  judge named files against criteria. It sees only those files and the criteria, writes a verdict in a fixed
  form, can't have worked on the task, and can't be the only check. Only a clear pass, from a reviewer that read
  every file, passes. Findings go back to the working agent as untrusted data.
- `orbis trace <run> --tree`: every run of a team, with who, why, checks and use; with `--verify` it checks
  every trace and the links between them.
- [examples/team/](examples/team/README.md): a coordinator, a builder and a reviewer, offline and free.
- `orbis.AgentRegistry` in the library: `Harness(policy=..., agents=AgentRegistry.load(policy, folder))`.
- `python -m orbis.team_bench`: the same job by one agent and by a team, compared. Free with fixed scripts; with
  real models only after it has printed the most it can cost and you add `--yes`.
- `orbis demo` (Milestone 5): a small team makes a report while you watch. Offline, free, no API key. The agents'
  words are pre-written, and it says so.
- `orbis run --live` and `orbis resume --live`: one view that changes in place, for one agent or a team.
- `orbis a2a serve` (Milestone 6): another program on this computer can hand ORBIS a task
  over A2A 1.0. Off by default, on 127.0.0.1 only, a token for each caller, with its own agents and limits. No
  new dependency. [Example](examples/a2a-server/README.md).

### Fixed

Found by trying to break the code:

- Secrets are redacted in dictionary keys too, not only in values.
- A reviewer's verdict that gives a key twice ("fail" and "pass") no longer counts as a pass.
- A damaged recording without a provider or model is refused with a clear message.
- The text of `orbis demo` breaks at spaces in a narrow terminal.
- Invisible characters, some of which reorder the text around them, are shown (as `<U+202E>`) in approval
  questions, `orbis diff` and `orbis trace`. A file name could look like a different one.
- `orbis trace` cleans the names of a tool's arguments and the provider's model name before printing them, and
  shows a damaged event as it is instead of stopping there.
- `orbis memory forget` works when the run history is damaged.

## [0.4.0] - 2026-12-23

Release notes: [docs/releases/v0.4.0.md](docs/releases/v0.4.0.md).

Milestone 3, the memory store ([plan and acceptance status](docs/milestone-3.md#acceptance-status-2026-12-23)).

### Added

- `orbis.memory.chunker`: content-defined chunking (FastCDC-style), the first piece of the memory store.
- `orbis.memory.codec`: zstd compression with capped decompression, through the new dependency
  `backports.zstd` on Python 3.11 to 3.13 (Python 3.14 has it built in).
- `orbis memory add | get | list | forget | verify | stats`: the lossless memory store for the owner
  (`.orbis/memory.db`). Content-defined pieces, deduplicated per scope, zstd-compressed, re-checked by SHA-256
  on every read; content, item names and provenance with API-key shapes or named secrets are refused. The
  per-scope size limit counts names, provenance and manifests as well as stored pieces, and stored versions
  per scope are capped (`max_scope_items`).
- Policy `memory:` section (size limits, which agent may use which memory scope, `store_risk`) and
  `memory_scope` in agent files.
- The memory store benchmark, `python -m orbis.memory.bench` (run from a clone): seven local or generated
  corpora, baselines (gzip, zstd, tar, long-distance zstd, git's packed size), a sweep of piece sizes, zstd
  levels and dictionaries, exact-rebuild checks, and a Markdown report that checks each committed
  expectation. CI runs a small smoke version for correctness only.
- The memory store can train a zstd dictionary from a scope's own pieces (owner and benchmark only), and
  can store fixed-size or uncompressed pieces for comparison.
- `orbis memory search`: keyword search (BM25) over the latest versions of text items, by text unit
  (a heading and its paragraph, a paragraph, a code block, or a top-level Python function or class), each
  an exact byte range. `python -m orbis.memory.bench --search` measures it against 30 questions committed
  before the search was built:
  [evaluations/memory/results/2026-12-22-win11-laptop-search.md](evaluations/memory/results/2026-12-22-win11-laptop-search.md).
- Memory tools for agents: `memory_list`, `memory_search`, `memory_read` and `memory_store`, in the scopes
  the agent file asks for, the task allows (new optional task field `memory_scope`) and the policy grants
  (`memory.agents`). A scope outside the grant looks empty. Recalled text is labelled untrusted, with who
  stored it and in which run. `memory_store` needs a person's approval unless the policy sets
  `memory.store_risk: low`; secrets and API-key shapes are refused; agents can't forget. Recordings keep
  every memory result, and replay never opens the store. Example: [examples/memory/](examples/memory/README.md).
- `orbis memory copy`: the owner copies one version of an item into another scope, recording where it came
  from.

### Changed

- `orbis memory forget` says, before it asks and again afterwards, that it cleans `memory.db` only and that
  copies can remain in `.orbis/runs/` and `.orbis/orbis.db`; it lists the runs whose trace shows they stored
  or read the item, and deletes none of their files. It now reports how much content was removed, also for
  small notes (before: "0 piece(s) deleted (0 bytes)"), and says when pieces stay because other items use
  them.
- Tasks sent through `orbis mcp serve` get no memory: the memory grants are removed from the policy the
  server runs with.
- The approval prompt now shows a built-in sensitive tool's arguments (before, only MCP tools had any).
- A new memory database creates its tables in one transaction (one wait for the disk instead of eight).
- Memory store format 2 (the shrink round): small items are kept inside their own record, the new pieces
  of one store share one pack, settings are stored once, and each dictionary records what it learned from,
  so a forget retires a dictionary built from forgotten content. Packs are rewritten on forget so deleted
  bytes leave the file. The scope limit still counts everything. Files of the unreleased format 1 are
  refused, not converted. Second results:
  [evaluations/memory/results/2026-12-22-win11-laptop-format2.md](evaluations/memory/results/2026-12-22-win11-laptop-format2.md)
  (notes under 1 KB: 475 bytes per version against 469 raw, so the goal of "no bigger than raw" was missed
  narrowly; the search index added later makes small notes bigger again).
- The search index (index round): a scope with less than 512 KiB of latest text has no stored index and is
  searched by reading its text; above that it gets a compact stored index (dropped again below 256 KiB).
  Results are the same both ways. Files made with the step 4 index are upgraded in one transaction when
  opened, or refused with a message if an item can't be read. Third results:
  [evaluations/memory/results/2026-12-22-win11-laptop-index.md](evaluations/memory/results/2026-12-22-win11-laptop-index.md)
  (notes of 200 B to 1 KB: 484 bytes per version against 469 raw, was 721 with the step 4 index; docs: no
  index cost by default, +46% with a stored index, was +102%). Storing into scopes with a stored index is
  slower (notes 0.21 to 0.05 MB/s).
- The memory store's defaults are now 2 KiB average pieces (512 B to 16 KiB) and zstd level 19, chosen by the
  benchmark's fixed rule. First results, losses included:
  [evaluations/memory/results/2026-12-22-win11-laptop.md](evaluations/memory/results/2026-12-22-win11-laptop.md).

### Fixed

- Text that isn't valid Unicode (half of a surrogate pair, which JSON can carry) in a model's reply or a tool's
  output stopped a run with an internal error. It is now replaced; in a path it is refused. v0.3.1 has this bug.
- Unusual line separators (such as U+2028) in a model's text made a recording or an exported bundle unreadable.
  v0.3.1 has this bug.

## [0.3.1] - 2026-12-22

A security fix for v0.3.0, released from the `release/0.3.x` branch (it doesn't include the memory store
work above). Release notes: [docs/releases/v0.3.1.md](docs/releases/v0.3.1.md).

### Security

- **Many API-key shapes were not hidden.** Traces, checkpoints and recordings hid only Anthropic- and
  OpenAI-shaped keys, so a GitHub, GitLab, Slack, Stripe, Hugging Face, AWS or Google key, a JSON Web Token
  or a private key that reached a prompt, a tool result or an error was stored in the clear. One shared list
  of credential shapes is now used for traces, checkpoints, recordings, evidence bundles (including the
  diff), and errors shown on screen or returned to an MCP caller; on `main` the memory store uses it too.
  `orbis export --include-files` refuses a file that holds a secret or a key shape. Traces written before
  the fix are not changed. Prompts, including any key an agent read, are still sent to the model provider
  the run uses; this fix covers ORBIS's own records, not what was sent.

## [0.3.0] - 2026-12-22

The first published release. It covers Milestones 1, 2 and 2.5. Versions 0.1 and 0.2 were never published;
the version number follows the milestones (M2.5 is the third step of building).

Release notes: [docs/releases/v0.3.0.md](docs/releases/v0.3.0.md).

### Added

**Milestone 1: a single-agent secure harness**

- Agent Genomes, Task Contracts and the operator's Harness Policy as strictly validated YAML files
  (unknown fields are errors), with JSON Schemas from `orbis schema`.
- Least privilege: a tool is usable only if the genome, the task and the policy all allow it.
- Two file tools, `read_file` and `write_file`, confined to a per-run workspace (escapes through `..`,
  absolute paths, drive letters, symlinks and Windows junctions are blocked).
- Limits on model turns, tool calls, tokens, estimated cost, wall-clock time and verification attempts,
  checked against the worst case before every model call.
- Independent verifiers decide whether a run succeeded: `file_exists`, `file_absent`, `file_contains` and
  `file_equals`.
- A local SQLite run store with a hash-chained, redacted trace; `orbis trace --verify` detects edits.
- Model adapters for Claude (Anthropic's official SDK) and a free, offline scripted model.
- Commands: `orbis run`, `status`, `trace`, `cancel`, `validate`, `schema` and `version`.
- A prompt-injection drill (`examples/injection-guard`).

**Milestone 2: provider independence and real-world tools**

- An OpenAI-compatible adapter (Ollama, vLLM, LM Studio, OpenAI) with HTTP redirects refused and responses
  size-capped.
- Record and replay: record a run's model responses and replay them for free; replay also serves recorded
  MCP results and approval decisions.
- Tools from local MCP servers (stdio, protocol 2026-07-28 with the 2025-11-25 handshake), pinned by
  fingerprint in the policy, with full JSON Schema checks of every call.
- Approval prompts for sensitive tools in supervised runs (no answer means no).
- Checkpoints and `orbis resume` for interrupted runs.
- Four more verifiers: `json_schema`, `file_contains_all`, `file_matches` and `files_unchanged`. Pattern
  and schema checks run in a separate process with a time limit.
- Working on a copy of a real folder, then `orbis diff` and `orbis apply` after you review.
- Evidence bundles: `orbis export` and an offline `orbis verify-bundle`.
- The useful-job example: a changelog update on a copy of ORBIS's own repository (`examples/changelog`).

**Milestone 2.5: ORBIS as an MCP server**

- `orbis mcp serve` offers one MCP tool, `run_task_contract`, so tools like Claude Code can hand ORBIS a
  Task Contract and get back the checked result.
- The caller is treated as untrusted: it picks only agents the operator listed, its task is validated like
  a task file, sensitive tools are refused, project folders are available only if the operator lists them
  (none by default), and a whole-session budget (20 runs and $1.00 by default) caps spending.
- Progress updates during a run; a cancel, a timeout or a closed connection cancels the run, and the trace
  records it.
- Every result and served run's trace says the caller wrote the verifiers.
- `python -m orbis` works.

**Project**

- README with install steps and examples, a security policy, a code of conduct (Contributor Covenant 3.0),
  issue and pull request templates, a public vision summary, the full planning docs and a threat model.
- CI on Linux (Python 3.11 to 3.14) and Windows (3.11 and 3.14), with actions pinned by commit.
- Exact runtime dependency versions and hashes in `pylock.toml`.

### Known limitations

- No real model has passed the changelog job yet: it passes end to end with a scripted model in CI. The
  two small local models tried failed honestly, and the live Claude run is deferred until there is an API
  key.
- One agent and one task at a time; no multi-agent teams, memory or A2A yet.
- Only local MCP servers (stdio).
- The trace is tamper-evident, not tamper-proof. Evidence bundles are not signed.
- Not on PyPI; install from GitHub.

[Unreleased]: https://github.com/Miles-Bruce/Project-Orbis/compare/v0.8.0...HEAD
[0.8.0]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.8.0
[0.7.0]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.7.0
[0.6.1]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.6.1
[0.6.0]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.6.0
[0.5.0]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.5.0
[0.4.0]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.4.0
[0.3.1]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.3.1
[0.3.0]: https://github.com/Miles-Bruce/Project-Orbis/releases/tag/v0.3.0
