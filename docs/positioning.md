# ORBIS positioning: who it is for, and why they would choose it

> Status: **reviewed 2026-12-12.** §7 items 1 to 3 were adopted for Milestone 2 ([decisions.md](decisions.md), D-009);
> §7 item 4 (moving "ORBIS as an MCP server" earlier) is **waiting for the owner's decision**.
> Written 2026-12-11, after Milestone 1 was built. Competitor facts were checked on 2026-12-10 and 2026-12-11 (sources at the end).
> Comparison articles go out of date fast, so check them again before quoting them publicly.

## 1. What we are building, in one sentence

**ORBIS is an open-source, provider-neutral harness that lets you give real work to AI agents and show
afterwards, with a tamper-evident record, what they were allowed to do, what they actually did, and whether
the result really passed.**

The long-term "agent universe" (teams, shared memory, evolution) is built on top of that promise. If
the harness itself isn't trustworthy, nothing built on top of it will be.

### Plain-language version

Most agent tools help you build an agent quickly. ORBIS is for the moment just after that, when you want
to **let it loose on something that matters**. You need to know it can't step outside its folder, can't
overspend, and can't just claim it finished. You also need a record where any quiet edit would show up.

## 2. Who we are building for (ranked)

| Rank | Who | What they want | Concrete example |
|---|---|---|---|
| 1 | **Careful solo developers and small teams** who want agents to do real work but don't trust them yet | Hard limits they can read, and a clear "it passed / it didn't" | A developer lets an agent update the changelog every night. The agent can write only in `docs/`, has a $0.50 cap, and the run only counts if a verifier confirms the file is well formed. |
| 2 | **People who have to show evidence to someone else**: consultants, small regulated companies, open-source maintainers | A shareable record of exactly what the agent did and what it was allowed to do | A fintech startup gives its auditor the task contract, the policy, the trace and the final hash for each agent run. |
| 3 | **Researchers, educators and evaluators** comparing models and agent designs | The same task, guardrails and checks on every model, with repeatable runs | A student runs 20 tasks on Claude and on a free local model under identical limits, then compares success rate and cost per task. |
| 4 | **Agent builders who want to run someone else's agent or tool safely** *(planned, needs M2 MCP and M6 A2A)* | A governed sandbox around outside tools and agents | A team plugs a third-party MCP server into ORBIS so its write tools need human approval, and every call ends up in the trace. |
| 5 | **Learners** who want to understand how an agent harness works | A small, readable, well-tested codebase | Someone reads `harness.py` and the threat model to learn how permission checks and verification fit together. |

**Not our users yet:** large enterprises that need single sign-on, multi-tenant hosting, or vendor
support. Also people who want a no-code chat product, and anyone who needs production reliability today.
ORBIS is pre-alpha.

## 3. How it would be used (end to end)

Each scenario is marked **works today**, **M2**, or **later**.

### A. Prove a single job was done right — *works today*
1. Write `task.yaml` with the objective, allowed tools (`read_file`, `write_file`), limits, and verifiers
   (for example `file_contains`).
2. Write `agent.yaml` with the model and effort.
3. Run `orbis validate task.yaml agent.yaml`, then `orbis run task.yaml --agent agent.yaml`.
4. `orbis trace <id>` shows every step, `orbis trace <id> --verify` checks that the stored log hasn't been
   altered (tamper-evident, not tamper-proof: see the README), and the run only says `succeeded` if the
   verifiers passed.

### B. Use ORBIS inside your own Python program or CI job — *works today, with limits*
```python
import orbis

with orbis.Harness.from_default_config() as h:
    result = h.run(orbis.load_task("t.yaml"), orbis.load_genome("a.yaml"))
if result.status != "succeeded":
    raise SystemExit(1)  # fail the build
```
Today's only tools are the two file tools, and inputs are given inline in the task, so the useful jobs are
small text jobs (draft a release note from given notes, turn a list into a structured file). Real
repositories need MCP tools (M2) and sandboxed commands (later).

### C. Compare models fairly and reproduce bugs for free — *M2*
Run the same contract on Claude and on a local model through the OpenAI-compatible adapter. Record a live
run once and replay it offline as often as needed. Attach the recording to a bug report so anyone can
reproduce it at zero cost.

### D. Put outside tools on a leash — *M2*
Connect an MCP server, for example a GitHub or filesystem server. Its read tools run automatically, its
write tools pause for your approval (`supervised` mode), and everything shows up in the trace.

### E. Let other agents call ORBIS, and let ORBIS teams delegate — *later (M4 to M6)*
Claude Code, an IDE, or an A2A agent sends ORBIS a task contract. ORBIS runs it under its own governance,
possibly with a small team, and returns the result plus the evidence.

