# One agent, a fixed team, or a team that a planner creates?

The last open exit test of [Milestone 8](../../docs/milestone-8.md#exit-test): does it help, with a real model, when an
agent designs its own team? **Run once, with a small free model on a laptop: no benefit was shown.** The large tasks were
too much for that model with and without a team, so the test can't say which way is better. [Results](#results)

## Method, written before any model was chosen or run

- **Tasks:** made by [tasks.py](tasks.py), with the right answers worked out by plain code. Each is about *project
  diaries*: an order's units and due date change several times, and some changes are withdrawn. One missed line gives a
  wrong answer. A machine check decides, not a model.

  | Task | What it is | Made to show |
  |---|---|---|
  | `small` | 1 short diary | Whether the planner knows when **not** to create anyone |
  | `many` | 10 long diaries, one answer line each | Large, with parts that don't need each other: the case for a team |
  | `chain` | 4 long diaries, then what to buy, what it costs, and in which order | Large, with steps that build on each other |

- **Sides:** one agent ([solo](agents/solo.yaml)), the fixed team of Milestone 4 ([lead](agents/lead.yaml) with one kind of
  [helper](agents/helper.yaml)), and the created team ([planner](agents/planner.yaml)). Same task, same limits for
  everyone together, same model for every agent. Lead and planner may do the work themselves.
- **How hard:** the last tests taught us that easy tasks show nothing. So `solo` first does `many` with practice
  diaries of 15, 30 and 60 entries, 3 times each. The length at which it passes closest to half is used for `many` and
  `chain`; if two are equally close, the longer one.
- **Repeats:** 5 for each task and side, with other diaries in each repeat. That makes 54 runs with the pilot. The side
  that goes first changes.
- **Limits:** one run costs at most $0.30 and takes at most 15 minutes. The whole test stops before a run that could
  take it over $5.00. The runner's options can change these before the start.
- **Asking first is off** in [this policy](policy.yaml), and only here: nobody can sit through all runs. The agents
  have low-risk tools, the texts are made up, and the cost is capped.
- **Counted:** passed runs first. Then the share of right lines, tokens, cost, time, agents created, and plans refused.
- **Not allowed:** changing a task, an agent, a limit or a rule after the pilot has started. Failed and timed-out runs
  count and are not repeated.

## Expected

| | One agent | Fixed team | Created team |
|---|---|---|---|
| `small` | 5 of 5 | 5 of 5 | 5 of 5, and nobody created in at least 4 |
| `many` | about half | 3 of 5 | 3 or 4 of 5 |
| `chain` | 2 of 5 | 2 of 5 | 2 of 5 |
| Tokens for `many` | | 2 to 3 times one agent | 2 to 4 times one agent |

- **I expect the created team to help only with `many`,** because each agent has just one or two diaries to follow.
- With a small local model I expect worse: the form for a whole team is long, and many plans will be refused.
- **5 repeats are few.** 4 against 2 of 5 can easily be luck. Only a large difference would mean something.

**The rule from the plan:** good means that the created team passes more of `many` than one agent, and the planner
creates nobody for `small`. Otherwise the docs say so, and the feature stays off unless someone turns it on.

## Results

Run on 2026-12-24 and 25 with `qwen3.5:4b` (room for 16,384 tokens) through Ollama, on a Windows laptop with a small
graphics card: 9 pilot runs and 45 counted runs, 9.5 hours, $0. It was interrupted once, because the graphics card was
needed for other work. The run in progress was made again, and nothing else was repeated or changed.
[Every run](results/2026-12-24-qwen3.5-4b.json), [console output](results/2026-12-24-qwen3.5-4b.console.txt).

| Task | Who | Passed | Right lines | Turns | Tokens | Seconds |
|---|---|---|---|---|---|---|
| `small` | one agent | 5 of 5 | 5 of 5 | 3 | 3,680 | 89 |
| | fixed team | 4 of 5 | 4 of 5 | 3 | 6,702 | 87 |
| | created team | 5 of 5 | 5 of 5 | 4 | 11,393 | 119 |
| `many` | one agent | 0 of 5 | 0 of 50 | 3 | 28,564 | 902 |
| | fixed team | 0 of 5 | 0 of 50 | 6 | 47,349 | 902 |
| | created team | 0 of 5 | 0 of 50 | 8 | 70,041 | 902 |
| `chain` | one agent | 0 of 5 | 2 of 50 | 4 | 18,112 | 902 |
| | fixed team | 0 of 5 | 0 of 50 | 5 | 26,656 | 902 |
| | created team | 0 of 5 | 2 of 50 | 3 | 20,451 | 902 |

Turns, tokens and seconds are medians.

**What this shows**

- **The rule is not met.** The created team didn't pass more of `many` than one agent. So created teams stay off unless
  someone turns them on.
- **The planner knew when not to create anyone.** It did all 5 small tasks alone, as hoped. Being able to create a team
  still cost about 3 times the tokens of one agent, probably because the long form for teams is sent with every turn.
- **For the large tasks, it rarely got a team going.** It created agents in 3 of 10 runs. In 7 of 10, at least one of its
  plans was refused by ORBIS's rules or didn't fit the form. The test didn't save the reasons.
- **Time ran out.** 26 of the 31 failed runs ended at the limit of 15 minutes.

**What it doesn't show**

- **Whether created teams help.** When everyone gets 0, nothing can be compared. This says as little against teams as
  for them.
- **The choice of difficulty was my mistake.** In the pilot, one agent passed none of its 9 runs, at any length. All
  three lengths were then equally far from half, and the rule took the longest, which is the hardest. In the pilot it
  still got 12 of 30 lines right with short diaries, 4 of 30 with medium ones and 1 of 30 with long ones.
- Anything about larger models.

**Against what I expected:** the small tasks came out as expected. For the large ones I expected 2 to 4 of 5 passes, and
was wrong about all three sides.

**Changed afterwards, for the next test:** the runner stops after a pilot in which nothing passed, instead of going on
with a test that can't show anything. It also saves the reason of every refused or failed tool call. A next test needs
shorter diaries or fewer of them, or a stronger model.

## A look at refused plans, afterwards

On 2026-12-25, 4 practice runs of `many` with the longest diaries, same model and laptop, at most 10 minutes each, with the
newer version that tells all mistakes of a plan at once and has a shorter form. [Every turn and plan](results/2026-12-25-plans.md).
Nothing here was counted or compared.

- **All 4 runs ran out of time**, after 3 or 4 finished turns. Three of them never planned a team: they read diaries, and twice
  the model wrote a long text without using any tool until it was cut off.
- **The only plan was a sensible split:** ten pieces, one diary each. It didn't fit the form, because no piece said **who**
  does it. ORBIS answered with the same short sentence ten times.
- **Changed because of it:** the form says that every piece needs an agent, and the answer says once what to add and where.
  Whether that helps a small model is not tested.

One plan can't tell why the plans of the test above were refused. It does show that on this laptop the time limit comes before
the plan: such tasks need a faster model, shorter diaries or more time.

## How to run it

From the repository's top folder. Without `--yes` it only shows how many runs it would make and what they can cost:

```bash
python evaluations/genesis/run.py results.json --model ollama/<name>
python evaluations/genesis/run.py results.json --model anthropic/<name>    # paid; needs ANTHROPIC_API_KEY
```

A local model needs room for about 16,000 tokens at once (`num_ctx` in Ollama). It writes after every run. After an
interruption, start it again with the same command: finished runs are kept.

`--keep <folder>` keeps the full record of every run; otherwise only the results stay, with the reason of every refused or
failed tool call. To see *why* plans are refused, there is a separate look that counts nothing: it makes a few practice runs
and writes every plan, in full, with ORBIS's answer into `<folder>/plans.md`.

```bash
python evaluations/genesis/plans.py <folder> --model ollama/<name>
```
