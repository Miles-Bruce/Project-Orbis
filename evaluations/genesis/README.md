# One agent, a fixed team, or a team that a planner creates?

The last open exit test of [Milestone 8](../../docs/milestone-8.md#exit-test): does it help, with a real model, when an
agent designs its own team? **The test is ready but has not been run.** The owner must first choose the model, because
that means a download or money.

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
