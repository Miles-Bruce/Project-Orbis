# ORBIS roadmap

> Status: **approved** 2026-12-11. Milestones are ordered by dependency, not by date. The order may change when
> evidence from earlier milestones suggests a better sequence. Last reviewed: 2026-12-23.

## Dependency map

```mermaid
flowchart LR
    M0["M0<br/>Planning +<br/>repo foundation"] --> M1["M1<br/>Single-agent<br/>secure harness"]
    M1 --> M2["M2<br/>Provider independence,<br/>MCP tools, approvals,<br/>resume, record/replay"]
    M2 --> M25["M2.5<br/>ORBIS as an<br/>MCP server"]
    M25 --> M3
    M1 --> M3["M3<br/>Tiny-pieces<br/>memory store"]
    M2 --> M4["M4<br/>Bounded<br/>multi-agent teams"]
    M3 --> M5
    M4 --> M5["M5<br/>One-command demo +<br/>live trace view"]
    M4 --> M6["M6<br/>Interop: A2A,<br/>ORBIS as MCP server,<br/>HTTP API"]
    M5 --> M7["M7+<br/>Capability evolution,<br/>registries, community"]
    M6 --> M7
```

How this maps to the [vision](vision.md)'s phases: Phase 1 = M1 and M2. Phase 2 = M4. Phase 3 = M5 and M6.
Phase 4 = M7+. The memory store (M3) is pulled earlier than the vision implies because it is a
signature feature and does not depend on multi-agent work. Who this is for and why:
[positioning.md](positioning.md).

---

## M0: Planning and repository foundation (done)

- Planning package in `docs/` (this set of documents).
- Git repository initialised; the original vision brief (a PDF) stored in `docs/` (replaced by
  [vision.md](vision.md) in D-016).
- **Exit:** owner approves the plan.

## M1: Single-agent secure harness (implemented; live Claude run deferred, D-011)

One agent, one task, one tool, persistent state, independent verification, a complete trace.
Full scope and acceptance criteria: [milestone-1.md](milestone-1.md).

## M2: Provider independence and real-world tools

- Second real model adapter from a different family (OpenAI-compatible, giving a free local option through
  Ollama). The same example task passes on both adapters, which proves the interface is provider-neutral.
- **MCP client:** tools from MCP servers (spec 2026-07-28) appear as governed ORBIS tools.
- **Interactive approvals** for sensitive tools in `supervised` mode.
- **Checkpoints and resume** for interrupted runs.
- **Record and replay:** record a live run's model responses and replay them later for free, deterministic
  reproduction (powers reproducible bug reports and the offline demo).
- A small set of additional verifiers.
- **`orbis export`:** an evidence bundle that `orbis verify-bundle` can check offline.
- **Exit:** example tasks pass on two providers; an MCP tool runs under governance; a crashed run resumes;
  a recorded run replays identically; and **one useful job** (a changelog update on a copy of a real
  repository, writes limited to `docs/`, under $0.50) passes its verifiers.
- **As built (2026-12-15):** everything above is built and tested. Example tasks pass on both provider
  families in tests (with stand-in servers); the two small local models tried live did not pass. The useful
  job passes end to end with a scripted model in CI; no real model has passed it yet. The two local models tried failed honestly (`llama3.2:3b` and `qwen3.5:2b` on the small `hello-file` task, and `qwen3.5:2b` on this job), and the Claude live run is deferred until an API key exists. See [milestone-2.md](milestone-2.md) and decisions D-013 and D-014.

Planned in detail and approved (D-010): [milestone-2.md](milestone-2.md). Following the
positioning review ([positioning.md](positioning.md) §7, decision D-009), M2 adds a **useful-job exit
test**, a fixed **build order**, and an **`orbis export` evidence bundle**.

> **Decided (D-010, O1):** "ORBIS as an MCP server" stayed in M6 until after M2. **Revisited (D-017):** its
> local `run_task_contract` part moves to M2.5, before M3.

## M2.5: ORBIS as an MCP server (built and tested, D-018)

- `orbis mcp serve`: other tools (Claude Code, IDEs, other agents) hand ORBIS a Task Contract through one
  MCP tool, `run_task_contract`, and get back the checked result. The caller is untrusted: it can pick only
  the operator's agents, and a whole-session budget stops runaway spending.
- Moved here from M6 by the owner (D-017, resolving O1). M6 keeps A2A, HTTP and `recall_memory`.
- Plan and as-built notes: [milestone-2-5.md](milestone-2-5.md), approved with three changes (D-018).

## M3: Tiny-pieces memory store (built and tested)

Design: [memory-store.md](memory-store.md). **Plan (approved, D-020):** [milestone-3.md](milestone-3.md).
It narrows the list below: keyword search instead of summaries and embeddings (those come later), no
collective scope, local or generated benchmark corpora, and the AI-judge verifier moved to M4.

- **M3a, storage layer:** content-defined chunking, SHA-256 IDs, per-scope dedup, zstd compression (with
  dictionaries), manifests, exact rebuild with hash verification, forget/garbage collection, quotas.
  **Benchmark suite** with the corpora and baselines in the design doc; published numbers only from it.
