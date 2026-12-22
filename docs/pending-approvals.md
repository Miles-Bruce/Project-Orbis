# Waiting for the owner

Things that need the owner's own yes. Nothing on this list has been done. Newest needs first.

| # | What | Recommendation |
|---|------|----------------|
| 1 | **Merge the M3 branch into `main`.** The overnight work of 2026-12-23 (the forget fixes and the M3 docs pass) is on `claude/project-thread-htwm8p`, not on `main` | Yes, after a look at the changes and a green CI run |
| 2 | **Publish v0.4.0** as a pre-release: tag the merged commit `v0.4.0` and create the GitHub release from [releases/v0.4.0.md](releases/v0.4.0.md). Before that: correct the date in the [changelog](../CHANGELOG.md) if it isn't published on 2026-12-23, and remove its "not published yet" line | Yes, after item 1 and a read of the notes. Until it is published, the links in the notes to the `v0.4.0` tag don't work |
| 3 | **Review the M4 plan**, [milestone-4.md](milestone-4.md), and its eight open decisions | Yes to all the recommendations. Only decision 8 costs something: which real model to use, and it can wait |
