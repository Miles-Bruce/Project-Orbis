# A skill: instructions that several agents share

[read-tables](read-tables/SKILL.md) is a skill in the open [Agent Skills](https://agentskills.io/specification)
format, which many AI tools read. [agent.yaml](agent.yaml) uses it.

## Try it (free, offline)

From the repository's top folder:

```bash
orbis skill examples/skills/read-tables
orbis compare examples/compare/suite.yaml --old examples/compare/old.yaml --new examples/skills/agent.yaml --old-scripts examples/compare/scripts/old --new-scripts examples/compare/scripts/new
```

The first command shows the whole skill and the lines to put into an agent file. The second compares an agent that
has the skill with one that doesn't. The verdict is "mixed": it passes more often, but uses more than twice the
tokens, because the skill's text is sent on every step. The answers are pre-written: **this shows how it works, not
that the skill helps a real model.**

Now change a word in `SKILL.md` and compare again: ORBIS refuses, because it is no longer the text that was accepted.
`orbis skill` shows the new text and its new `sha256`.

## What a skill can't do

- **Allow a tool.** Only the agent, the task and the policy do. ORBIS ignores a skill's `allowed-tools`.
- **Run its scripts,** or show the agent its other files. ORBIS uses only `SKILL.md`, so a skill that needs the rest
  won't work here yet. `orbis skill` says so.

A skill is still someone's instructions to your agent. **Read it before you use it.** In a study of 31,132 public
skills, 26% had at least one security problem ([Liu and others, 2026](https://arxiv.org/abs/2601.10338)).
