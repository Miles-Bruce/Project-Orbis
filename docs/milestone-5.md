# Milestone 5: a one-command demo with a live view

> Status: **built** on the branch `m5-demo` (made from `m4-agent-teams`) on 2026-12-23, using the recommended
> answer to each open decision below, and **waiting for the owner's review**. Nothing is merged into `main`
> before that. What is met and what isn't: [acceptance status](#acceptance-status-2026-12-23).

## Goal

Someone who has just installed ORBIS types one command and, within half a minute, sees what it is for: a small
team of agents doing a job, every action checked, one budget, a mistake caught by a reviewer and corrected. No
API key, no network, no cost, and no claim that isn't true.

```bash
pip install …      # as in the README
orbis demo
```

## What M5 builds

### 1. The live view

One screen that changes in place while a run works:

```text
ORBIS demo (the agents' words are pre-written)   running   9.1 s
  coordinator         waiting for reviewer                     turns   4  tokens    5,766  $0.0000
    - builder         done                                     turns   3  tokens    1,506  $0.0000
    - reviewer        review: NOT passed                       turns   3  tokens    2,237  $0.0000
    - builder         done                                     turns   3  tokens    1,536  $0.0000
    - reviewer        using read_file                          turns   1  tokens      643  $0.0000
all: turns 14/30 [##----]  tokens 11,688/200,000 [------]  $0.0000/$1.00
latest:
  builder        wrote 62 bytes to report.md
  builder        1 of 1 checks passed
  coordinator    builder succeeded, 1 file(s) copied
```

- It shows only what the trace says. It is fed by the same events that are stored, so it can't tell a nicer story
  than `orbis trace` does.
- `orbis run … --live` shows it for any run, with one agent or a team.
- Without a terminal that can redraw (a pipe, a log file, CI), or with `NO_COLOR` or `--plain` set, it prints
  plain lines instead.
- A run never depends on it. If drawing fails, the run goes on.

### 2. `orbis demo`

- Runs the team of [examples/team/](../examples/team/README.md) from files inside the installed package, so it
  works in an empty folder.
- **The agents' words are written in advance,** and the demo says so at the start and at the end. Everything else
  is real: the permission checks, the budget, the files, the checks, the traces.
- In a terminal it pauses briefly between steps so a person can follow. `--fast` leaves the pauses out.
- It ends with what happened in plain words, where the report is, and two commands to look further.
- It keeps its run in the usual state folder (`.orbis/`), so those commands work.

### 3. Proof that it works after an install

CI builds the package, installs it into a new environment, and runs `orbis demo` in an empty folder, on Linux and
Windows. An editable install, which the tests use, can't show that the demo's files are really in the package.

## Build order

| Step | What | Proves |
|---|---|---|
| 1 | The live view and `orbis run --live` | It shows what the trace says, can't be used to attack the terminal, and can't break a run |
| 2 | `orbis demo` | The demo works offline in an empty folder |
| 3 | The clean-install check in CI; docs | The exit test |

## Exit test

1. **In CI, on Linux and Windows:** from a clean environment, install the built package and run `orbis demo` in an
   empty folder, with no API key set: exit code 0 and the expected report.
2. **In CI:** the numbers in the view's last frame are the ones in the trace.
3. **By a person:** someone new understands what happened without help. *(The owner is the first tester)*

## Acceptance status (2026-12-23)

| # | Exit test | Status | Shown by |
|---|---|---|---|
| 1 | From a clean environment, the installed package runs `orbis demo` in an empty folder without an API key, on Linux and Windows | **Met** | the CI job "Clean install and demo", which runs `tests/clean_install.py` |
| 2 | The numbers in the view's last frame are the ones in the trace | **Met** | `test_the_numbers_are_the_traces_own` |
| 3 | Someone new understands it without help | **Waiting for the owner** to try it | |

Known limits: a real terminal was not part of the automated tests (they check the exact codes that are written).
If the window is made narrower while the view is on screen, old lines can stay visible above it. The final
summary is not affected.

## Threat model additions

| ID | Threat | Defence |
|---|---|---|
| T49 | **Text from a model or a tool takes over the terminal** through the live view: escape codes that move the cursor, hide a refusal or fake a "passed" | All shown text goes through the same cleaning as `orbis trace` (control characters removed, one line, cut to the width). Only the view's own code writes escape codes. State words such as "done" come from event types, never from text |
| T50 | **The demo misleads:** a viewer thinks a real model did the work | The demo says at the start, in the live view's title and at the end that the agents' words are pre-written |

## Open decisions

Each has a recommendation, used on the branch.

| # | Question | Recommendation |
|---|---|---|
| 1 | Approve this plan? | Yes |
| 2 | Draw the view with our own small code, or with a library such as `rich`? | **Our own.** A few lines at the bottom of a terminal don't need a new dependency, and a new dependency needs your yes |
| 3 | Pre-written words, or a recording of a real model? | **Pre-written for now.** A recording needs a run on a capable model, which costs money. It can replace the script later without other changes |
| 4 | An `orbis demo --real` that uses your own API key? | **Later,** after a real model has passed this job at least once. `orbis run examples/team/task.yaml …` without `--script` already does it |
| 5 | Show memory savings in the demo, as the roadmap says? | **No.** The demo's texts are far too short to save anything (small notes even take more room), so a savings figure would be either bad or staged. `orbis memory stats` and the published benchmark show real figures |
| 6 | The optional tool that runs commands in a sandbox (for example tests)? | **Not in M5.** It is a safety feature of its own, needs a container program or similar on the user's computer, and the demo doesn't need it |

## Out of scope

- A web page or graphical view.
- Watching a run from another terminal (`orbis watch`). `orbis trace` already shows what is stored so far.
