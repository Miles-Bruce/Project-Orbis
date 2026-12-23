# Is the new version better, or was it lucky?

[new.yaml](new.yaml) is [old.yaml](old.yaml) with better instructions: read the table before writing the report.
[suite.yaml](suite.yaml) says on which tasks they are compared, how often, and when the new one may be called
better.

## Try it (free, offline)

From the repository's top folder:

```bash
orbis compare examples/compare/suite.yaml --old examples/compare/old.yaml --new examples/compare/new.yaml --old-scripts examples/compare/scripts/old --new-scripts examples/compare/scripts/new
```

The answers are pre-written: the old version guesses and gets one of the two tasks wrong. **This shows how a
comparison works, not that the new instructions help a real model.**

- The verdict is "better": 10 of 10 instead of 5 of 10, which luck alone does in 0.4% of cases.
- It uses 61% more tokens, because it reads the table. Set `max_token_increase` to 0.2, and the verdict becomes
  "mixed". Such a limit belongs in the file **before** the first run; changing it afterwards to get the verdict
  you want makes the comparison worthless.
- `orbis comparisons list` shows this comparison, and every other one.
- Set `runs` to 1, and ORBIS says that this can never show anything.

With real models, leave out the two script folders. ORBIS then prints the most it can cost and stops. Add `--yes` to
start it, and `--out report.json` to keep the full report.

## Let another agent suggest the change

[coach.yaml](coach.yaml) studies how the old version did on a practice task, and proposes new instructions:

```bash
orbis propose examples/compare/suite.yaml --agent examples/compare/old.yaml --by examples/compare/coach.yaml --out proposed.yaml --scripts examples/compare/scripts/propose
```

You see the difference, and `proposed.yaml` is a new file. Only the version number and the instructions can differ
from the old one. The coach never sees the two tasks of the comparison, so it can't write their answers into its
proposal. Whether the proposal is better is for `orbis compare` to say. Here too, the answers are pre-written.
