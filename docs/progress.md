# Progress

Where the build stands and how to continue. Updated with every working step.

## Overnight build, 2026-12-23

| # | Item | State | Where |
|---|------|-------|-------|
| 1 | Two fixes to `orbis memory forget` | done | branch `claude/project-thread-htwm8p` |
| 2 | Finish M3 (step 6, docs): [acceptance status](milestone-3.md#acceptance-status-2026-12-23) | done | same branch |
| 3 | Prepare v0.4.0 (no tag, not published): [notes](releases/v0.4.0.md) | done; publishing waits for the owner | same branch |
| 4 | Plan M4: [milestone-4.md](milestone-4.md) | done; waits for the owner's review | same branch |
| 5 | Build M4 with scripted models: steps 0 to 4 of 5 done (settings and rules; the `delegate` tool; record, replay, resume; the reviewer; the tree view and the example). Next: step 5, the comparison and the docs | in progress | branch `m4-agent-teams`, made from the branch above |
| 6 | Plan M5, build the parts that need no approval | not started | branch `m5-demo`, made from `m4-agent-teams` |

What needs the owner's yes: [pending-approvals.md](pending-approvals.md).

## How to continue

1. `git fetch`, then switch to the branch in the table.
2. Run the checks in [CONTRIBUTING.md](../CONTRIBUTING.md#development-setup).
3. Take the first item that isn't done.
