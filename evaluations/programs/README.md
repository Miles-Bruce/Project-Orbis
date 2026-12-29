# Are an agent's programs right more often when it can run them?

**Run once, with a small free model on a laptop: no. The agent that could run its programs passed less often,** because it kept
testing until its turns ran out. [Results](#results)

This is step 5 of [Milestone 9](../../docs/milestone-9.md). Agents can now try their programs in the
[sandbox](../../docs/sandbox.md). Does that make a small model's programs better?

## Method, written before the first run

- **Model:** `qwen3.5:4b` as `orbis-eval-4b`, as in the [earlier tests](../compare/README.md). It is free and runs on the laptop.
- **Two versions of one agent:** [writer](agents/writer.yaml) can't run its program and reads it once more instead.
  [runner](agents/runner.yaml) has the tool `run_python` and is told to try it. Nothing else differs.
- **Tasks:** six [small programs](tasks.yaml), such as turning seconds into words. The agent sees the rules and one example.
  ORBIS runs the finished program on five other inputs, and all five must be right. One try, no feedback.
  [A test](../../tests/test_program_tasks.py) solves every task from the same rules, so each can be done.

1. **Pilot:** `writer` does all six tasks, 4 runs each. The tasks it passes 2 times are taken first, then those it
   passes once, then 3 times, at most 3 tasks. If fewer than 2 fit, the test ends, and that is the result.
2. **Comparison:** `writer` against `runner` with `orbis compare`: the chosen tasks, 12 new runs of each version on each.

"Better" needs more passes than luck explains, and at most 4 times the tokens. `orbis compare` finds a rise from 50% to 80%
in about 4 of 5 such comparisons, and smaller ones less often.

**Not allowed:** changing a task, an agent, a limit or the rule after the pilot has started. Failed and timed-out runs count
and are not repeated. If the model's server fails, the step starts again, and this is reported.

**Time:** about 3 hours if a run takes 2 minutes. A run is stopped after 7 minutes, so it can't take longer than 11.2 hours.

## Expected

1. The pilot finds at least two tasks that fit.
2. `runner` uses 2 to 3 times the tokens.
3. **"No difference shown" is as likely as "better".** Seeing an error helps only if the model tries a difficult input and
   then finds the mistake, and in the earlier tests this model didn't always do what it was told.

## Results

Run on 2026-12-25 with `qwen3.5:4b` (room for 8,192 tokens) through Ollama, on a Windows laptop with a small graphics card. It
took 7 hours 53 minutes and cost $0. Nothing was interrupted or repeated.
[The comparison](results/comparison.json), [the pilot](results/pilot.json).

**Pilot:** `ranking`, `brackets` and `sums` passed 1 of 4 each and were taken. `duration` and `ranges` passed 3, `roman` none.

| Task | Can't run it | Can run it |
|---|---|---|
| `ranking` | 4 of 12 | 3 of 12 |
| `brackets` | 4 of 12 | 0 of 12 |
| `sums` | 5 of 12 | 2 of 12 |
| **All** | **13 of 36** | **5 of 36** |
| Stopped at the limit of 10 turns | 5 | 22 |
| Stopped after 7 minutes | 14 | 7 |

`orbis compare` says **worse**: luck alone does this in about 3% of cases. By the rule written above, that is the result.

### Why

[Every run, step by step](results/runs.json).

- **They tried their programs again and again and never said that they were done.** In 21 of the 22 runs that used up their
  turns, the last try had ended without an error. In 10 of them the agent never changed its program between the tries.
- **ORBIS had a part in this: it never told an agent how many turns were left.** An agent that doesn't say it is done is
  not checked at all.

So I checked the last program of every run afterwards, in the same box with the same checks
([programs and answers](results/programs.json)). **This was not part of the plan and doesn't change the result:**

| The last program was right | Can't run it | Can run it |
|---|---|---|
| in runs that passed | 13 | 5 |
| in runs stopped at the limit of turns | 4 | 17 |
| in runs stopped by the time limit | 3 | 1 |
| **All** | **20 of 36** | **23 of 36** |

- **The programs were about equally good.** 23 against 20 can easily be luck, so this doesn't show that running them helps.
- **What was lost was the finish.** ORBIS now tells an agent when only three turns are left. Whether a small model
  listens is not tested yet. Since then, ORBIS also checks the work of an agent that has run out of turns
  ([why](../../docs/decisions.md)). The numbers above are from before that and stay as they are.

**Against what I expected:** the pilot found enough tasks, and the tokens rose as expected (2.2 times at the
median). I didn't expect
"worse".

## How to run it

```bash
pip install "project-orbis[sandbox]" && orbis sandbox install
ollama pull qwen3.5:4b
ollama create orbis-eval-4b -f Modelfile      # FROM qwen3.5:4b, PARAMETER num_ctx 8192
python evaluations/programs/run.py <folder for the results> <folder for the runs>
ollama rm orbis-eval-4b qwen3.5:4b
```

If the test is interrupted, start it again: finished steps are skipped.
