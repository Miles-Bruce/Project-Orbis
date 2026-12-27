# Project ORBIS: Open-Source Agent Universe

*One world. Infinite possibilities.*

**Give real work to AI agents, inside limits that are enforced in code. Afterwards you can show what they were allowed to
do, what they did, and whether the result passed.**

[![Tests](https://github.com/Miles-Bruce/Project-Orbis/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Miles-Bruce/Project-Orbis/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/project-orbis)](https://pypi.org/project/project-orbis/)
[![Python 3.11 or newer](https://img.shields.io/badge/python-3.11%2B-1b857c)](#try-it-in-two-minutes)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-1b857c)](LICENSE)
[![Buy me a coffee](https://img.shields.io/badge/buy%20me%20a%20coffee-ffd58a?logo=buymeacoffee&logoColor=2b1c02)](https://buymeacoffee.com/navakishorS)

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/agents-at-work.png">
  <img src="docs/media/agents-at-work.gif" width="1000" alt="A planner hands three offers to three reading agents. Their files travel on to two agents that work out totals and check rules, then to a report writer. A second round converts a price. At the end, ORBIS checks the result: 3 of 3 passed.">
</picture>

*The page of `orbis open`, playing the built-in [genesis example](examples/genesis/README.md). A planner creates five
specialists, and ORBIS checks the result. The agents' answers are written in advance here. The limits, files, checks and record
are real.*

> **Pre-alpha.** ORBIS works and has more than 1,500 automated tests, but it is young. File formats, commands and the library API
> may still change. Don't use it for anything important yet.

## Try it in two minutes

You need Python 3.11 or newer. This is free, works offline and needs no API key:

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install project-orbis
orbis new my-agent
orbis open my-agent --policy my-agent/policy.yaml
```

A page opens in your browser. Press **Start a task**, **Check it**, **Start it**, and watch. With
[Ollama](https://ollama.com) running, you can choose one of your own AI models there instead of the prepared answers.
Prefer the terminal? Run `orbis demo`.

## What makes it different

- **The agent can't mark its own work as done.** ORBIS runs the checks itself. An agent's "finished" doesn't count.
- **Limits are code, not polite requests in a prompt.** A tool works only if the task, the agent's file and your policy all
  allow it. Tokens, estimated cost, time and files have hard limits.
- **There is a record of every step.** It is on your computer, and a later change to it shows.
- **Any model.** Claude, or any server that speaks the OpenAI-compatible format, such as a free model on your own computer.
- **Agents can build a team.** A planner creates the specialists that a task needs, after you say yes. They share one budget, pass
  on files, and can ask each other questions.

ORBIS doesn't make a model smarter. It makes the work of agents bounded and checkable.

## For organisations

If you want to let agents do real work, someone will ask you these questions:

| Question | What ORBIS gives you today |
|---|---|
| What was the agent allowed to do? | Three small text files: the task, the agent and your policy. They are stored with each run |
| What did it really do? | A step-by-step record. `orbis trace <run-id> --verify` tells whether it was changed |
| Who approved the risky steps? | [A person, one call at a time](docs/guide.md#approving-sensitive-tool-calls), and the record says so |
| Did the result pass? | [Checks](docs/guide.md#writing-your-own-agents-and-tasks) that ORBIS runs, not the agent |
| What can it cost? | A limit that is worked out before each call to the model. The prices are estimates from a table |
| Where does our data go? | ORBIS runs on your computer. Prompts go only to the model you choose, which can be on the same computer |
| Can we show it to an auditor or a customer? | [`orbis export`](docs/guide.md#evidence-bundles-hand-a-run-to-someone-else) puts a run into one folder that others can check |

**What is missing, so that you can plan:** an outside security review, sign-in for several people, a hosted service, and paid
support. Someone who can write to the record's database could also rebuild the whole chain, so keep the final hash of a run if it matters.
[Who ORBIS is for](docs/positioning.md) · [Threat model](docs/threat-model.md) · [Known limitations](docs/guide.md#known-limitations)

## What we have measured

We test with real models too, and publish the result when it is disappointing:

| Question | Result with one small free model |
|---|---|
| [Can agents ask each other?](evaluations/questions/README.md#results) | Yes: 8 of 10 runs passed with questions, 0 of 10 without, on a task built so that a question helps |
| [Is a team better than one agent?](evaluations/team/README.md) | Not on short tasks: both passed, and the team used 3 to 4 times the tokens |
| [Does it help to let an agent run its programs?](evaluations/programs/README.md#results) | No: 5 of 36 runs passed with it, 13 of 36 without |

If you have a stronger model or computer, your results would help a lot.

## Help build it

ORBIS is made in India and open to everyone. You don't need to be an AI expert:

- **[First tasks](docs/first-tasks.md):** small, real pieces of work. Each says where to look and when it is done. Some need no code.
- **Your organisation:** tell us about [a job you would give to an agent](https://github.com/Miles-Bruce/Project-Orbis/issues/new/choose), and
  how you would check its result. Real jobs decide what we build next.
- **Security people:** try to break the limits. Please report what you find [privately](SECURITY.md).

[How to contribute](CONTRIBUTING.md) · [Roadmap](docs/roadmap.md) · [Code of conduct](CODE_OF_CONDUCT.md)

## Documentation

- [Manual](docs/guide.md): every feature, with commands: examples, real models, MCP tools, memory, teams, the library
- [The page](docs/page.md): start, watch, steer and replay tasks in the browser
- [The closed box](docs/sandbox.md): let agents run their own Python programs
- [How it is built](docs/architecture.md): the parts of ORBIS and why they are separate
- [Where it stands](docs/progress.md): what is done, tested and open
- [Changes](CHANGELOG.md): what each version brought

**The long-term goal** is a universe of agents that create helpers, work together, remember and improve. It is built step by step
on limits and proof. [The vision](docs/vision.md)

## Follow and support

ORBIS is free and is built in the open. If it is useful to you:

- **[A star](https://github.com/Miles-Bruce/Project-Orbis)** helps others find it.
- **[A coffee](https://buymeacoffee.com/navakishorS)** is always welcome, and never needed to use ORBIS.
- **[X (@NavakishorSarma)](https://x.com/NavakishorSarma)** has the news.

## License

[Apache License 2.0](LICENSE). Copyright 2026 The Project ORBIS Authors.

Project ORBIS is an independent open-source project. It is not affiliated with Orbis International or the FDA's Project Orbis.
