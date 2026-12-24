# Milestone 7: agents that get better, with proof

> Status: **the owner approved the plan on 2026-12-23** ([D-026](decisions.md)). All steps are built, and
> [tested with a small real model](../evaluations/compare/README.md).

## Goal

You change an agent, or later an agent proposes a change, and ORBIS answers one question honestly: **is the new
version better, or does it only look better?** Nothing replaces your agent by itself. You decide, with the
evidence in front of you.

## Why comparing comes first

A model gives different answers each time. An agent that passes 3 of 5 tries can pass 5 of 5 the next time without
any change. Whoever tries ten small changes and keeps the one with the best score mostly keeps the luckiest one.
So the measuring has to be sound before anything may propose changes.

## What M7 builds

1. **`orbis compare`:** the old and the new version of an agent do the same tasks, several times each, under your
   policy. A fixed rule, written down before the runs, gives the verdict.
2. **A record of versions:** which version of an agent was compared with which, on what, with what result, and
   who accepted it. With a warning when the same tasks are used again and again until something wins.
3. **Proposed changes:** an agent reads the failed runs and proposes new instructions for another agent. The
   proposal is a file. It is compared like any other change, on tasks its author has not seen.
4. **[Skills](milestone-7-skills.md):** reusable instructions with a version and a known origin, compared in the same way.

## The rule for "better"

| Verdict | When |
|---|---|
| **better** | It passed more often, by more than luck explains (chance under 5%), **and** on no task less often, **and** without using many more tokens than the suite allows, **and** without trying more forbidden things |
| **mixed** | It passed more often by more than luck explains, but broke one of the other conditions |
| **cheaper** | Both passed every run, and the new one used at least 10% fewer tokens, by more than luck explains |
| **worse** | It passed less often, by more than luck explains |
| **no difference shown** | Everything else. That doesn't mean they are equal |
| **incomplete** | A run ended for a reason that says nothing about the agent: the model's server failed, or a person stopped it |

"More than luck explains" is an exact calculation, not an estimate: if the two versions were equally good, how
often would dealing out the same passes and failures at random give a result at least this good? It is worked out
within each task and then combined, so an easy task and a hard one don't blur together.

**This needs many runs.** How often the rule notices a real improvement, calculated for one task (runs of several
tasks add up):

| Passing really went from | 5 runs each | 10 each | 20 each | 30 each |
|---|---|---|---|---|
| 60% to 90% | 5% | 29% | 62% | 80% |
| 30% to 90% | 37% | 82% | 99% | 100% |

**Trying again raises the bar.** The 5% is shared by all tries against the same old version on the same tasks: on the
second try luck may have 2.5%, on the fifth 1%. Otherwise, whoever tries twenty changes finds a "better" one by luck.
A comparison that is stopped halfway is a try too.

So a small improvement needs many runs or many tasks. `orbis compare` says beforehand when a suite is too small to
ever show "better", and otherwise how much better a new version has to be to be noticed in 4 of 5 comparisons.

## What an improvement can never do

- Change the policy, a task, a check, a price or a limit. A comparison only reads files.
- Replace the old agent. The result is a report.
- Gain powers without anyone noticing. If the new version may use more tools, more memory, more autonomy or higher
  limits, or uses another model, the report says so first.
- Learn from an earlier run of the same comparison. Agents with memory are refused.
- Get a sensitive tool call approved. Nobody is asked during a comparison, so such calls are refused.

## Build order

| Step | What | Now? |
|---|---|---|
| 0 | The suite file, `orbis compare`, the rule and the report; tested offline | Built |
| 1 | A real comparison on a small local model, with expectations written down first | [Done](../evaluations/compare/README.md) |
| 2 | The record of versions | Built |
| 3 | Tasks kept apart (*held out*), and an agent that proposes instructions | Built, tested offline |
| 4 | Skills | [First part built](milestone-7-skills.md), tested offline |

