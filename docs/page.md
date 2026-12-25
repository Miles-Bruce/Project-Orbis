# The page: watch and steer your agents in the browser

`orbis open` opens a page in your browser. It runs on your computer only, needs no account, and sends nothing anywhere.
Close it with Ctrl+C in the terminal.

## Try it, free and offline

The agents' answers are written in advance, so no AI model is needed.

```bash
orbis new my-agent
orbis open my-agent --policy my-agent/policy.yaml
```

1. Press **Start a task**. The task is chosen already.
2. Under "Who answers for the agent?", the answers written in advance are chosen already. To see a real AI model at work,
   choose one of [those on your computer](#a-real-ai-model) instead.
3. Press **Check it**. You see the whole task, what the agent may use, and the most it can cost.
4. Press **Start it**. When it is done, press **Show what the agents wrote**, then **Download**.

To see a team that asks you before it starts, from a copy of the repository:

```bash
orbis open examples/genesis/task.yaml --agent examples/genesis/agents/planner.yaml \
  --policy examples/genesis/policy.yaml --script examples/genesis/script.yaml
```

## A real AI model

With [Ollama](https://ollama.com) running, the list "Who answers for the agent?" also shows the AI models that are installed on
your computer. Choose one, and it does this one task. The agent's file stays as it is.

- **No model in the list?** Start Ollama, or install a model, for example with `ollama pull qwen3.5:4b` (about 3.3 GB).
- **Not every model can use tools,** and most agents need them. The page says so before the start.
- **Ollama's cloud models are left out,** because they send the task to another computer. If an agent's own file names one, the
  page says where it works before you start.
- Your policy decides which servers are asked. The one that `orbis new` writes has Ollama in it already.
- Small models make mistakes. ORBIS checks the result itself, so a wrong one is not called a success.

## What you see

- **The flow.** Your job is at one end, the result at the other. Between them are the agents and ORBIS's checks. Whoever needs
  another agent's files stands further on. Each movement stands for one step in the task's record: a file that is handed
  over, a question to a teammate and its answer, a check. Click an agent to read its job, its instructions and its checks.
- **Replay.** Fast tasks are over in a moment, so the picture runs a little behind and shows every step. Afterwards, **Replay**
  plays the task again, and the slider goes to any moment of it. Waiting times are shortened. Of a task with more than 400
  steps, only the newest 400 are shown. If your computer is set to reduce motion, nothing moves.
- **Four facts** below it say what you can rely on: the checks, whether the record of the task is untouched, what was approved,
  and where the files are.
- **A yellow box** is a question. Read it to the end. "Yes" allows this one thing, once. No answer in time means no.
- **Done** means that the checks of the task passed. ORBIS runs them itself. An agent's own "done" doesn't count.
- **Stop this task** ends it before its next step. It can't go on afterwards.

## Save a result into your folder

Agents work on a copy. To let a task work on a copy of one of your folders, name that folder in your policy:

```yaml
project_roots:
  notes: C:/Users/me/Documents/notes
```

Then choose it in the form, or write `project: {root: notes}` in the task file. After the task has passed its checks,
**Save these changes** copies them into your folder. If your folder has changed in the meantime, nothing is copied.

## Good to know

- The links at the bottom of the page (GitHub, Buy me a coffee, X) open in a new tab. Nothing is loaded from there before you
  click.
- The address works once. If you closed the page, press Enter in the terminal to open it again.
- `orbis open` looks for task and agent files in the folder where you run it, or in the one that you name.
- Tasks that you start with `orbis run` appear on the page too, but ask their questions in their own terminal.
- The policy comes from `--policy` or from the state folder, never from the tasks' folder by itself.
- Tasks that were started on the page end when you close `orbis open`.
- Programs that run under your user name could read the page's key. ORBIS can't protect you from those.

The plan, the safety rules and what is not tested yet: [milestone-10.md](milestone-10.md).
