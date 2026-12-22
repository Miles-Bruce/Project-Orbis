# Waiting for the owner

Things that need the owner's own yes. Nothing on this list has been done. Each item can be approved by itself.

| # | What | Recommendation |
|---|------|----------------|
| 1 | **Merge the M3 branch into `main`.** The overnight work of 2026-12-23 (the forget fixes and the M3 docs pass) is on `claude/project-thread-htwm8p`, not on `main` | Yes, after a look at the changes and a green CI run |
| 2 | **Publish v0.4.0** as a pre-release: tag the merged commit `v0.4.0` and create the GitHub release from [releases/v0.4.0.md](releases/v0.4.0.md). Before that: correct the date in the [changelog](../CHANGELOG.md) if it isn't published on 2026-12-23, and remove its "not published yet" line | Yes, after item 1 and a read of the notes. Until it is published, the links in the notes to the `v0.4.0` tag don't work |
| 3 | **Review the M4 plan**, [milestone-4.md](milestone-4.md), and its eight open decisions | Yes to all the recommendations. Only decision 8 costs something: which real model to use, and it can wait |
| 4 | **Merge M4 into `main`.** Agent teams, on the branch `m4-agent-teams` ([what is met and what isn't](milestone-4.md#acceptance-status-2026-12-23)) | Yes, after items 1 and 3, and after trying [examples/team/](../examples/team/README.md) |
| 5 | **Compare a team with one agent on a real model** (M4's last exit test). Needs an API key that costs money, or a large local model | Later. Start small: `python -m orbis.team_bench` prints the most it can cost before it does anything |
| 6 | **Review the M5 plan**, [milestone-5.md](milestone-5.md), and its six open decisions | Yes to all the recommendations. None costs anything |
| 7 | **Try `orbis demo` and merge M5 into `main`.** It is on the branch `m5-demo`, which also contains M4 | Yes, after item 4. Look at it once as if you had never seen ORBIS: is it clear what happens? |
| 8 | **Merge the review fixes into `main`** (branch `night-review`): text from a model could stop a run or break a recording | Yes, after item 7 |
| 9 | **Publish v0.4.0 with or without two of those fixes?** They repair bugs that v0.3.1 has too. The branch for item 1 doesn't have them | Include them: say yes, and I put just those two on the branch for item 1 before you publish |
| 10 | **Review the M6 plan**, [milestone-6.md](milestone-6.md), and its eight open decisions. It is the first time ORBIS would listen for other programs | Yes to all the recommendations. Nothing listens unless you set it up and start it |
| 11 | **Download the official A2A client library** into a separate environment, to test M6 with software that isn't ours | Yes, when M6 is ready to try |
| 12 | **Try the A2A server and merge M6's first part** (branch `m6-interop`): [the example](../examples/a2a-server/README.md) is offline and free | Yes, after items 8 and 10 |