## Exit test

1. **In CI, offline:** each verdict is reached with results made up for it, and two versions that are equally good
   are called "better" or "worse" no more often than the rule allows.
2. **With a real model:** an agent made worse on purpose is found out, and an unchanged copy under another name is
   not called better. *(Needs a download or money, so the owner's yes)*
3. **With a real model:** at least one proposed change is compared on tasks its author never saw, and the result is
   published whatever it is.

## Threat model additions

| ID | Threat | Defence |
|---|---|---|
| T56 | **A change is accepted because it was lucky** | The rule is fixed in the suite before the runs; an exact test; "no difference shown" is a normal answer. All tries share the 5%. **Residual:** a new state folder starts a new count |
| T57 | **A "better" agent is better because it may do more** | Every changed field is listed, and gained powers first. More refused tool calls block the verdict |
| T58 | **A comparison spends more than expected** | The most it can cost and take is printed first, and nothing runs without `--yes` |
| T59 | **A proposed agent carries bad instructions,** for example copied from a file that a practice run read | Only the instructions can change, so tools, limits and policy still hold; hidden characters and key shapes are refused; the whole difference is shown; a person decides. **Residual:** a person can overlook a bad sentence |
| T60 | **A proposal knows the answers** of the comparison | The proposing agent gets the practice tasks only; the same task can't be in both lists; agents with memory are refused |

## Status, 2026-12-23

**Steps 0, 2 and 3 are built:** [compare.py](../src/orbis/compare.py), [propose.py](../src/orbis/propose.py) and
[the example](../examples/compare/README.md).

- **Exit test 1:** met, in `tests/test_compare.py`. The false alarms are not simulated but added up over every
  possible result, for 25 combinations of difficulty.
- **Exit test 2:** met with a small real model, on the second attempt. An unchanged copy was not called better. The agent
  that was told to work badly was **not** found out, because the model ignored the instruction and worked well. One
  that couldn't open files was found out.
- **Exit test 3:** met. A real model's proposal was compared, with no difference shown: 23 of 24 before and after.
- All numbers, and what went wrong: [evaluations/compare/](../evaluations/compare/README.md).

**The record** (step 2) is in `orbis.db`, in one hash-chained log: every comparison from its start, its verdict, and
which version a person accepted. `orbis comparisons list` shows it and says if it was changed.

**Proposals** (step 3): a suite can name `practice` tasks. `orbis propose` lets your agent do them, shows another agent
what happened, and puts its answer into a new agent file. Only the version number and the instructions can differ. The
proposing agent never sees the tasks that count, not even their names. A small real model made a usable proposal; it
isn't known if such proposals help.

**Known limits.** How small a difference the rule finds with real models is only calculated, not tried. The count of tries is for one state folder: another folder, or a deleted `orbis.db`, starts at 1.
Small edits to the old version start a new count too. Comparisons that need a person's
yes, or memory, can't be made. A verdict holds for the tasks in the suite, not for other work.

## Open decisions

| # | Question | Recommendation |
|---|---|---|
| 1 | Approve this plan? | Yes. *(Approved)* |
| 2 | A real comparison: with a free local model, downloaded and deleted again as before? | **Yes, once.** About 3.3 GB. Without it nobody knows if the rule is useful in practice. *(Approved and done, D-027)* |
| 3 | Let an agent propose changes to another agent? | **Yes, but only its instructions,** and always with your yes. Not its tools, limits, model or policy |
| 4 | Skills: our own format, or an existing open one? | The open Agent Skills format. *(Approved, [D-027](decisions.md))* |
| 5 | Share improvements or memories between users ("collective memory")? | **Not in M7.** It means other people's text in your agents and your data at others. It needs its own plan |
| 6 | A web dashboard? | **No.** The terminal and the report file are enough for now |

## Out of scope

Training or fine-tuning models, changing ORBIS's own code automatically, and accepting any change without a person.
