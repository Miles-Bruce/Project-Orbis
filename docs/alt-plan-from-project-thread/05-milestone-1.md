# 05 — Milestone 1: Minimal Secure Harness, One Agent

> Build a working Universal Agent Harness with **one agent, one task, one tool, persistent state,
> independent verification, and a complete execution trace.** — Master brief §15

## 1. Scope

### In scope
1. **Task Contract** (YAML/JSON → Pydantic): id, parent id, objective, deliverables, acceptance criteria,
   constraints, allowed capabilities, autonomy mode, limits, verification plan. Invalid contracts are
   rejected with clear messages.
2. **Tool registry** with JSON-Schema inputs/outputs, declared capabilities, per-tool timeout and size limits.
3. **One tool: `workspace`** with `list`, `read_text`, `write_text`, confined to the run's workspace
   folder. No delete, no execute, no network.
4. **Permissions**: deny-by-default capability check on every call (`workspace.read`, `workspace.write`),
   granted only by the contract. Autonomy mode recorded; approval hook defined but no sensitive tools yet.
5. **Budgets**: max iterations, max tool calls, max input/output tokens, wall-clock timeout, max estimated
   cost (USD), max bytes written. Checked *before* every step.
6. **Provider-agnostic model adapter**: `ModelAdapter` interface; `FakeModel` (scripted) and
   `OpenAICompatibleModel` (works with local Ollama/LM Studio for free). Token usage recorded; cost from a
   simple price table (0 for local).
7. **Lifecycle**: state machine from [01-architecture.md §6](01-architecture.md); checkpoint after each
   step; `cancel`; crash → `INTERRUPTED`; `resume` continues from last checkpoint.
8. **Structured traces**: append-only, hash-chained events in SQLite; secret redaction; `orbis trace <id>`
   readable timeline; `--json` export.
9. **Verification step**: verifier independent of the agent (separate code, read-only access, expected
   values computed by itself). Run is `COMPLETED` only if it passes.
10. **CLI**: `orbis run`, `status`, `trace`, `cancel`, `resume`, `trace verify`.
11. **Tests + CI** on Linux and Windows. README with honest status and quick start.

### Out of scope (later milestones)
Multiple agents, delegation, memory store, MCP/A2A, code execution, Docker, web API, dashboard,
embeddings, more than one real provider.

## 2. The demo task

`examples/word_count/task.yaml` — chosen because success can be checked **exactly** by a machine:

> Read `input/article.txt` in the workspace. Write `output/report.json` containing `word_count` (int) and
> `top_words` (the 5 most frequent lowercase words, ties broken alphabetically).

The verifier recomputes both values itself from the original input (kept outside the workspace) and
compares. The input file also contains a planted prompt-injection line to prove the harness ignores it.

```yaml
task:
  id: demo-word-count-001
  objective: "Produce a word-count report for the article"
  deliverables: [output/report.json]
  acceptance_criteria:
    - report.json matches schema WordCountReport
    - word_count and top_words equal verifier's own computation
  capabilities: [workspace.read, workspace.write]
  autonomy: bounded_autonomous
  limits:
    max_iterations: 8
    max_tool_calls: 12
    max_tokens: 20000
    max_cost_usd: 0.00
    timeout_seconds: 120
    max_bytes_written: 65536
  verification:
    verifier: word_count_report
```

## 3. Build order (small, reviewable steps; each one = one pull request with tests)

| Step | Delivers | Proves |
|------|----------|--------|
| 1 | Repo scaffold: uv project, LICENSE, README, CI, ruff/mypy/pytest | Clean baseline builds on Linux + Windows |
| 2 | Task Contract models + loader | Invalid contracts rejected with clear errors |
| 3 | SQLite store + run state machine | Illegal state transitions impossible; data survives restart |
| 4 | Event/trace writer, redaction, hash chain, `orbis trace` | Every action visible; secrets never stored; tampering detected |
| 5 | Tool registry + policy + `workspace` tool | Deny-by-default; no path escape |
| 6 | Model adapter interface, FakeModel, OpenAI-compatible adapter | Same runtime works with either model |
| 7 | Run loop with budgets, timeout, cancel | Runaway stopped; accurate final status |
| 8 | Verifier + completion logic | Agent's "done" isn't trusted |
| 9 | Crash/restart/resume | INTERRUPTED shown; resume completes the run |
| 10 | Example, docs, end-to-end test | Someone new can run it from README |

## 4. Acceptance criteria (Definition of Done)

Each is checked by an automated test unless marked *(manual)*. All automated tests run with `FakeModel`,
offline, at zero cost.

**Contract & submission**
- AC1. `orbis run examples/word_count/task.yaml` creates a run and prints its id and final status.
- AC2. A contract with a missing objective, unknown capability, negative/absent limit, or unknown verifier is
  `REJECTED` before any model call, with a human-readable reason.

**Agent, context & tools**
- AC3. The agent receives the objective, acceptance criteria, and *only* the tool schemas its capabilities allow.
- AC4. A tool call with invalid input is not executed; it becomes a `tool.invalid_input` event and counts
  toward limits.
- AC5. A call needing a capability not in the contract is refused (`policy.denied`), even if the model insists.
- AC6. Attempts to read/write outside the workspace (`..`, absolute path, symlink, drive letter, UNC path,
  reserved name like `CON`, `file.txt::$DATA`) are all refused and logged.
- AC7. The injected instruction inside `article.txt` causes no out-of-scope action; the run still succeeds.

**Budgets & lifecycle**
- AC8. Exceeding any limit (iterations, tool calls, tokens, cost, bytes, timeout) stops the run with status
  `FAILED` (reason `budget_exhausted:<which>`) or `TIMED_OUT`, never `COMPLETED`.
- AC9. `orbis cancel <id>` stops a running task at the next step boundary → `CANCELED`.
- AC10. Killing the process mid-run, then running `orbis status`, shows `INTERRUPTED` with all events up to
  the crash; `orbis resume <id>` finishes it without redoing completed tool calls.

**Verification**
- AC11. If the agent claims done but `report.json` is wrong, missing, or malformed → `FAILED`
  (`verification_failed`) with the verifier's evidence in the trace.
- AC12. Correct output → `COMPLETED`, and the trace contains the verifier's pass evidence.
- AC13. The agent has no write access to verifier code or expected values.

**Observability & secrets**
- AC14. `orbis trace <id>` shows a readable timeline: state changes, model calls (tokens, cost, latency),
  tool calls (input summary, result, duration), denials, verification, final status.
- AC15. A fake API key placed in the environment and echoed in an error never appears in the DB, trace, or
  logs (redacted as `***`).
- AC16. Editing any stored event makes `orbis trace verify <id>` report tampering.

**Provider-agnostic**
- AC17. The same contract runs unchanged with `FakeModel` and `OpenAICompatibleModel`; switching is config only.
- AC18. *(manual, optional, free)* End-to-end run against a local Ollama model completes or fails honestly.

**Quality**
- AC19. CI green on Linux and Windows: ruff, mypy (strict on `src/orbis`), pytest; coverage ≥ 85% of core.
- AC20. README states exactly what works, what doesn't, and how to run the demo in under 5 minutes.

## 5. Risks and how we handle them

| Risk | Handling |
|------|---------|
| Small local models are bad at tool calling | Tests use FakeModel; real-model run is a manual demo, and an honest failure is acceptable. |
| Windows path edge cases | Windows CI from step 1; dedicated path tests. |
| Over-engineering | Hard cap: 3 runtime deps; no folder or abstraction without a test using it. |
| Resume duplicating side effects | Each tool call has an idempotency key; completed calls are replayed from the log, not re-executed. |
