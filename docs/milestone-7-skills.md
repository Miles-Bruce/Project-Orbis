# Milestone 7, step 4: skills

> Status: **proposed**, 2026-12-23. The first part is built on a branch and not merged. The owner decides on the
> format and the merge.

## What a skill is here

Good instructions for one kind of work, kept in one place and used by several agents. When you improve the skill, you
compare an agent with the old and the new text, like any other change (`orbis compare`).

## Our own format, or an existing one?

**Recommendation: the open Agent Skills format,** a folder with a `SKILL.md`
([specification](https://agentskills.io/specification), read on 2026-12-23).

| | Agent Skills | A format of our own |
|---|---|---|
| Existing skills can be used | Yes, those that are only instructions | No |
| Your skills work in other tools | Yes | No |
| Version | Not a required field; often in `metadata` | As we like |
| Origin, signature | Nothing | As we like |
| Asks for tools (`allowed-tools`, experimental) | Yes. ORBIS must ignore it | Left out |
| Scripts in the folder | Yes. ORBIS must not run them | Left out |

What is missing we add outside the file: the agent names the exact text by its SHA-256.

## The risk

A skill is text from someone else that steers your agent. In a study of
[31,132 public skills](https://arxiv.org/abs/2601.10338), 26% had at least one security problem, 5% looked
malicious, and skills with scripts had problems about twice as often as those with instructions only. OWASP keeps a
[list of the ten main risks](https://owasp.org/www-project-agentic-skills-top-10/docs/OWASP-Agentic-Skills-Top10-v0.5.pdf) of skills.

## What the first part does

1. `orbis skill <folder>` shows the whole text, what ORBIS would ignore, and the lines for the agent file.
2. An agent file names up to five skills, each with `path` and `sha256`. A changed text is refused before a run.
3. The text goes into the agent's instructions, before the harness's own rules. The run stores it, so replay, resume
   and evidence bundles don't need the folder.
4. A skill can't allow a tool, raise a limit or run a script. Hidden characters are refused.
5. A comparison lists `skills` among the changed fields.

**Known limits.** The whole text is sent on every step, so a skill costs tokens. The format's own idea, to load a skill
only when it is needed, is not built. Other files of a skill can't be read. The SHA-256 says that the text is the one
you accepted, not that it is good or who wrote it.

## Later, if it is needed

| Part | Why not now |
|---|---|
| Loading a skill only when it is needed | Worth it with many or long skills. Nobody has that yet |
| Reading a skill's `references/` | The same |
| Running a skill's scripts | Needs a sandbox, which ORBIS doesn't have |
| Finding and downloading skills | Other people's text and a network service: needs its own plan |
| An agent that proposes a skill | First see whether proposed instructions are any good (exit test 3) |

## Threat model additions

| ID | Threat | Defence |
|---|---|---|
| T61 | **A skill carries bad instructions** | The whole text is shown before use; hidden characters are refused; tools, limits, policy and checks still hold. **Residual:** a person can overlook a bad sentence |
| T62 | **A skill changes after it was accepted** | The SHA-256 in the agent file; a changed text is refused |
| T63 | **A skill gives itself tools or runs code** | `allowed-tools` is ignored, and nothing in the folder is run |

## Open decisions

| # | Question | Recommendation |
|---|---|---|
| 1 | Use the open Agent Skills format? | **Yes** |
| 2 | Merge the first part? | **Yes**, when the checks are green |
