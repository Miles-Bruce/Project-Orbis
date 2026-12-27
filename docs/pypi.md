# ORBIS

**Give work to AI agents, inside limits that are enforced in code, with a record of what they did and an independent
check of the result.**

> **Pre-alpha.** It works and is tested, but file formats, commands and the library API may still change before 1.0.
> Don't use it for anything important yet.

## Try it: free, offline, no API key

```bash
pip install project-orbis
orbis demo
```

You need Python 3.11 or newer. A virtual environment is recommended. The demo shows three agents making a short
report: one plans, one writes, one reviews, and a mistake is found and corrected. The agents' words are pre-written;
the permissions, the budget, the files, the checks and the record are real.

Then make your own agent. This creates a folder with a small working one, and a guide to change it:

```bash
orbis new my-agent
```

## What it does

- **Limits in code:** tools, files, tokens, estimated cost and time. An agent can use only what the agent file, the
  task and your policy all allow.
- **Independent checks:** a run succeeds only when its checks pass, not when the agent says so.
- **A record you can verify:** every step is in a hash-chained trace on your computer. Secrets are hidden.
- **Any model you like:** Claude, or any server that speaks the OpenAI-compatible format, such as a free local model
  through Ollama. For Claude: `pip install "project-orbis[anthropic]"`.
- **More:** approvals, record and replay, tools from MCP servers, memory between runs, small teams, and `orbis compare`,
  which tells whether a new version of an agent is better or was only lucky.

## Next steps

- [Quick start and all features](https://github.com/Miles-Bruce/Project-Orbis/blob/main/docs/guide.md)
- [Examples](https://github.com/Miles-Bruce/Project-Orbis/tree/main/examples) (files in the repository; they are not part
  of the installed package)
- [Changes](https://github.com/Miles-Bruce/Project-Orbis/blob/main/CHANGELOG.md)
- [Security policy](https://github.com/Miles-Bruce/Project-Orbis/security/policy)

ORBIS is an independent open-source project. It is not affiliated with Orbis International or with the FDA's program of
a similar name. Licensed under Apache-2.0.