- **M3b, semantic layer:** semantic units linked by byte range, budgeted summaries, embeddings via an
  adapter, simple vector search, staleness tracking.
- **M3c, agent access:** memory tools (`memory.store`, `memory.recall`) with scope checks; recalled content
  enters context as data.
- ~~AI-judge verifier~~ (moved from M2 by D-010, then to M4 by D-020).
- **Exit:** 100% exact rebuild across all benchmark corpora; savings reported against baselines, including
  the cases where we lose; scope isolation tests pass.
- **As built (2026-12-23):** the store, owner commands, benchmark, keyword search and agent memory tools, with
  every exit test met using a scripted model. Not built: summaries and embeddings (later), automatic
  dictionary training (postponed, D-023). What isn't met is listed in the
  [acceptance status](milestone-3.md#acceptance-status-2026-12-23).

## M4: Bounded multi-agent teams (Agent Society v1)

**Plan (approved 2026-12-23) and [status](milestone-4.md#acceptance-status-2026-12-23):**
[milestone-4.md](milestone-4.md). Built. On short tasks with one small real model, a team was not
better than one agent and used 3 to 4 times the tokens ([results](../evaluations/team/README.md)). Larger tasks
were not compared.

- Agent registry with versioned genomes.
- Delegation: a coordinator issues child Task Contracts with a budget slice and depth + 1.
- Governance on spawn: max agents, max depth, duplicate and circular delegation detection, required
  justification recorded.
- Structured messages and handoffs (no free-form chat loops).
- Independent reviewer agent plus harness verifiers.
- **AI-judge verifier** (moved here by D-020): optional, labelled weaker evidence, never the only
  verifier.
- Parent/child resource accounting in the trace.
- **Exit:** a 3-agent team completes a benchmark task within budget, and adding agents is shown (by
  measurement) to help or is not done. Agent count is not a success metric.

## M5: One-command demo with live trace (the "wow" milestone)

**Plan (approved 2026-12-23) and [status](milestone-5.md#acceptance-status-2026-12-23):**
[milestone-5.md](milestone-5.md). Built.

- `orbis demo` runs a small team (for example coordinator, builder, reviewer) on a self-contained task.
- **Live terminal view:** who is doing what, tool calls, verification results, tokens and cost per agent,
  and memory store savings, updating in real time.
- Runs **offline and free by default** using recorded responses (from M2), or live with a provider the
  user configures.
- Optional: a sandboxed command-runner tool (for example, running tests) with isolation hardening.
- **Exit:** a new developer goes from `pip install` to a running demo with one command and no API key.

> **Option for the owner:** if you want a demo sooner, a *single-agent* version of the live trace view can
> be built right after M2. The full team demo needs M4, and the storage-savings panel needs M3.

## M6: Interoperability

**Plan (approved 2026-12-23) and [status](milestone-6.md#status-2026-12-23):** [milestone-6.md](milestone-6.md).
The first part is built: an A2A server for programs on the same computer. The rest is not started.

- **A2A v1.0:** generate Agent Cards from genomes; accept A2A tasks (mapped onto Task Contracts so the same
  governance applies); delegate to external A2A agents as governed, high-risk tools.
- **ORBIS as an MCP server, continued:** "recall memory", and remote access over HTTP (the local
  `run_task_contract` server comes earlier, in M2.5).
- HTTP API (FastAPI) as the transport for the above.
- **Exit:** an external A2A agent and an MCP client each complete a task through ORBIS under full
  governance and tracing.

## M7+: Capability evolution and community

**Plan (approved 2026-12-23) and [status](milestone-7.md#status-2026-12-23):** [milestone-7.md](milestone-7.md).
Its first step, `orbis compare`, is built.

- Benchmark-driven harness experiments: old versus new harness on the same scenarios; promote only on
  measured improvement without regressions in quality, cost, safety, or latency.
- Skill, tool, and workflow registries with versioning and provenance.
- Opt-in collective memory with review.
- Contribution workflows, code of conduct, release signing.
- Dashboard (TypeScript) only if the terminal view proves insufficient.
- Distributed execution and PostgreSQL only when real use demands them.

## M8: Agent Genesis

**Plan (approved 2026-12-24):** [milestone-8.md](milestone-8.md). A planner agent splits a large task, creates
the specialist each piece needs, and lets them work at the same time within one budget.

## M9: running code safely

**Plan (approved 2026-12-24):** [milestone-9.md](milestone-9.md). An agent runs its Python program in a closed box, and
ORBIS checks what the program really prints. How to use it: [sandbox.md](sandbox.md).

## M10: a page to watch and steer your agents

**Plan (chosen 2026-12-24):** [milestone-10.md](milestone-10.md). `orbis open` shows your agents at work in
the browser, on your computer only, and lets you answer their questions.

## M11: agents that ask each other

**Plan (accepted 2026-12-25):** [milestone-11.md](milestone-11.md). In a created team, an agent can ask the one whose
work it builds on. Off by default until a real model has shown that it helps.

## Standing rules for every milestone

- Tests for success paths **and** failure paths; CI green before merging.
- Docs updated in the same change as the behaviour.
- The threat model is reviewed whenever a tool, adapter, protocol, or storage feature is added.
- No claim that something works unless it is built and tested.
