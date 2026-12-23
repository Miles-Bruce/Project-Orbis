# Progress

Where the build stands and how to continue. Updated with every working step.

| Milestone | State | Where |
|-----------|-------|-------|
| M3, memory | released in [v0.4.0](releases/v0.4.0.md) | `main` |
| M4, agent teams: [status](milestone-4.md#acceptance-status-2026-12-23) | built; [compared with one agent on a small real model](../evaluations/team/README.md) | `main` |
| M5, the demo and the live view | built, waits for the owner | branch `m5-demo` |
| Fixes from the review of 2026-12-23 | done, waits for the owner | branch `night-review` |
| M6, working with other agents, first part | built, waits for the owner | branch `m6-interop` |

What needs the owner's yes: [pending-approvals.md](pending-approvals.md).

## How to continue

1. `git fetch`, then switch to the branch in the table. Each branch is made from the one above it.
2. Run the checks in [CONTRIBUTING.md](../CONTRIBUTING.md#development-setup).
3. Changes reach `main` through a pull request, after its checks have passed.
