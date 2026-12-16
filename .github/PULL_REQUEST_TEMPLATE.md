## What this changes and why

<!-- One concern per pull request. Link the issue if there is one: "Fixes #123". -->

## How it was tested

<!-- The tests you added or changed, including what happens when things go wrong. -->

## Checklist

- [ ] Every commit has a `Signed-off-by:` line (`git commit -s`); see CONTRIBUTING.md
- [ ] `python -m ruff check .`, `python -m ruff format --check .`, `python -m mypy` and `python -m pytest` pass
- [ ] No test calls a paid API or needs the network
- [ ] No secrets, real keys or private data in the change (made-up values only)
- [ ] The README or `docs/` is updated if behaviour changed
- [ ] `docs/threat-model.md` is updated if this adds a tool, adapter, protocol or storage feature
- [ ] No new dependency, or it was agreed in an issue first
