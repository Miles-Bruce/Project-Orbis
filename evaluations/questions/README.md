# Does a team do better if its agents may ask each other?

A first real test of [Milestone 11](../../docs/milestone-11.md). **Run once, with a
small free model on a laptop: asking works.** The task was built so that a question helps. [Results](#results)

## Method, written before the first run

- **The team is always the same.** The planner's plan is written in advance ([tasks.py](tasks.py)), because a planner that
  plans differently every time would hide the effect of the questions. Its two agents work with a real model:
  1. The **reader** gets a text about four suppliers and writes down the facts it is asked for.
  2. The **list writer** sees only those facts and the reader's note, and makes a list in an exact form. It is told to write
     "unknown" if it can't find out a number.
- **Two sides:** in one the writer may ask the reader up to 2 questions, in the other it may not. Nothing else differs.
- **Two tasks:**

  | Task | What it is | Made to show |
  |---|---|---|
  | `missing` | The list needs the years of warranty. Nobody told the reader to write them down | Whether the writer notices, asks, and gets the right answer |
  | `complete` | The facts have everything | Whether the writer keeps quiet when nothing is missing |

- **Practice first:** 3 runs of `complete` without questions, with other suppliers. If none passes, the test stops there: the
  first real test of [created teams](../genesis/README.md) taught us that tasks no side can do show nothing.
- **Repeats:** 10 for each task and side, with other suppliers and numbers in each. Both sides get the same ones. That is
  40 runs, 43 with the practice. The side that goes first changes.
- **Limits:** one run takes at most 10 minutes and costs at most $0.10.
- **Counted by a machine check:** passed runs first. Then the years of warranty that are right, left open or **wrong**, the runs
  with a question, tokens and time.
- **Not allowed:** changing a task, an agent, a limit or a rule after the first run. Failed runs count and are not repeated.

## What this test can't show

`missing` is built so that a question helps. So a good result means only that a real model can use the tool: notice what is
missing, ask clearly, and answer from memory. **How often such gaps happen in real teams, it doesn't say.**

## Expected

| | May ask | May not ask |
|---|---|---|
| `missing`, passed | 6 of 10 | 0 of 10 |
| `missing`, wrong years of warranty (of 40) | at most 4 | at most 8 |
| `complete`, passed | 8 of 10 | 8 of 10 |
| `complete`, runs with a question | at most 2 | none |

**The rule:** the tool works with this model if at least 6 of 10 `missing` runs pass with questions, `complete` is not worse by
more than 2 runs, and at most 3 of its 10 runs ask without need. Otherwise the docs say what went wrong. Either way the
setting stays off by default: only a test on tasks that weren't built for it can change that.

## Results

Run on 2026-12-25 with `qwen3.5:4b` (room for 16,384 tokens) through Ollama, on a Windows laptop with a small graphics
card: 3 practice runs, all passed, and 40 counted runs in 92 minutes, $0, without an interruption.
[Every run, with all questions and answers](results/2026-12-25-qwen3.5-4b.json).

| Task | Agents | Passed | Years right (of 40) | left open | wrong | Runs that asked | Tokens | Seconds |
|---|---|---|---|---|---|---|---|---|
| `missing` | may ask | **8 of 10** | 36 | 4 | 0 | 9 | 16,374 | 170 |
| `missing` | may not ask | **0 of 10** | 0 | 40 | 0 | 0 | 11,052 | 113 |
| `complete` | may ask | 8 of 10 | 36 | 4 | 0 | 0 | 12,167 | 123 |
| `complete` | may not ask | 8 of 10 | 40 | 0 | 0 | 0 | 11,149 | 106 |

Tokens and seconds are medians.

**What this shows**

- **The rule is met.** 8 of 10 `missing` runs passed with questions, `complete` was not worse, and nobody asked without need.
- **The questions were good, and so were the answers.** In 9 of 10 runs the list writer noticed the gap and asked once. All 9
  answers had the right numbers, from the memory of an agent that hadn't written them down.
- **No agent invented a number,** with or without questions. The list writers that couldn't ask left all 40 open.
- **Asking costs.** A `missing` run with a question took about half more tokens and time. Being able to ask cost about a tenth
  more in `complete`, where nobody asked.

**The six failed runs, apart from `missing` without questions**

| Runs | Why |
|---|---|
| 3 | Only the wording: the agent wrote "1 week", and my check wanted "1 weeks". **That is a mistake in the test.** Not counting it, each of the three other rows has 9 of 10 |
| 1 | The agent wanted to ask, but wrote `read.txt` where the name of the piece, `read`, was needed. It did that twice, was refused, and left the years open |
| 1 | The reader left out the suppliers' names |
| 1 | The list writer copied a wrong delivery time |

**What it doesn't show**

- **How often real teams have such gaps.** The gap was built in, and the planner's plan was written in advance.
- **Whether questions should be on by default.** They stay off. That needs large tasks which weren't built for questions.
- Anything about other models, or about asking the planner.

**Against what I expected:** more `missing` runs passed than expected (8, not 6), and I had expected some invented numbers and
some needless questions. There were none.

**Changed afterwards:** ORBIS now accepts the name of the teammate or of its note (`new:reader`, `read.txt`) instead of the
piece's id, if it can mean only one. All 3 refused calls of this test were of that kind. The new version has not been tested with a real
model. The check for "1 weeks" stays as it was, so that the test can be repeated in the same form.

## How to run it

From the repository's top folder. Without `--yes` it only shows how many runs it would make and what they can cost:

```bash
python evaluations/questions/run.py results.json --model ollama/<name>
```

It writes after every run. After an interruption, start it again with the same command: finished runs are kept.

`--keep <folder>` also keeps the full record of every run. Without it only the results stay, with the reason of every refused
or failed tool call.
