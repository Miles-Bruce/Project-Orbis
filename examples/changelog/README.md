# The changelog job (Milestone 2's exit test)

The agent writes `docs/CHANGELOG.md` for ORBIS itself, covering the 17 commits in `611170d..ccccd2b`.

| Rule | How |
|---|---|
| It reads history only through a read-only tool | `mcp__git__git_log` from [../mcp/git_log_server.py](../mcp/git_log_server.py), approved and pinned in [policy.yaml](policy.yaml) |
| It works on a copy | The task names the project root `orbis`; you choose the folder with `--project-root` |
| It may write only inside `docs/` | `write_paths: ["docs/"]`, enforced by the workspace |
| Nothing else may change | The `files_unchanged` verifier compares every other file with the start |
| The result must be right | Verifiers check the heading, the section, and that all 17 short hashes appear |
| It stays cheap | `max_cost_usd: 0.50`, checked before every model call |

Run every command from the repository's top folder.

## Free, offline (scripted model)

```bash
orbis run examples/changelog/task.yaml --agent examples/changelog/agent.yaml \
  --policy examples/changelog/policy.yaml --project-root orbis=. \
  --script examples/changelog/script.yaml
```

The `git_log` call is real. Only the model's replies come from [script.yaml](script.yaml), so this run shows
the harness, the tool and the verifiers working, not a model's skill. CI runs it on every change.

## Live, on Claude (paid)

Drop `--script`. This needs a Claude sign-in or API key and costs up to $0.50 (ORBIS's estimate):

```bash
orbis run examples/changelog/task.yaml --agent examples/changelog/agent.yaml \
  --policy examples/changelog/policy.yaml --project-root orbis=. --record
```

`--record` keeps the model's replies so the run can be replayed later for free.

## Live, on a free local model

```bash
ollama pull qwen3.5:2b
orbis run examples/changelog/task.yaml --agent examples/changelog/agent-local.yaml \
  --policy examples/changelog/policy-local.yaml --project-root orbis=. --record
```

Tried once on 2026-12-14: it **failed**. Ollama's default 4,096-token context window cut the model's replies
short and later shortened its prompt, and it never wrote the changelog. The recording is in
[recordings/](recordings/); a test replays it for free. Raise Ollama's context length before trying again.

## Afterwards

```bash
orbis diff <run-id>                                   # what changed in the copy
orbis export <run-id> --out changelog-run --zip       # an evidence bundle
orbis verify-bundle changelog-run.zip
orbis apply <run-id> --project-root orbis=.           # copy docs/CHANGELOG.md into your folder (asks first)
```

The hashes are fixed: if this repository's history were ever rewritten, the task's commit list would have
to be updated, and a test checks that it matches `git log`.
