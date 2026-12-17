# The ORBIS vision

This is where ORBIS is heading and the principles it is built on. It describes **intent, not features**:
what is built today is in the [README](../README.md), and the order of work is in the
[roadmap](roadmap.md). Nothing here counts as implemented until the code and tests that prove it exist.

## The central idea

> Humans provide intent. Agents create capabilities. The harness ensures reliable execution. The
> ecosystem evolves.

ORBIS aims to become an open-source environment where people state a goal and AI agents plan the work,
create specialised helper agents when that is genuinely useful, collaborate, delegate parts of the job, use
tools, keep what they learn, and get better over time.

That is broader than a chatbot, a single-purpose automation bot or a fixed multi-agent framework. ORBIS is
meant to be the infrastructure and shared environment in which many kinds of agents and capabilities can
work together.

**An example of the target experience** (not something ORBIS does today): someone asks ORBIS to help build
a web application. A coordinating agent turns the goal into a plan and hands parts of it to specialists for
research, architecture, frontend, backend, database, security and testing. A specialist that hits a gap
can ask for a narrowly scoped helper. The agents share the project context they need, review one another's
work, and submit the result for independent verification.

## Principles

- **Open and extensible:** anyone can add agents, tools, skills, workflows, model providers and
  integrations.
- **Provider-agnostic:** the core is not tied to one model company. Adapters keep provider-specific code
  apart.
- **Harness before multiplication:** a reliable environment for one agent matters more than many agents.
- **Bounded autonomy:** agents work within explicit permissions, budgets, timeouts and stop conditions.
- **Verification before completion:** an agent saying it is finished is not proof that it is.
- **Observable by default:** decisions, tool calls, state changes, errors, costs and outcomes can be
  traced.
- **Reusable learning:** keep evaluated skills, workflows and lessons, rather than assuming the model
  itself gets retrained.
- **Privacy by design:** private data never silently becomes shared memory.
- **Incremental engineering:** build and test a small working system before expanding it.
- **Reproducibility:** tasks, settings, versions and traces make failures understandable and runs
  repeatable where practical.

## What ORBIS is, and is not

| ORBIS is meant to be | ORBIS is not meant to be |
|---|---|
| An extensible runtime and ecosystem for autonomous agents | Just another chat interface |
| A place for agents to collaborate and delegate | An unlimited agent-spawning loop |
| A framework for tools, skills, workflows and memory | A collection of hard-coded demo bots |
| A governed environment with verification | A system that trusts every agent output |
| A community-oriented open-source foundation | A closed product tied to one model provider |
| A system that improves through evaluated results | A system that treats every output as truth |

## Key terms

| Term | Meaning in ORBIS |
|---|---|
| Agent | A worker that reasons and acts within a defined scope, using only the tools it is allowed |
| Model | The language model an agent uses: a replaceable part, not the whole system |
| Harness | Everything around an agent: its task, context, tools, permissions, limits, lifecycle, checks and stop rules |
| Tool | A validated interface for one action, with a schema, permissions, a timeout and a log |
| Skill | Reusable instructions or know-how for a kind of work; not necessarily an agent |
| Workflow | A sequence or graph of steps, possibly with several agents, approvals and checks |
| Agent Genome | A portable, versioned file describing an agent: purpose, model, tools, memory scope, autonomy, limits |
| Task Contract | A structured description of a task: objective, deliverables, constraints, limits and how success is checked |
| Verification | Independent evidence that the acceptance criteria were met |
| Trace | A structured record of everything that happened during a run |

## Five long-term systems

1. **Agent Genesis:** defining, creating, registering, versioning and retiring agents. A new agent needs a
   real capability gap and stays within resource limits.
2. **Collective Memory:** context and experience kept at separate scopes (private, project, opt-in
   collective), with provenance, access control, retention rules and a way to correct or remove bad
   information.
3. **Agent Society:** discovery, messaging, delegation, hand-offs and shared task state, through
   structured contracts and events rather than open-ended chat between agents.
4. **Governance:** permissions, approvals, autonomy modes, budgets, sandbox boundaries, audit logs and an
   emergency stop, enforced by code, not by prompt wording.
5. **Capability Evolution:** learning from outcomes and proposing better skills, workflows and harness
   behaviour, adopted only when benchmarks show a measurable benefit.

## The harness comes first

