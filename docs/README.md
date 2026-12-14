# ORBIS planning package

**Status: plan approved by the owner on 2026-12-11** (see [decisions.md](decisions.md)). Milestone 1 is
implemented ([acceptance status](milestone-1.md#acceptance-status-2026-12-11)). Milestone 2 is built
([status](milestone-2.md); the live Claude run is deferred, D-013). A feature counts as implemented only when the code and tests that prove it exist.

The folder [alt-plan-from-project-thread/](alt-plan-from-project-thread/) holds an alternative plan written
in another session. It is kept for reference only and is not the plan of record.

Read in this order:

| # | Document | What it answers |
|---|----------|-----------------|
| 0 | [Project_ORBIS_Master_Context_for_Claude_Code.pdf](Project_ORBIS_Master_Context_for_Claude_Code.pdf) | The owner's vision and principles (source of truth for intent) |
| 1 | [architecture.md](architecture.md) | How ORBIS is shaped: the big picture, the harness layers, the agent lifecycle, how data flows |
| 2 | [memory-store.md](memory-store.md) | Design of the "tiny pieces" lossless chunk store and its semantic layer |
| 3 | [tech-stack.md](tech-stack.md) | Language and dependency choices, with trade-offs and a recommendation |
| 4 | [threat-model.md](threat-model.md) | What can go wrong, who could cause it, and how ORBIS defends against it |
| 5 | [roadmap.md](roadmap.md) | The order in which things get built, milestone by milestone |
| 6 | [milestone-1.md](milestone-1.md) | Exactly what Milestone 1 delivers, and how we prove it works |
| 7 | [milestone-2.md](milestone-2.md) | The Milestone 2 plan: second provider, MCP tools, approvals, resume, evidence bundle, useful-job exit test (built; live Claude run deferred) |
| 8 | [decisions.md](decisions.md) | What the owner decided, and when |
| 9 | [positioning.md](positioning.md) | Who ORBIS is for, how it is used, how it compares, adoption risks (reviewed; §7 partly adopted) |

## Conventions used in these docs

- **Decided** means the owner has approved it ([decisions.md](decisions.md)). **Proposed** means it is a
  recommendation waiting for approval.
- **M1, M2, ...** refer to milestones in [roadmap.md](roadmap.md).
- Diagrams use [Mermaid](https://mermaid.js.org/), which GitHub renders automatically.
- External standards are cited with the version that was checked and the date it was checked, because
  they change.