## 4. Why pick ORBIS over the alternatives (an honest comparison)

The field is crowded and most alternatives are **much more mature** than ORBIS. Our honest bet is a
narrower one: safety, verification and evidence are the *core product*, they are on by default, and the
code is small enough to read and audit.

| Alternative | What it is best at | Where ORBIS differs | Pick it instead if… |
|---|---|---|---|
| **LangGraph / LangChain** (MIT) | Flexible graphs, big ecosystem, LangSmith tracing and evals | ORBIS uses declarative contracts and verifier-gated completion, keeps its trace locally and tamper-evident, and needs no hosted service | You need complex custom workflows or integrations today |
| **CrewAI** (MIT) | Fast role-based multi-agent prototypes | ORBIS enforces permissions and budgets in code, and the agent can't mark its own work as done | You want a team demo quickly |
| **OpenAI Agents SDK** (MIT) | Simple agents, handoffs, guardrails, built-in tracing | ORBIS is provider-neutral at the core (the OpenAI SDK reaches other models through LiteLLM) and keeps run state on disk | You're mostly on OpenAI models |
| **Claude Agent SDK** | Claude Code's powerful loop as a library: tools, permission modes, a spend cap | ORBIS is designed for any model (today: Claude only; a second provider family arrives in M2), runs only the tools a contract grants (deny by default), and verifies results independently | You want Claude's strongest coding agent and accept Claude-first |
| **Google ADK** (Apache-2.0) | Sessions, checkpoints, Google Cloud integration, A2A | ORBIS is local-first and cloud-neutral | You build on Google Cloud |
| **Microsoft Agent Framework** (MIT) | Many providers, OpenTelemetry, checkpointed workflows, Azure guardrails | ORBIS is smaller and puts verification and evidence at the centre | You're in the Microsoft or Azure ecosystem |
| **Microsoft Agent Governance Toolkit** (MIT) | Policy engine (YAML, OPA, Cedar), agent identity, kill switch; plugs into the frameworks above | It is the **closest competitor to ORBIS's safety story**, and it adds governance *on top of* other frameworks. ORBIS bundles harness, verifiers and evidence into one small package | You already have agents in another framework and only need a policy layer |
| **Mem0, Letta, Zep, cognee** (memory) | Extracting facts, graphs and vectors from conversations | ORBIS's planned memory keeps the **exact original bytes**, so anything can be rebuilt and checked by hash, with summaries pointing back to the source. *Not built yet* | You need agent memory now |
| **OpenHands and other coding agents** | Autonomous coding in a sandbox | ORBIS isn't a coding agent. It's a harness that could later *run* agents like these under governance | You want an agent that writes code today |

**The real reasons to choose ORBIS (today):**
1. **Least privilege enforced in code.** A tool runs only if the agent file, the task *and* your policy
   all allow it. Unknown fields in a file are errors, so a typo can't switch off a safety setting.
2. **The agent can't mark itself done.** Only harness verifiers decide `succeeded`, and the agent never sees them.
3. **A tamper-evident trace you own.** Hash-chained events in a local database, secrets redacted.
   (Tamper-*evident*, not tamper-*proof*. The README says so.)
4. **Spending caps.** Limits on estimated cost, tokens, turns, tools and time. A model with an unknown price
   is refused, not treated as free. Today the cost cap is checked after each model reply, so one reply can
   overshoot it; M2 makes the cap hold *before* each call (see [milestone-2.md](milestone-2.md)).
5. **Portable, checkable agent and task files.** YAML files with JSON Schemas (`orbis schema`).
6. **Free, deterministic offline runs** through the scripted adapter, which makes the safety tests cheap and repeatable.

**Planned reasons, not true yet:** a choice of providers in practice (only Claude plus the scripted
adapter today, so the interface is designed to be provider-neutral but proven with one real provider),
governed MCP tools, approvals, resume, record and replay, "tiny pieces" exact memory, teams, and A2A
interoperability.

Each of these features exists somewhere else on its own. Claude's SDK has spend caps, Microsoft's toolkit
has a policy engine, and several frameworks have checkpoints. Our bet is that **all of them on by default,
in one small readable package, centred on proof** is worth something. We should test that bet with real
users, not just assume it.

## 5. What is *not* a reason to use ORBIS

