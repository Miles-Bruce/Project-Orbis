# Waiting for the owner

Things that need the owner's own yes go here, each with a recommendation. Nothing on this list is done before
that. Already approved: [D-024 to D-032](decisions.md).

| # | Question | Recommendation |
|---|---|---|
| 1 | Publish v0.6.1, the first version on PyPI ([steps](releasing.md))? The owner registers ORBIS there once and presses the button | **Yes.** Trying ORBIS then takes two commands. A name and a version on PyPI can't be reused later |
| 2 | Merge Milestone 9 after v0.6.1, and then publish the box's Python: on GitHub, Actions, "Python for the sandbox", "Run workflow"? | **Yes.** Until then, `orbis sandbox install` finds nothing to download. The workflow builds the file, checks its fingerprint and runs the hostile programs before it publishes |
| 4 | Add Playwright, a tool that drives a real browser, for the tests of [the page](milestone-10.md) on GitHub's computers? People who install ORBIS don't get it | **Yes.** Without it, nobody notices when a change breaks the page or its defence against hostile text |
