# Contributing to ORBIS

Thank you for helping. ORBIS is early (pre-alpha), so the most useful contributions right now are bug
reports, tests for failure cases, documentation fixes, and small, focused improvements to the harness.
**New here? Pick one of the [first tasks](docs/first-tasks.md).**

Ideas and bugs go in [issues](https://github.com/Miles-Bruce/Project-Orbis/issues); the issue forms ask
for what we need. Security problems go through [SECURITY.md](SECURITY.md) instead.

## Ground rules

1. **Harness before multiplication.** We are building one reliable agent runtime before many agents.
   Large new subsystems should start as a short proposal in an issue, linked to the
   [roadmap](docs/roadmap.md).
2. **Security is enforced in code.** Never rely on prompt wording to stop an agent doing something.
   Any new tool, adapter, protocol or storage feature needs an update to
   [docs/threat-model.md](docs/threat-model.md).
3. **Test the failure paths.** Every change needs tests, including what happens when things go wrong.
4. **Tests never spend money.** Use the scripted adapter or a local stub server. No test may call a paid
   API or need network access.
5. **Docs change with behaviour.** If you change what ORBIS does, update the README or `docs/` in the
   same pull request.
6. **No secrets.** Never commit keys or tokens. `.env` is ignored; only `.env.example` with placeholders
   is tracked. A test scans tracked files for common key shapes.
7. **Don't over-claim.** Only call something "supported" when it is built and tested.

## Developer Certificate of Origin (DCO)

ORBIS is licensed under Apache-2.0. Instead of a Contributor License Agreement, we use the
[Developer Certificate of Origin](https://developercertificate.org/). By adding a sign-off line to each
commit you certify that you wrote the change, or otherwise have the right to submit it under the
project's license:

```text
Signed-off-by: Your Name <your.email@example.com>
```

Git adds it for you with `git commit -s`. Pull requests with unsigned commits cannot be merged.
To fix a branch: `git rebase --signoff main`.

## Development setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

Exact versions of the runtime dependencies are pinned in `pylock.toml`. After changing `dependencies` in
`pyproject.toml`, regenerate it with `python -m pip lock . -o pylock.toml` (needs pip 25.1 or newer).
Every new dependency is something users must trust, so please propose it in an issue before adding it.

Before opening a pull request, run the same checks CI runs:

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m pytest
```

The tests of the browser page are skipped unless you have Playwright: `pip install playwright`, then
`playwright install chromium`. CI always runs them.

## Pull requests

- Keep them small and focused, one concern per pull request.
- Explain *why* in the description, and how you tested it.
- Commit messages: a short imperative summary line (`feat(store): ...`, `fix(cli): ...`, `docs: ...`),
  a blank line, then details.

## Reporting security problems

Please **do not** open a public issue, discussion or pull request about a vulnerability. Report it
privately as described in [SECURITY.md](SECURITY.md).

## Code of conduct

Everyone taking part in ORBIS is expected to follow the [code of conduct](CODE_OF_CONDUCT.md).
