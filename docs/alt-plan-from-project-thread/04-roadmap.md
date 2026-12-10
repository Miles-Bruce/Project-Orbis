# 04 — Phased Roadmap

Directional, not deadlines. Each milestone must be **reliable and tested** before the next starts.
Order can change when evidence says so.

```mermaid
flowchart LR
    P0[Phase 0<br/>Plan + repo setup] --> M1[M1<br/>Single-agent<br/>secure harness]
    M1 --> M2[M2<br/>Tiny-pieces<br/>memory store]
    M1 --> M3[M3<br/>MCP tools +<br/>approvals]
    M2 --> M4
    M3 --> M4[M4<br/>Bounded multi-agent<br/>+ Agent Genome]
    M4 --> M5[M5<br/>A2A gateway<br/>external agents]
    M4 --> M6[M6<br/>Skills registry +<br/>collective memory]
    M5 --> M7
    M6 --> M7[M7<br/>Capability evolution<br/>benchmarks + promotion]
    M7 --> D[Dashboard, federation,<br/>more domains when justified]
```

## Phase 0 — Plan and repository setup *(now)*
- This planning package (done once approved).
- `git init`, Apache-2.0 LICENSE, README with honest status, `.gitignore`, `.env.example`.
- Private GitHub repo `project-orbis`, CI skeleton. **Needs owner approval.**

## Phase 1 — Reliable single-agent foundation
**M1: Universal Agent Harness, one agent.** See [05-milestone-1.md](05-milestone-1.md).
Exit: all M1 acceptance criteria pass on Linux and Windows CI.

## Phase 2 — Memory, tools, and multi-agent coordination
**M2: Tiny-pieces memory (standalone library first).** See [07-tiny-pieces-memory.md](07-tiny-pieces-memory.md).
Exact rebuild proven by tests, honest benchmark report published, then wired into the harness context layer
with private/project scopes. Can run in parallel with M3 because it has no dependency on it.

**M3: Tool interoperability and approvals.**
ORBIS as an **MCP client** (consume external tools through the policy engine). Human approval flow
(`INPUT_REQUIRED`). Second and third model adapters. First sandboxed code-running tool (container,
no network) so coding tasks become possible.

**M4: Bounded multi-agent.**
Versioned **Agent Genome** files, agent registry, delegation with parent/child contracts, max agents /
depth / per-tree budget, cycle and duplicate detection, independent reviewer agent, Postgres if concurrency
demands it.

## Phase 3 — Reusable capabilities and society
**M5: A2A gateway.** Publish ORBIS agents as A2A v1.0 Agent Cards; call allow-listed external agents as
if they were local agents, under the same governance. ORBIS as an **MCP server** too.

**M6: Skills/tool/workflow registry + opt-in collective memory** with provenance, review, versioning,
retirement. Dashboard (FastAPI + Next.js) for runs, traces, costs, approvals.

## Phase 4 — Evolution and ecosystem
**M7: Capability evolution.** Failure classification from traces, A/B harness experiments on a fixed
benchmark suite, promotion only with multi-metric evidence and human approval. Never touches safety policy.
Then: new domains, distributed execution and federation only when real use demands it.

## How we measure progress (from the brief)
Task success rate, output quality, reliability (failures, recoveries), cost per successful task, latency,
safety (blocked actions, zero secret leaks), coordination overhead, and regressions. Agent count is
**not** a success metric.
