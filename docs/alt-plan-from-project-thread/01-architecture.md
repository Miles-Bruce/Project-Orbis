# 01 — Architecture Overview

Status: proposed. Diagrams use Mermaid (GitHub renders them automatically).

## 1. The big idea in one paragraph

A person states a goal. ORBIS turns it into a **Task Contract** (what to do, what counts as done, what is
allowed, how much may be spent). An **agent** works on it inside a **harness**: the harness decides what the
agent can see, which tools it may call, how long and how expensively it may run, and it records everything.
When the agent says "done", an **independent verifier** checks the result. Only then is the task reported
as successful. Later, many agents cooperate through the same harness, and the system learns from traces.

## 2. System context (long-term)

```mermaid
flowchart LR
    Human([Person]) -->|goal| IF[Interfaces<br/>CLI · API · Dashboard later]
    IF --> CORE

    subgraph CORE[ORBIS Universe]
        direction TB
        GEN[Agent Genesis<br/>create · version · retire]
        SOC[Agent Society<br/>discovery · delegation · messaging]
        MEM[Collective Memory<br/>private · project · collective]
        GOV[Governance<br/>permissions · budgets · approvals · stop]
        EVO[Capability Evolution<br/>benchmarks · experiments · promotion]
        H[Universal Agent Harness]
        GEN --> H
        SOC --> H
        MEM <--> H
        GOV -. enforces .-> H
        H -->|traces| EVO
        EVO -. proposes tested changes .-> GEN
    end

    H <-->|adapter| MODELS[(Model providers<br/>local or hosted)]
    H <-->|MCP| EXTTOOLS[(External tools<br/>MCP servers)]
    SOC <-->|A2A| EXTAGENTS[(External agents)]
```

## 3. The harness: seven layers

Every agent action passes through these layers. Governance wraps all of them, which is why it is drawn
around the outside: **a rule in a prompt is a suggestion; a rule in the runtime is a guarantee.**

```mermaid
flowchart TB
    subgraph G[7 · Governance — capabilities, approvals, autonomy mode, budgets, kill switch]
        direction TB
        C[3 · Context management<br/>contract, identity, retrieved memory, token budget]
        L[4 · Lifecycle & orchestration<br/>state machine, checkpoints, retries, cancel]
        T[2 · Tool interface<br/>registry, JSON schemas, validation, timeouts]
        E[1 · Execution environment<br/>workspace dir → later container sandbox]
        V[6 · Verification<br/>independent checks vs acceptance criteria]
        C --> L --> T --> E
        L --> V
    end
    O[5 · Observability<br/>structured events, traces, cost] -.records.- C & L & T & E & V
```

## 4. Milestone 1 component map

Milestone 1 builds only what is inside the box. Everything else stays on paper.

```mermaid
flowchart LR
    CLI[orbis CLI] --> RT
    subgraph M1[Milestone 1 package: orbis]
        RT[Runtime<br/>run loop + state machine]
        TC[Task Contract<br/>pydantic schema]
        POL[Policy engine<br/>capabilities + budgets]
        REG[Tool registry]
        WS[workspace tool<br/>confined to run dir]
        MA[Model adapter interface]
        FAKE[FakeModel<br/>scripted, for tests]
        OAI[OpenAI-compatible adapter<br/>Ollama/LM Studio/hosted]
        VER[Verifier]
        ST[(SQLite store<br/>runs, steps, events)]
        TR[Trace writer<br/>+ redaction]
        RT --> TC
        RT --> POL --> REG --> WS
        RT --> MA --> FAKE & OAI
        RT --> VER
        RT --> TR --> ST
        RT --> ST
    end
```

## 5. One run, step by step

```mermaid
sequenceDiagram
    actor U as Person
    participant R as Runtime
    participant P as Policy
    participant M as Model adapter
    participant T as Tool
    participant V as Verifier
    participant S as Store/Trace

    U->>R: orbis run task.yaml
    R->>R: validate contract + limits
    R->>S: run=SUBMITTED → WORKING (event)
    loop until agent finishes or a budget/timeout/cancel stops it
        R->>M: context + allowed tool schemas
        M-->>R: tool call request (or "finished")
        R->>P: is this call allowed? within budget?
        alt denied
            P-->>R: deny (reason)
            R->>S: event policy.denied
        else allowed
            R->>T: validated input
            T-->>R: output (treated as untrusted data)
            R->>S: event tool.completed + checkpoint
        end
    end
    R->>V: check deliverables against acceptance criteria
    V-->>R: pass / fail with evidence
    R->>S: COMPLETED or FAILED (+ reason)
    R-->>U: result + trace id
```

## 6. Run states (aligned with the A2A protocol on purpose)

Using the same state names as the A2A v1.0 standard now means external agents can later understand ORBIS
tasks without translation. ORBIS adds `VERIFYING` and `TIMED_OUT` as internal detail; they map to A2A
`WORKING` and `FAILED` respectively.

```mermaid
stateDiagram-v2
    [*] --> SUBMITTED
    SUBMITTED --> REJECTED: contract invalid
    SUBMITTED --> WORKING
    WORKING --> INPUT_REQUIRED: needs human approval
    INPUT_REQUIRED --> WORKING: approved
    INPUT_REQUIRED --> CANCELED: denied
    WORKING --> VERIFYING: agent claims done
    VERIFYING --> COMPLETED: verifier passes
    VERIFYING --> FAILED: verifier fails, no retries left
    VERIFYING --> WORKING: verifier fails, retry allowed
    WORKING --> FAILED: error / budget exhausted
    WORKING --> TIMED_OUT
    WORKING --> CANCELED
    WORKING --> INTERRUPTED: process crashed
    INTERRUPTED --> WORKING: orbis resume
    COMPLETED --> [*]
    FAILED --> [*]
    CANCELED --> [*]
    REJECTED --> [*]
    TIMED_OUT --> [*]
```

(`INPUT_REQUIRED` is designed now but only exercised from Milestone 3, when sensitive tools arrive.)

## 7. Key design rules

1. **Contract first.** No run starts without a validated Task Contract.
2. **Deny by default.** A tool can be called only if the contract grants the capability it needs.
3. **Untrusted in, validated out.** Model output, tool output and retrieved memory are data. They never
   change policy. Every tool input is schema-validated before execution.
4. **The agent never grades itself.** The verifier runs separately, with read-only access.
5. **Everything is an event.** Every state change, model call, tool call, denial and error is one
   structured event with a run id, step id, time, and cost. Secrets are redacted before writing.
6. **Crash-safe.** State is checkpointed after every step, so a restart shows the truth and can resume.
7. **Replaceable parts.** Models, tools, storage and verifiers sit behind small interfaces.

## 8. Proposed code layout (only what M1 needs)

```
project-orbis/
├── src/orbis/
│   ├── contract.py        # Task Contract models + validation
│   ├── runtime.py         # run loop + state machine
│   ├── policy.py          # capabilities, budgets, approvals hook
│   ├── tools/             # registry.py, workspace.py
│   ├── models/            # base.py, fake.py, openai_compat.py
│   ├── verify.py          # verifier interface + checks
│   ├── store.py           # SQLite persistence
│   ├── trace.py           # events, redaction, readable trace view
│   └── cli.py
├── tests/
├── examples/word_count/   # the Milestone 1 demo task
├── docs/
├── pyproject.toml · uv.lock · LICENSE (Apache-2.0) · README.md · .gitignore
```

This is flatter than the brief's `universe/` layout on purpose. Folders like `memory/`, `evolution/`,
`society/` get created when their milestone starts, not before.