- **More agents.** Agent count isn't a success metric.
- **Smarter agents.** The model does the thinking. ORBIS makes the work safer and checkable, not more intelligent.
- **Speed of building a demo.** Other frameworks are faster for prototypes.
- **Number of integrations.** Today it has two file tools.
- **Production readiness.** It's pre-alpha, hasn't had a security review, and has no users yet.
- **A new compression algorithm.** The memory design reuses well-known chunking and dedup methods. What's new is how they're combined for agents, not the algorithm.

## 6. Biggest risks to adoption

| Risk | Why it matters | What to do |
|---|---|---|
| **Big-vendor gravity and switching cost** | People already use LangGraph or vendor SDKs and won't rewrite their agents | Don't ask them to switch. Make ORBIS callable *from* their tools (ORBIS as an MCP server) and able to run *their* tools (MCP client) |
| **The policy-layer competitor** | Microsoft's toolkit already adds governance to existing frameworks | Compete on verification, evidence bundles and simplicity, not on policy-engine features |
| **Writing verifiers is work** | Verification only helps when the result can be checked | Ship a verifier library, explain clearly in docs when a task *can't* be verified, and label any AI-judge verifier as weaker evidence |
| **Not useful enough yet** | Two file tools can't do real jobs | Make "one genuinely useful governed task" the M2 exit test |
| **Trust claims without a review** | A security project that over-claims loses credibility for good | Keep claims tied to tests, publish the threat model, ask for an outside review before calling anything "secure" |
| **One maintainer** | The project stalls if the owner is busy | Clear docs, small modules, contributor guide (done), good-first-issue list |
| **Spec churn** | MCP and A2A change every few months | Use the official SDKs, pin versions, re-check specs at each milestone |
| **Name and trademark not checked** | A forced rename later is costly | Check "ORBIS" in software trademark registries before going public |

## 7. What this means for Milestone 2 (proposed changes)

The current M2 list is good. This review suggests **one new exit criterion, two small additions, and a
clear order** so M2 delivers usefulness and the evidence story, not just features.

1. **New M2 exit test: one genuinely useful governed job, end to end.** *(Adopted, D-009.)* For example: "update
   `docs/CHANGELOG.md` in a real folder from the git log". Read tools come from an MCP server, writing is
   allowed only in `docs/`, the run stays under $0.50, and a verifier checks the result.
2. **Order inside M2:** *(Adopted, D-009.)*
   1. OpenAI-compatible adapter. It's cheap, makes the provider-neutral claim true, and adds a free local option.
   2. Record and replay. It gives free demos and reproducible bug reports, and it's central to the evidence pitch.
   3. MCP client with governance and interactive approvals. This is what makes ORBIS useful.
   4. Resume for interrupted runs.
   5. More verifiers, including a JSON Schema verifier. An optional AI-judge verifier would be labelled "weaker evidence".
3. **Add an evidence bundle** (`orbis export <run-id>`) *(adopted, D-009)*: one file with the contract, agent file, policy,
   trace, verifier results and final hash, ready to hand to a reviewer. It's small, and it directly serves ranked users 1 to 3.
4. **Consider moving "ORBIS as an MCP server" from M6 into late M2 or M3.** A single `run_task_contract`
   tool would let Claude Code, IDEs and other agents use ORBIS without switching frameworks. That is the
   cheapest way to lower switching cost. *This is an owner decision, still open*, because it changes the
   roadmap order. Until decided, it stays in M6.
5. **Keep the memory store at M3.** It's the signature feature, but it only matters once ORBIS is
   doing real jobs worth remembering.

## Sources (checked 2026-12-10 to 2026-12-11)

- [LangChain: The best AI agent frameworks in 2026](https://www.langchain.com/resources/ai-agent-frameworks) (June 2026; a vendor page)
- [Composio: Claude Agent SDK vs OpenAI Agents SDK vs Google ADK](https://composio.dev/content/claude-agents-sdk-vs-openai-agents-sdk-vs-google-adk) (April 2026; a vendor comparison)
- [Microsoft: Introducing the Agent Governance Toolkit](https://opensource.microsoft.com/blog/2026/04/02/introducing-the-agent-governance-toolkit-open-source-runtime-security-for-ai-agents/) (April 2026)
- [cognee: Open-source memory frameworks for LLM agents](https://www.cognee.ai/blog/guides/open-source-memory-frameworks-llm-agents) (updated September 2026; written by a vendor)
- [OpenHands review 2026](https://dev.to/pickuma/openhands-review-the-open-source-autonomous-coding-agent-in-2026-5gcj)
- [MCP 2026-07-28 release](https://blog.modelcontextprotocol.io/posts/2026-07-28/) · [A2A v1.0 guide](https://aaif.io/blog/a2a-v1-0-a-builder-s-guide-part-1-discovery-tasks-and-clients)