A capable model alone does not make a dependable agent. The harness decides what an agent knows, what it
can and may do, how it recovers from failure, and how success is checked. It has seven layers:

| Layer | What it covers |
|---|---|
| 1. Execution environment | An isolated workspace and the processes that run in it |
| 2. Tool interface | Tool registry, schemas, validation, permissions, timeouts, error handling, logs |
| 3. Context management | The task, the agent's identity, project state, relevant documents, policies, token budget |
| 4. Lifecycle and orchestration | Creating, running, waiting, finishing, failing, cancelling, delegating, checkpoints, recovery |
| 5. Observability | Structured events, tool calls, decisions, errors, time, tokens and cost |
| 6. Verification | Independent checks: tests, schema checks, output inspection, policy checks, acceptance criteria |
| 7. Governance | Access control, approval gates, autonomy modes, resource limits, auditability, safe shutdown |

Two loops run around every task. **Before** it, the agent gets a clear task, the relevant context, its
tools and permissions, acceptance criteria, a budget and stop conditions. **After** it, results are
verified, the trace is kept, failures are classified, and retries happen only within set limits.

When traces show a recurring problem, ORBIS may one day propose a change to its own harness, test it
against the old one on the same benchmarks, and adopt it only if the evidence supports it. **The harness
must never silently rewrite its own safety boundaries** or put untested changes into use.

## Growing safely

Agents creating agents must never mean multiplying without limits:

- create a helper only when a distinct capability, workload or independent review justifies it, and
  prefer an existing agent, skill, tool or workflow;
- cap the number of agents, the delegation depth, iterations, run time and cost;
- give every child task a parent, a purpose, a deliverable and a deadline;
- detect duplicate work, circular delegation, repeated failures and idle agents, and clean them up;
- record why each agent was created and whether it added measurable value.

A few well-coordinated agents should beat many uncoordinated ones. Agent count is not a measure of success.

## Memory and learning

| Scope | What belongs there | Default rule |
|---|---|---|
| Private | Personal preferences, private files, individual work | Private to its owner; never shared by default |
| Project | Architecture, decisions, task history, conventions | Only for authorised project participants |
| Collective | Reusable public skills, workflows, patterns, lessons | Opt-in, reviewed, versioned, with recorded sources |

ORBIS learns from successful and failed traces, proven tool use and workflows, reusable skills and agent
definitions, and benchmark results. It does **not** treat an agent's statement as verified knowledge, copy
private data into collective memory without consent, assume it can retrain models, promote unreviewed
instructions (which could carry prompt injection), or keep trusting outdated skills.

## Autonomy modes

Technical security boundaries apply in every mode.

| Mode | Behaviour |
|---|---|
| Supervised | The agent does permitted low-risk work; sensitive actions need a person's approval |
| Bounded autonomous | The agent completes defined tasks on its own, within strict capabilities, budgets, sandbox and verification rules |
| Research | The agent runs isolated experiments and compares alternatives, with no uncontrolled effect on anything real |

Sensitive actions that need stronger controls include touching credentials or private data; sending,
publishing, buying or changing accounts; deployments and destructive changes; installing or running
untrusted code, widening network access or changing permissions; and creating many agents or spending
significant money.

## How progress is measured

ORBIS should become more useful and dependable, not just bigger. A change is judged on several measures
together, never on one: task success, output quality, reliability (failures, retries, recovery,
reproducibility), cost per successful task, speed, safety (violations blocked, secrets kept, no escapes),
whether extra agents are worth their cost, and whether anything that used to work got worse.

## The path

The long-term work is planned in four broad phases:

1. **A reliable single-agent foundation:** one agent, a task contract, a model adapter, safe tools,
   persistent state, a readable trace, independent verification, limits and cancellation.
2. **Multi-agent coordination:** an agent registry, bounded creation and delegation, structured messages
   and hand-offs, shared context with scoped access, parent and child tasks.
3. **Reusable capabilities:** registries for skills, tools and workflows, discovery and reuse, versioning,
   provenance, community contributions, and a dashboard.
4. **Evolution and a broader ecosystem:** benchmark-driven harness experiments, opt-in collective memory,
   more domains, and distributed execution only where real use justifies it.

These phases set a direction, not deadlines or promises. The order changes when evidence suggests a better
one. How they map to concrete milestones, and what is built so far, is in the [roadmap](roadmap.md).
