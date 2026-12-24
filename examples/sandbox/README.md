# An agent that runs its own program

An agent writes a small program, runs it in the closed box, sees that it is wrong and corrects it. Then ORBIS runs the
finished program itself, with inputs the agent wasn't told, and compares what it prints.

It is free: the agent's words are pre-written. The programs really run.

```sh
pip install "project-orbis[sandbox]"
orbis sandbox install     # once: downloads the box's Python (6 MB)

orbis run examples/sandbox/task.yaml --agent examples/sandbox/agent.yaml \
  --policy examples/sandbox/policy.yaml --script examples/sandbox/script.yaml
```

ORBIS shows you each program and asks before it runs. Type `y` twice. Say no, and the program doesn't run: this pre-written
agent then goes on without having tried it, while a real one could react.

Look at what happened with `orbis trace <run id>`. How the box works and what it can't do: [docs/sandbox.md](../../docs/sandbox.md).
