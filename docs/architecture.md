# ORBIS architecture overview

> Status: **approved** 2026-12-11 ([decisions.md](decisions.md)).
> Last reviewed: 2026-12-23.

## 1. The idea in plain language

Think of ORBIS as a **workshop with a strict foreman**.

- **Agents** are workers. Each one has a written job description (its *Agent Genome*).
- **Tasks** arrive as written work orders (*Task Contracts*) that say what must be done, what tools may be
  used, how much time and money may be spent, and how success will be checked.
- **The harness** is the foreman and the workshop itself. It hands the worker only the tools the work
  order allows, watches the clock and the budget, writes down everything that happens, and, crucially,
  **inspects the finished work itself** instead of trusting the worker's "I'm done".
- **Models** (Claude, GPT, Llama, and others) are the workers' brains. They are plug-in parts. Swapping
  one brain for another must not require rebuilding the workshop.

Everything else in the long-term vision (many agents collaborating, shared memory, agents that improve
over time) is built **on top of** this foreman. That is why the foreman comes first.

## 2. System context: ORBIS and the outside world

```mermaid
flowchart LR
    human(["Human / developer"])
    app(["Another program<br/>(imports ORBIS as a library)"])
    ext_agent(["External agent<br/>(any framework, via A2A)"])

    subgraph ORBIS["ORBIS (runs on your machine or server)"]
        cli["CLI: orbis ..."]
        lib["Python library: import orbis"]
        harness["Harness runtime"]
        store[("Local state<br/>SQLite: runs, events,<br/>chunk store")]
        ws[["Per-run workspace<br/>(sandboxed folder)"]]
    end

    providers(["Model providers<br/>Anthropic, OpenAI-compatible,<br/>local models via Ollama, ..."])
    mcp(["MCP servers<br/>(external tools)"])

    human --> cli
    app --> lib
    ext_agent -. "M6: A2A" .-> harness
    cli --> harness
    lib --> harness
    harness --> store
    harness --> ws
    harness -- "model adapters" --> providers
    harness -. "M2: MCP client" .-> mcp
    harness -. "M6: A2A client" .-> ext_agent
```

Solid lines exist in Milestone 1. Dotted lines are later milestones (see [roadmap.md](roadmap.md)).

**Why both a CLI and a library?** The CLI is for people ("run this task, show me the trace"). The
library is for other software ("embed an ORBIS agent inside my app"). The CLI is a thin layer over the
library, so they can never disagree about behaviour.

## 3. The five systems mapped onto the build order

The [vision](vision.md) names five long-term systems. Here is where each starts, so nobody builds them all at
once:

| System | What it does | First appears | Seed in Milestone 1 |
|---|---|---|---|
| **Governance** | Permissions, budgets, approvals, stop switch | **M1** | Policy checks, limits, ceilings, cancel |
| **Agent Genesis** | Defining, versioning, creating agents | **M1** (definition only) | Agent Genome file + validation. M4 adds a registry of agents the operator lists; agents that write new agents wait for M7 |
| **Collective Memory** | Scoped memory and the chunk store | M3 | None (the run store is not "memory") |
| **Agent Society** | Delegation, messaging, collaboration | M4 (built: delegation and review) | `parent_task_id` in the Task Contract |
| **Capability Evolution** | Benchmark-driven improvement | M7+ | `orbis compare` measures whether a new version of an agent is better (M7, step 0) |

## 4. The seven harness layers

```mermaid
flowchart TB
    subgraph H["ORBIS harness (one run)"]
        direction TB
        L7["7. Governance<br/>policy engine, ceilings, autonomy mode, cancel"]
        L3["3. Context management<br/>builds the prompt from Genome + Task Contract"]
        L4["4. Lifecycle / orchestration<br/>the run loop and its state machine"]
        L2["2. Tool interface<br/>registry, schemas, argument validation, timeouts"]
        L1["1. Execution environment<br/>per-run workspace folder, path jail"]
        L6["6. Verification<br/>independent checks of the result"]
        L5["5. Observability<br/>structured events written to the run store"]
    end

    model(["Model adapter"])
    L7 -- "approves / denies every action" --> L4
    L3 --> L4
    L4 <--> model
    L4 -- "tool call request" --> L7
    L7 -- "if permitted" --> L2
    L2 --> L1
    L4 -- "agent claims done" --> L6
    L6 -- "pass / fail + feedback" --> L4
    L4 -. "every step emits events" .-> L5
    L2 -.-> L5
    L6 -.-> L5
    L7 -.-> L5
```

