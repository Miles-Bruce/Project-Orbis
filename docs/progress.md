# Progress

Where the build stands and how to continue. Updated with every working step.

| Milestone | State | Where |
|-----------|-------|-------|
| M3, memory | released in [v0.4.0](releases/v0.4.0.md) | `main` |
| M4, agent teams: [status](milestone-4.md#acceptance-status-2026-12-23) | released in [v0.5.0](releases/v0.5.0.md); [compared with one agent on a small real model](../evaluations/team/README.md) | `main` |
| M5, the demo and the live view: [status](milestone-5.md#acceptance-status-2026-12-23) | released in v0.5.0 | `main` |
| Fixes from the review of 2026-12-23 | released in v0.5.0 | `main` |
| M6, working with other agents, first part: [status](milestone-6.md#status-2026-12-23) | released in v0.5.0 | `main` |
| M7, agents that get better, `orbis compare`: [status](milestone-7.md#status-2026-12-23) | released in [v0.6.0](releases/v0.6.0.md); [tested with a small real model](../evaluations/compare/README.md) | `main` |
| M7, the record of comparisons | released in v0.6.0 | `main` |
| M7, proposed instructions | released in v0.6.0 | `main` |
| M7, [skills](milestone-7-skills.md), first part | released in v0.6.0 | `main` |
| Installing with `pip`, from PyPI: [how](releasing.md) | built; waits for the first upload | v0.6.1 |
| `orbis new`, a first agent of your own | in v0.6.1 | v0.6.1 |
| M8, agents that create agents: [plan](milestone-8.md) | in v0.6.1; scripted agents only, no real model yet | v0.6.1 |
| M9, a closed box for agents' programs: [plan and status](milestone-9.md) | built, not merged; no real model yet; its Python must be published once | branch `m9-sandbox` |
| M10, a page in the browser: [plan and status](milestone-10.md) | steps 1 and 2, watching and answering, built, not merged | branches `m10-page`, `m10-answer` |

What needs the owner's yes: [pending-approvals.md](pending-approvals.md).

## How to continue

1. `git fetch`, then make a new branch from `main`.
2. Run the checks in [CONTRIBUTING.md](../CONTRIBUTING.md#development-setup).
3. Changes reach `main` through a pull request, after its checks have passed.
