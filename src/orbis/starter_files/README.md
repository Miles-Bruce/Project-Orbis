# Your first ORBIS agent

An agent that turns meeting notes into a to-do list, and checks that prove whether it did.

| File | What it is |
|---|---|
| `task.yaml` | the job, its limits, and how the result is checked |
| `agent.yaml` | the agent: its instructions, its model and the tools it may use |
| `policy.yaml` | your own rules, which stand above every task and agent |
| `script.yaml` | answers written in advance, to try it without an AI model |

Run the commands below in this folder.

## 1. Try it without an AI model (free, offline)

```bash
orbis run task.yaml --agent agent.yaml --policy policy.yaml --script script.yaml
```

The pre-written agent forgets one job and says that it is done. ORBIS checks the file itself, finds the gap and
lets the agent try again. The end shows `status: succeeded` and the run's id. Then look at what happened:

```bash
orbis trace <run id>
```

The finished `todo.md` is in `.orbis/runs/<run id>/workspace/`.

## 2. Use a real model

**Free, on this computer:** install [Ollama](https://ollama.com), then download the model once (about 3.3 GB):

```bash
ollama pull qwen3.5:4b
orbis run task.yaml --agent agent.yaml --policy policy.yaml
```

Small models make mistakes. If the checks fail twice, the run ends with `status: failed`, and that is ORBIS doing its
job: a wrong result is not called a success.

**Claude (paid):** change the two `model` lines in `agent.yaml` as its comment shows, install the extra part with
`pip install "project-orbis[anthropic]"`, and set `ANTHROPIC_API_KEY` in your environment. Never write a key into
these files. This task stops before it costs more than an estimated $0.10.

## 3. Make it your own

1. In `task.yaml`, replace the notes with your own text and change the checks at the end to fit it.
2. Check your files: `orbis validate task.yaml agent.yaml policy.yaml`
3. Run it on a real model. `script.yaml` knows only the example's answers.

More examples and all commands: <https://github.com/Miles-Bruce/Project-Orbis>