| Layer | Milestone 1 implementation | Later |
|---|---|---|
| 1. Execution environment | Each run gets its own folder. File tools cannot escape it (path traversal and symlink checks). M2: a task may start from a copy of a real folder named in the policy; writes are limited to the task's `write_paths`; `orbis apply` copies changes back after review. M9: agents' Python programs run only in [a closed box](sandbox.md). | Other languages in containers |
| 2. Tool interface | Tool registry; each tool declares a typed input schema, a risk level, and a timeout. Arguments are validated before the tool runs. | MCP tools wrapped as ORBIS tools (M2) |
| 3. Context management | System prompt assembled from Genome (identity, purpose) + Task Contract (objective, requirements, acceptance criteria in words). M3: recalled memory enters as labelled, untrusted data. | Token budgeting and summaries |
| 4. Lifecycle | One agent, one run loop, a state machine (below), bounded retries after failed verification. | M2: checkpoints and resume. M4: child runs, one at a time (section 10) |
| 5. Observability | Every step writes a structured event to SQLite. `orbis trace` renders a readable timeline; JSONL export. M2: `orbis export` writes an evidence bundle that `orbis verify-bundle` checks offline. M5: `--live`, a view that changes in place, fed by the same events. | OpenTelemetry export |
| 6. Verification | Verifiers declared in the Task Contract run in harness code, not inside the agent. M2 adds `file_contains_all`, `file_matches`, `json_schema` and `files_unchanged`; pattern and schema checks run in a separate, time-limited process. | M9 (built): `program_output` runs the agent's program in the sandbox. M4 (built): `agent_review`, a check by another agent, never the only one |
| 7. Governance | Least-privilege tool set, global ceilings, budgets, timeouts, cancel, fail-closed rules. | Interactive approvals (M2), autonomy modes beyond `supervised` |

## 5. Core data objects

Three declarative objects drive everything. All are validated by code before anything runs.

```mermaid
classDiagram
    class AgentGenome {
        orbis_genome: "1"
        name, version
        purpose
        model: provider, model, params
        tools: list of tool names
        memory_scope: none, or a list of private / project:name
        autonomy: supervised | bounded
        limits: default limits
        evaluation: required checks
    }
    class TaskContract {
        orbis_task: "1"
        task_id, parent_task_id
        objective, deliverables
        requirements, constraints
        allowed_tools
        autonomy
        limits: steps, tool calls, tokens, cost, timeout, attempts
        verification: list of verifier specs
    }
    class HarnessPolicy {
        ceilings: hard maximums
        allowed_providers
        workspace_root
        fail_closed rules
    }
    class Run {
        run_id, status
        genome_hash, task_hash, policy_hash
        usage: tokens, cost
        events
    }
    TaskContract --> Run : starts
    AgentGenome --> Run : configures
    HarnessPolicy --> Run : bounds
```

**Effective permissions are the intersection, never the union.** An agent may only use a tool if the
Genome lists it **and** the Task Contract allows it **and** the Harness Policy does not forbid it.
Limits work the same way: the effective limit is the *smallest* of the three. A task file can make an
agent *more* restricted, never less. This is how "the system must never silently rewrite its own safety
boundaries" is enforced in code: the Harness Policy is loaded from the operator's config at start-up, no
tool can write to it, and its hash is recorded on every run.

## 6. Agent lifecycle (one run)

```mermaid
stateDiagram-v2
    [*] --> created : orbis run
    created --> rejected : contract or genome invalid,<br/>or exceeds policy ceilings
    created --> running : validated, limits resolved
    running --> running : model turn / tool call
    running --> verifying : agent claims done
    verifying --> succeeded : all verifiers pass
    verifying --> running : verifiers fail and<br/>attempts remain (feedback given)
    verifying --> failed : verifiers fail,<br/>no attempts left
    running --> failed : unrecoverable error
    running --> verifying : no turns, tool calls or budget<br/>left for another model call
    verifying --> budget_exceeded : verifiers fail after<br/>such a limit
    running --> budget_exceeded : went over the tokens<br/>or cost limit
    running --> timed_out : wall-clock deadline hit
    running --> cancelled : orbis cancel or Ctrl+C
    running --> interrupted : process died<br/>(detected on next start)
    interrupted --> running : orbis resume<br/>(all checks pass)
    rejected --> [*]
    succeeded --> [*]
    failed --> [*]
    budget_exceeded --> [*]
    timed_out --> [*]
    cancelled --> [*]
```

