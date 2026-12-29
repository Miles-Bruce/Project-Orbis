# A real team, made by a real model

The moving picture on the front page uses prepared answers. This is the same thing with a **real, small and free model**: one job
goes in, a planner creates its own specialists, they write three short texts, and ORBIS checks them.

**Not run yet.** This page was written before the first try.

## Method

- **The job:** a poster, a menu and an invitation for a tea shop, from one file of facts ([task.yaml](task.yaml)). It is small on purpose.
  In [an earlier test](../genesis/README.md#results), large jobs were too much for this model on a laptop.
- **The planner** is told to lead and not to write ([planner.yaml](planner.yaml)). Who is in the team, what each agent is told, and
  in which order they work is the model's own choice.
- **5 tries,** each at most 20 minutes, all with the same files. Nothing is changed after the first try, and all 5 are published, also the
  bad ones.
- **It counts** if every check passes and at least 2 agents were created.
- **For the film, the shortest try that counts is shown,** faster than it really was, and the film says how much faster.

## Expected

3 of 5. The most likely problem is the form for a team: small models leave out parts of it.

## What it can't show

Whether a team is better than one agent. One agent could write these texts alone, faster. It shows only that a small model can
create a team and lead it to a result that passes the checks.

## How to run it

```bash
ollama pull qwen3.5:4b
ollama create orbis-eval-16k -f Modelfile     # FROM qwen3.5:4b, PARAMETER num_ctx 16384
python evaluations/tea-shop/run.py results --model ollama/orbis-eval-16k
ollama rm orbis-eval-16k qwen3.5:4b
```

After an interruption, start it again with the same command: finished tries are kept.
