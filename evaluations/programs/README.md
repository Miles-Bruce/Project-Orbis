# Are an agent's programs right more often when it can run them?

> **Prepared on 2026-12-24, not run.** It needs the owner's yes: a free model of about 3.3 GB on the owner's laptop, and the
> sandbox installed there. Everything below is written before the first run, so that the result can't change the rules.

This is step 5 of [Milestone 9](../../docs/milestone-9.md). Agents can now try their programs in the
[sandbox](../../docs/sandbox.md). Whether that makes a small model's programs better is unknown.

## Method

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

## How to run it

```bash
pip install "project-orbis[sandbox]" && orbis sandbox install
ollama pull qwen3.5:4b
ollama create orbis-eval-4b -f Modelfile      # FROM qwen3.5:4b, PARAMETER num_ctx 8192
python evaluations/programs/run.py <folder for the results> <folder for the runs>
ollama rm orbis-eval-4b qwen3.5:4b
```

If the test is interrupted, start it again: finished steps are skipped.