Key point: **only the verifier can move a run to `succeeded`.** The agent saying "done" only moves it to
`verifying`. So does running out of turns, since D-035: what the agent has done by then is checked once more.

`interrupted`: if the machine crashes mid-run, the run's state and every event up to the crash are
already on disk. On the next start ORBIS marks such runs `interrupted` so nothing is left falsely
"running". Since M2, `orbis resume` continues such a run from its latest checkpoint, without resetting
any budget and without silently repeating a tool call the crash interrupted (see
[milestone-2.md, step 4](milestone-2.md#step-4-resume)). A run that cannot be resumed safely stays
`interrupted`.

## 7. Data flow of a single run (Milestone 1)

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant CLI as orbis CLI
    participant H as Harness
    participant G as Governance
    participant DB as Run store (SQLite)
    participant M as Model adapter
    participant T as Tool (read_file / write_file)
    participant V as Verifier

    U->>CLI: orbis run task.yaml --agent agent.yaml
    CLI->>H: load + validate contract, genome, policy
    H->>G: resolve effective tools and limits
    G-->>H: tools = {write_file}, limits = min(...)
    H->>DB: run.created, run.started (hashes recorded)
    loop until agent claims done or a limit is hit
        H->>M: prompt + allowed tool schemas
        M-->>H: response (text and/or tool call) + token usage
        H->>DB: model.response (tokens, est. cost)
        H->>G: may agent call write_file with these args?
        alt permitted and arguments valid
            G-->>H: allow
            H->>T: execute (inside run workspace, with timeout)
            T-->>H: result (treated as untrusted data)
            H->>DB: tool.completed
        else not permitted or invalid
            G-->>H: deny (reason)
            H->>DB: tool.denied
            H->>M: error returned to the agent as a tool result
        end
    end
    H->>DB: agent.claimed_done
    H->>V: run verifiers against the workspace
    V-->>H: pass / fail with evidence
    H->>DB: verification.result, run.finished(status)
    CLI-->>U: status + where to read the trace
    U->>CLI: orbis trace RUN_ID
```

## 8. Memory and the chunk store (Milestone 3)

The "tiny pieces" store has its own design document: [memory-store.md](memory-store.md). Agents reach it only
through four governed tools (`memory_list`, `memory_search`, `memory_read`, `memory_store`), in scopes that
the genome asks for, the task allows and the policy grants. Recalled text enters the context as untrusted
data. In one picture:

```mermaid
flowchart LR
    src["Original file or message"] --> chunker["Content-defined chunker<br/>(boundaries follow content)"]
    chunker --> hash["Hash each chunk<br/>SHA-256 = chunk ID"]
    hash --> dedup{"Chunk ID already<br/>stored in this scope?"}
    dedup -- "yes" --> ref["Just reference it"]
    dedup -- "no" --> comp["Compress (zstd)<br/>and store once"]
    ref --> manifest["Manifest: ordered list of chunk IDs<br/>+ length + whole-file hash"]
    comp --> manifest
    manifest --> rebuild["Rebuild: concatenate chunks,<br/>check whole-file hash = exact original"]
    src --> sem["Text units + keyword search<br/>(exact byte ranges)"]
    sem --> recall["Agents find passages<br/>without loading everything"]
```

## 9. Working with other agents and tools (open standards)

Checked on 2026-12-11:

- **MCP (Model Context Protocol)**, latest stable revision **2026-07-28**. This revision moved MCP to a
  stateless request/response model and deprecated Roots, Sampling and Logging. ORBIS will use MCP in
  two directions:
  - **M2: ORBIS as an MCP client.** Tools from any MCP server become ORBIS tools. They still pass through
    ORBIS governance (permission check, argument validation, timeout, trace). Their output is treated as
    untrusted.
  - **M6: ORBIS as an MCP server.** Other agents (for example, a coding assistant) can call ORBIS
    capabilities such as "run this task contract" or "recall from memory".
- **A2A (Agent2Agent Protocol)**, **v1.0**, governed by the Linux Foundation. Defines Agent Cards
  (discovery), Tasks, and bindings over JSON-RPC 2.0, gRPC, and HTTP+JSON.
  - **M6:** ORBIS publishes an Agent Card generated from each Agent Genome, accepts A2A tasks (mapped
    onto Task Contracts, so the same governance applies), and can delegate to external A2A agents. An
    external agent is treated like a tool with elevated risk: permissioned, budgeted, traced, and its
    output verified.

**Design consequence for M1:** the Task Contract and Agent Genome fields are chosen so they can be
mapped onto A2A Tasks and Agent Cards later without breaking changes. We do not implement either
protocol in M1.

Sources: [MCP specification 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/index.md),
[MCP changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog.md),
[A2A one-year update (Linux Foundation)](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year),
[A2A project on GitHub](https://github.com/a2aproject).

## 10. Bounded multi-agent teams (Milestone 4)

```mermaid
flowchart TB
    root["Root task<br/>(budget: 100%)"] --> coord["Coordinator agent"]
    coord -- "delegate: a form" --> gov{{"Rules: who may use whom, max runs, max depth,<br/>no circles, no repeats, tools only shrink"}}
    gov -- "child contract<br/>(budget slice, depth+1)" --> a["Helper, one at a time"]
    a -- "named files, if its checks pass" --> coord
    coord -- "claims done" --> verify["Machine checks"]
    verify -- "all passed" --> review["Independent reviewer<br/>(only if the task asks)"]
```

Child tasks can only receive a *slice* of the parent's remaining budget, so a delegation tree can never
spend more than the root task allowed. Every delegation must give a reason, which is recorded in the trace.

A child is an ordinary run: its own Task Contract, workspace, checkpoints and hash-chained trace, in the same
thread as its caller. The caller's trace holds the child's final hash (`delegation.finished`), so an intact
root trace vouches for the team. Whatever a child used is added to the caller's own counters, whichever way
the child ended; after a crash, an unfinished child is charged its whole slice. Plan, rules and measurements:
[milestone-4.md](milestone-4.md).

**Created teams (Milestone 8).** With `create_team` a planner hands in a whole plan at once: pieces, who does each, and
what each needs from the others. An agent that doesn't exist yet is described in the plan and made from the operator's
template. The harness checks the plan, divides the budget, asks a person, and runs the pieces in the order of their
needs, several at once. Each piece is a child run as above, in a thread with its own database connection. Only the
planner's thread changes the planner's run, and charges, the recording and the answer to the planner follow the order of
the plan. The planner's trace holds the full text of every agent it created (`agent.created`) and the plan
(`team.planned`). `orbis agents keep` turns such a text into an ordinary agent file, after a person has read it. Rules: [milestone-8.md](milestone-8.md).

## 11. Code layout (as built in Milestone 1)

The original vision brief suggested a top-level folder called `universe/`. The Python package is named `orbis`
instead: `import orbis` is unambiguous and matches the brand, while `import universe` is generic and
likely to clash with other packages. Milestone 1 uses flat modules; sub-packages appear when a layer grows.

```
Project-Orbis/
├── src/orbis/
│   ├── __init__.py          # public library API
│   ├── contracts.py         # TaskContract, AgentGenome, HarnessPolicy, loading, JSON Schema
│   ├── paths.py             # portable relative-path rules
│   ├── governance.py        # layer 7: effective tools and limits, authorize()
│   ├── context.py           # layer 3: system prompt, task message, untrusted-output labels
│   ├── harness.py           # layer 4: Harness, run loop, state machine
│   ├── tools.py             # layer 2: Tool base class, registry, validation, timeouts
│   ├── tools_builtin.py     # read_file, write_file
│   ├── workspace.py         # layer 1: per-run folder, path jail, quotas
│   ├── verify.py            # layer 6: verifiers
│   ├── team.py              # the agent registry and who may use whom (M4)
│   ├── skills.py            # instructions that several agents share (M7)
│   ├── compare.py           # is a new version of an agent better, or lucky? (M7)
│   ├── propose.py           # an agent proposes instructions for another one (M7)
│   ├── delegation.py        # the delegate tool: form, slices, files, charging, after a crash (M4)
│   ├── genesis.py           # the create_team tool: agents created for a task (M8)
│   ├── programs.py          # the run_python tool, and who runs an agent's programs (M9)
│   ├── sandbox.py, sandbox_worker.py  # the closed box: Python as WebAssembly in its own process (M9)
│   ├── sandbox_check.py     # orbis sandbox test: hostile programs (M9)
│   ├── created.py           # orbis agents: list created agents, keep one as a file (M8)
│   ├── review.py            # the agent_review check: another agent's verdict (M4)
│   ├── team_view.py         # orbis trace --tree (M4)
│   ├── live.py              # the live view: orbis run --live (M5)
│   ├── demo.py, demo_files/ # orbis demo: examples/team/ inside the package (M5)
│   ├── starter.py, starter_files/ # orbis new: a small working agent to change into your own
│   ├── team_bench.py        # one agent or a team: python -m orbis.team_bench (M4)
│   ├── store.py             # layer 5: SQLite runs + hash-chained events
│   ├── trace.py             # layer 5: readable trace, JSONL export
│   ├── redaction.py         # secret redaction before storage
│   ├── secret_shapes.py     # the one list of credential shapes (redaction, errors, memory)
│   ├── pricing.py           # price table, cost estimates
│   ├── procs.py             # crash detection (process liveness)
│   ├── mcp.py               # MCP client: approved, pinned tools from local servers (M2)
│   ├── mcp_server.py        # ORBIS as an MCP server: the protocol side of `orbis mcp serve` (M2.5)
│   ├── serve.py             # runs a caller's task under the operator's rules (M2.5; also used by A2A)
│   ├── a2a_server.py        # ORBIS as an A2A 1.0 agent: the protocol side of `orbis a2a serve` (M6)
│   ├── page.py              # orbis open: what the browser page asks for (M10)
│   ├── desk.py              # the tasks that orbis open runs, and the questions they ask on the page (M10)
│   ├── kit.py               # what the page can start, and the look at it before it starts (M10)
│   ├── page_files/          # the page itself: HTML, a style sheet and two scripts (M10)
│   ├── local_http.py        # the HTTP server under it: this computer only, tokens, limits (M6)
│   ├── approvals.py         # a person approves each sensitive tool call (M2)
│   ├── checkpoint.py        # checkpoint contents and workspace hashes for resume (M2)
│   ├── project.py           # copy of a real folder, diff, apply (M2)
│   ├── bundle.py            # evidence bundles: orbis export, orbis verify-bundle (M2)
│   ├── schemas.py           # JSON Schema checks that never download anything (M2)
│   ├── verify_worker.py     # pattern and schema checks in a separate, time-limited process (M2)
│   ├── errors.py
│   ├── cli.py               # the `orbis` command (also `python -m orbis`)
│   ├── memory/              # the memory store (M3)
│   │   ├── chunker.py       # content-defined chunking (FastCDC)
│   │   ├── codec.py         # zstd with capped decompression (compression.zstd or backports.zstd)
│   │   ├── guard.py         # refuses named secrets and API-key shapes before storing
│   │   ├── store.py         # the lossless store: pieces, manifests, scopes, forget, verify
│   │   ├── units.py         # text units: headings, paragraphs, code blocks, Python definitions
│   │   ├── index.py         # keyword search (BM25), read at search time or from a stored index
│   │   ├── agent_tools.py   # the agents' memory tools, their grants, and replay from a recording
│   │   ├── usage.py         # which runs stored or read an item, from the trace
│   │   └── bench/           # the benchmark: python -m orbis.memory.bench
│   └── models/
│       ├── base.py          # ModelAdapter interface + normalized types
│       ├── scripted.py      # offline, deterministic adapter
│       ├── anthropic_adapter.py  # Claude via the official SDK (D-005)
│       ├── openai_compat.py # OpenAI-compatible servers (Ollama, vLLM, ...), standard library only
│       └── recording.py     # record a run's model traffic; replay it for free (M2)
├── examples/hello-file/, injection-guard/, local/, mcp/, approval/, changelog/, mcp-server/, memory/, team/, sandbox/
├── evaluations/memory/   # benchmark expectations, questions and results
├── tests/
├── docs/
├── .github/              # CI workflow, issue and pull request templates
├── pyproject.toml, pylock.toml, README.md, CONTRIBUTING.md, SECURITY.md, CODE_OF_CONDUCT.md
├── LICENSE, NOTICE
```

Folders for evolution and interfaces are **not created** until the milestone that needs them.
