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

Run on 2026-12-23 in 27 minutes, with ORBIS at commit `59a1fad`. Nothing was changed or repeated after the first
counted run. Medians of 2 runs ([every run](results/2026-12-23-qwen3.5-4b.json)):

| Task | Who | Passed | Model turns | Tokens | Seconds |
|---|---|---|---|---|---|
| 1: total | one agent | 2 of 2 | 3 | 2,871 | 36 |
| | team | 2 of 2 | 6 | 9,464 (3.3 times) | 96 |
| 2: notes | one agent | 2 of 2 | 3 | 4,042 | 61 |
| | team | 2 of 2 | 7 | 15,810 (3.9 times) | 183 |
| 3: two steps | one agent | 2 of 2 | 3 | 3,174 | 41 |
| | team | 2 of 2 | 7.5 | 12,924 (4.1 times) | 120 |

**Reviewer:** 4 of 4 planted mistakes rejected, 4 of 4 correct reports accepted, no broken verdict.

**What this shows**

- **The team was not better, only more expensive:** the same results for 3.3 to 4.1 times the tokens and 2.7 to 3
  times the time. **For short tasks like these, use one agent.**
- **Teams do work with a real model, even a small one.** It filled in the delegation form, the helper delivered,
  and the harness checked the result. The coordinator started one helper in every run, also for the three
  separate notes.
- **I was wrong about the team failing.** I expected it to pass 0 to 2 of 3; it passed everything. Tokens and time
  were as expected, at the top of the range. I also expected the reviewer to miss some mistakes.

**What it doesn't show**

- The tasks were too easy to tell the two apart: everything passed. Work too large for one agent, where a team
  might help, was not tested.
- 2 runs each and 8 reviews are few. Another day or another model can come out differently.
- For the 4 rejected reports, the results keep that the reviewer named one problem, not which one. So it isn't
  proven that it was the planted one.

A recording of the first team run is kept. It replays without a model:

```bash
orbis run evaluations/team/tasks/1-total.yaml --agent evaluations/team/agents/lead.yaml \
  --policy evaluations/team/policy.yaml --replay evaluations/team/results/2026-12-23-total-team.jsonl
```

The model was deleted afterwards. To repeat the test: `ollama pull qwen3.5:4b`, then make `orbis-eval-4b` from a
file with the lines `FROM qwen3.5:4b` and `PARAMETER num_ctx 8192`, using `ollama create`.
