# One agent or a team, on a small local model

The last open exit test of [Milestone 4](../../docs/milestone-4.md#exit-test): on the same tasks, a team is
compared with one agent, with a real model. The owner chose a free local model on 2026-12-23. It is downloaded for
this test and deleted afterwards.

**This says something about one small model on one laptop, not about teams in general.**

## Method, written before the model was downloaded

- **Model:** `qwen3.5:4b` (3.3 GB) through Ollama, for every role. It supports tool calls. Laptop: 16 GB memory,
  RTX 3050 with 4 GB.
- **Tasks:** [one small piece of work](tasks/1-total.yaml), [three separate pieces](tasks/2-notes.yaml), and
  [two steps that depend on each other](tasks/3-two-steps.yaml). Machine checks decide, not another model.
- **Sides:** one agent that reads and writes, against a coordinator that can only read and delegate, with one
  helper. Same task file, same limits: 480 seconds, 2 attempts, 200,000 tokens for the whole team.
- **Repeats:** 2 for each task and side, 12 runs in all, taking turns.
- **Reviewer:** 8 short reports written in advance about the same data, 4 correct and 4 with one planted
  mistake, one review each. "Caught" means the verdict names a problem. A missing or broken verdict is counted
  separately, although ORBIS treats it as not passed.
- **Allowed before the counted runs:** one run of `examples/hello-file` to see that the model and Ollama work.
- **Changed after that one run, before the first counted one:** a step took about 45 seconds, so the limit went from
  240 to 480 seconds, and the repeats from 3 to 2 to stay within two hours. Ollama gave the model 4,096 tokens of
  room and cuts what doesn't fit, so the agents use a copy of the same model with 8,192 (`orbis-eval-4b`). The
  expectations below are the first ones, with "of 3" to be read as a share.
- **Not allowed:** changing a task, a check, an agent file or a limit after the first counted run. A failed or
  timed-out run counts as failed and is not repeated.

## Expected

| | One agent | Team |
|---|---|---|
| 1: total | 3 of 3 pass | 1 or 2 of 3 |
| 2: notes | 2 of 3 | 1 of 3 |
| 3: two steps | 2 of 3 | 0 or 1 of 3 |
| Tokens | | 2 to 4 times as many as one agent |
| Time | | 2 to 3 times as long |

I expect the team to do worse. Delegating means filling in a longer form correctly, which is hard for a small
model, and the tasks are short enough for one agent. Reviewer: 2 or 3 of the 4 mistakes caught, and 1 of the 4
correct reports wrongly rejected.

## Results

Not run yet.
