# Can a small model improve another agent, when there is room to improve?

> **Prepared on 2026-12-24, not run.** It needs a model download of about 3.3 GB on the owner's laptop, and that needs
> a new yes. Everything below is written before the model is downloaded, so that the result can't change the rules.

In the [first test](../compare/README.md) the agent `hasty` already passed 23 of 24 runs, so better instructions had
almost nothing to improve. ORBIS said "no difference shown", which was right but not informative. A calculation shows why.
How often would ORBIS say "better" if the new version really were better?

| Old and new version really pass | 8 runs per task and version (first test) | 12 runs per task and version (this test) |
|---|---|---|
| 95% and 100% | 1% of tests | 3% |
| 50% and 50% (no difference: a false alarm) | 2% | 4% |
| 50% and 70% | 28% | 47% |
| 50% and 80% | 61% | **81%** |
| 50% and 90% | 89% | 98% |

*Simulated 1,500 times each with ORBIS's own rule, 3 tasks, first try, equal chances on every task. The figures can be
off by about 3 points.* So this test uses **harder tasks**, chosen before the comparison, and **more runs**.

## Method

- **Model, agents, policy:** the same as in the first test: `qwen3.5:4b` as `orbis-eval-4b`, [hasty](../compare/agents/hasty.yaml) and
  [coach](../compare/agents/coach.yaml).
- **Tasks:** questions about a list of orders, answered in one exact line. [run.py](run.py) makes them, always the same
  ones, and [a test](../../tests/test_hard_tasks.py) works out every answer a second time from what the agent sees.
  Three count in the comparison (total of a region, total of a product, best region). Two others are for practice
  only (total of a month, best product).

| Level | Orders | The agent must also |
|---|---|---|
| 1 | 8 | nothing: the revenue is given |
| 2 | 8 | multiply units by a price from a second file |
| 3 | 12 | and leave out the orders listed in a third file |
| 4 | 12 | and take 10 percent off orders of more than 100 units |
| 5 | 24 | the same as 4 |

1. **Pilot:** `hasty` does the practice tasks of level 3, 6 runs. With 2 to 4 passes this level is used. With more, the
   next harder one is tried; with fewer, the next easier one. If no level fits, the test ends, and that is the result.
2. **Proposal:** the coach studies practice runs and proposes new instructions. It may try twice.
3. **Comparison:** `hasty` against the proposal, 3 tasks, 12 runs of each version on each task.

**Not allowed:** changing a task, an agent, a limit or the rule after the pilot has started. Failed and timed-out runs
count and are not repeated. If the model's server fails, the step starts again, and this is reported.

**Time:** about 2 to 3 hours on the same laptop, at the 100 to 115 seconds per run of the first test. Harder tasks may take
longer. A run is stopped after 7 minutes, so the comparison can't take longer than 8.4 hours.

## Expected

1. The pilot picks level 2 or 3.
2. The coach proposes something like "read every file first, calculate order by order, check once".
3. **"no difference shown" is a little more likely than "better".** The instruction must raise the passes from about half
   to about 80% to be found reliably, and in the first test the model didn't always follow instructions.

## How to run it

```bash
ollama pull qwen3.5:4b
ollama create orbis-eval-4b -f Modelfile      # FROM qwen3.5:4b, PARAMETER num_ctx 8192
python evaluations/hard/run.py <folder for the results> <folder for the runs>
ollama rm orbis-eval-4b qwen3.5:4b
```

If the test is interrupted, start it again: finished steps are skipped.
