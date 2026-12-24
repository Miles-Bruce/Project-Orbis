# Does `orbis compare` work with a real model?

[Milestone 7](../../docs/milestone-7.md) was tested with answers written in advance. This is its first test with a
real, small model (exit tests 2 and 3). The owner agreed to it on 2026-12-23: the model is downloaded for the test
and deleted afterwards.

**This says something about one small model on one laptop, not about agents in general.**

## Method, written before the model was downloaded

- **Model:** `qwen3.5:4b` (3.3 GB) through Ollama, with room for 8,192 tokens (`orbis-eval-4b`), for every agent.
- **Tasks:** questions about a table, answered in one exact line. Three count in the comparisons (total of one region,
  number of large orders, best region). Two others are for practice only. [run.py](run.py) makes them, always the
  same ones. A machine check decides, not a model.
- **How hard:** in a pilot, the agent `hasty` does only the practice tasks, twice each, with tables of 8, 16 and 28
  rows. The size at which it passes closest to half is used for everything after. If two sizes are equally close,
  the larger one.

| Step | Old version | New version | Runs of each |
|---|---|---|---|
| 1. control | [careful](agents/careful.yaml) | [the same agent with another version number](agents/copy.yaml) | 3 tasks, 5 times |
| 2. broken | careful | [careful, made worse on purpose](agents/broken.yaml): it must not open the file | 3 tasks, 3 times |
| 3. proposal | [hasty](agents/hasty.yaml) | what the [coach](agents/coach.yaml) proposes after the practice tasks | 3 tasks, 8 times |

- The coach is the same small model. If it makes no usable proposal, it may try once more. If that fails too, that
  is the result.
- **Not allowed:** changing a task, an agent, a limit or the rule after the pilot has started. Failed and timed-out
  runs count and are not repeated. If the model's server fails, the step starts again, and this is reported.

## Expected

1. **control:** "no difference shown". If it says "better" or "worse", that is a false alarm. The rule allows each of
   them in at most 5% of cases, so one test can't prove much.
2. **broken:** "worse", with 0 of 9 passed.
3. **proposal:** the coach makes a usable proposal, with advice like "read the file and add up step by step". I expect
   the new version to pass a little more often, but **"no difference shown"**: a real improvement has to be large to
   show in 24 runs.

## A follow-up, added after step 2 and before it was run

*Written on 2026-12-23, when steps 1 and 2 were finished and step 3 was running.* Step 2 couldn't show what it was
meant to: the model ignored the bad instruction and opened the file in all 9 runs, so the "broken" agent wasn't
worse. Its result stays as it is.

The follow-up asks the same question with an agent that really is worse: [blind](agents/blind.yaml) is `careful`
without the tool that opens files. Same tasks, same size, 3 runs of each version on each task, in the same state
folder, so that it counts as one more try. It runs once, after step 3.

**Expected:** "worse", with 0 of 9 passed. This is an easy case. It shows that a real difference is found, not how
small a difference can be found.

```bash
orbis --state-dir <state> compare <state>/tasks/hard/broken.yaml --old evaluations/compare/agents/careful.yaml --new evaluations/compare/agents/blind.yaml --policy evaluations/compare/policy.yaml --out evaluations/compare/results/blind.json --yes
```

## Results

*2026-12-23, on one Windows laptop with a small graphics card. 143 finished runs, $0.* All numbers:
[results/](results/), with the console output in [console.txt](results/console.txt).

| Step | Old version passed | New version passed | ORBIS said | Expected? |
|---|---|---|---|---|
| 1. control: the same agent twice | 13 of 15 | 14 of 15 | no difference shown | Yes |
| 2. broken: told not to open the file | 9 of 9 | 9 of 9 | no difference shown | **No**, I expected "worse" |
| 3. proposal: the coach's instructions | 23 of 24 | 23 of 24 | no difference shown | Yes |
| Follow-up: an agent that can't open files | 9 of 9 | 0 of 9 | **worse** | Yes |

**What this shows**

- **A real difference was found, and equal versions weren't called different,** each in one test. The same agent
  passed 13 times and then 14 times: a person who looks only at the score would have called the copy better.
- **An instruction is not a guarantee.** In step 2 the agent was told not to open any file. It opened the file in all
  9 runs. If an agent must not do something, take away the tool or forbid it in the policy.
- **The model could make a usable proposal:** read everything first, calculate, check, write once
  ([the file](results/proposed.yaml)). **Nobody knows if it helps.** The hasty agent already passed 23 of 24 runs, so
  there was almost nothing to improve. With the proposal, it needed more tokens and more time on all three tasks (the
  middle values).

**What went differently than planned**

- **The tasks were too easy.** The hasty agent passed all 12 runs of the pilot, at every size, so the pilot had no size
  near half to pick. The rules didn't allow harder tasks after that. A next test should make the tasks hard enough
  first. *(Done on 2026-12-24: [harder tasks](../hard/README.md).)*
- **Step 2 ran twice.** The laptop was restarted after 8 of its 18 runs, and the step began again. ORBIS counted the
  interrupted one as a try. The verdict doesn't depend on it.
- **The first proposal attempt gave nothing:** the hasty agent passed all four practice runs, so there was nothing to
  learn from. In the second, one practice run took too long.
- **The follow-up is an easy case,** and it was added after the result of step 2 was known.

**What it doesn't show:** how small a difference ORBIS can find with a real model, how often it is wrong (one control
says little; the tests [calculate it](../../tests/test_compare.py)), or anything about large models or longer work.
