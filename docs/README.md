# ORBIS planning package

**Status: plan approved by the owner on 2026-12-11** (see [decisions.md](decisions.md)). Milestone 1 is
implemented ([acceptance status](milestone-1.md#acceptance-status-2026-12-11)). Milestone 2 is built
([status](milestone-2.md); the live Claude run is deferred, D-013). Milestone 3 is built
([acceptance status](milestone-3.md#acceptance-status-2026-12-23)). A feature counts as implemented only when the code and tests that prove it exist.

To **use** ORBIS, read the [manual](guide.md). To **help**, pick one of the [first tasks](first-tasks.md). The rest is how ORBIS
is planned and built.

Read in this order:

| # | Document | What it answers |
|---|----------|-----------------|
| 0 | [vision.md](vision.md) | Where ORBIS is heading and the principles it is built on (intent, not features) |
| 1 | [architecture.md](architecture.md) | How ORBIS is shaped: the big picture, the harness layers, the agent lifecycle, how data flows |
| 2 | [memory-store.md](memory-store.md) | Design of the "tiny pieces" lossless chunk store and its semantic layer |
| 3 | [tech-stack.md](tech-stack.md) | Language and dependency choices, with trade-offs and a recommendation |
| 4 | [threat-model.md](threat-model.md) | What can go wrong, who could cause it, and how ORBIS defends against it |
| 5 | [roadmap.md](roadmap.md) | The order in which things get built, milestone by milestone |
| 6 | [milestone-1.md](milestone-1.md) | Exactly what Milestone 1 delivers, and how we prove it works |
| 7 | [milestone-2.md](milestone-2.md) | The Milestone 2 plan: second provider, MCP tools, approvals, resume, evidence bundle, useful-job exit test (built; live Claude run deferred) |
| 7b | [milestone-2-5.md](milestone-2-5.md) | ORBIS as an MCP server: other tools hand ORBIS a task through one tool (built) |
| 7c | [milestone-3.md](milestone-3.md) | The Milestone 3 plan: the memory store and its honest benchmark plan (built) |
| 7d | [milestone-4.md](milestone-4.md) | The Milestone 4 plan and status: bounded agent teams (approved and built) |
| 7e | [milestone-5.md](milestone-5.md) | The Milestone 5 plan and status: a one-command demo with a live view (approved and built) |
| 7f | [milestone-6.md](milestone-6.md) | The Milestone 6 plan: working with other agents and tools over A2A and HTTP (approved; first part built) |
| 7g | [milestone-7.md](milestone-7.md) | The Milestone 7 plan: agents that get better, with proof (approved; first step built) |
| 7h | [milestone-7-skills.md](milestone-7-skills.md) | Skills: instructions that several agents share (approved; first part built) |
| 7i | [milestone-8.md](milestone-8.md) | The Milestone 8 plan: agents that create agents (approved) |
| 7j | [milestone-9.md](milestone-9.md) | The Milestone 9 plan: running agents' programs in a closed box (approved; built, no real model yet) |
| 7k | [milestone-10.md](milestone-10.md) | The Milestone 10 plan: a page to watch and steer your agents |
| 7k | [page.md](page.md) | How to use that page |
| 7k | [sandbox.md](sandbox.md) | How to use that box, what it protects and what not |
| 7l | [milestone-11.md](milestone-11.md) | The Milestone 11 plan (accepted): agents that ask each other |
| 7m | [releasing.md](releasing.md) | How a version is published on GitHub and PyPI |
| 8 | [decisions.md](decisions.md) | What the owner decided, and when |
| 9 | [positioning.md](positioning.md) | Who ORBIS is for, how it is used, how it compares, adoption risks (reviewed; §7 partly adopted) |

Working notes: [progress.md](progress.md) (where the build stands and how to continue) and
[pending-approvals.md](pending-approvals.md) (what waits for the owner's yes).

## Conventions used in these docs

- **Decided** means the owner has approved it ([decisions.md](decisions.md)). **Proposed** means it is a
  recommendation waiting for approval.
- **M1, M2, ...** refer to milestones in [roadmap.md](roadmap.md).
- Diagrams use [Mermaid](https://mermaid.js.org/), which GitHub renders automatically.
- External standards are cited with the version that was checked and the date it was checked, because
  they change.
