# Decision log

Each entry records what was decided, by whom, when, and why. Newest first.

## D-010: Milestone 2 approved, with answers to O1 to O5 (owner, 2026-12-12)

The owner approved [milestone-2.md](milestone-2.md) as written, and answered its open questions:

| ID | Question | Decision |
|---|---|---|
| O1 | Move "ORBIS as an MCP server" earlier than M6? | **No, not now.** It stays in M6 and is revisited after M2 |
| O2 | Exit-test job | **The changelog job** on a copy of ORBIS's own repository |
| O3 | How agents touch real folders | **Copy-and-apply:** agents work on a copy, and changes reach the real folder only after the owner reviews them (`orbis diff`, then `orbis apply`) |
| O4 | Live runs | **Approved:** one live `hello-file` run on Claude now (M1 criterion 17). Downloading Ollama still needs the owner's go-ahead at the time |
| O5 | AI-judge verifier | **Deferred to M3** |

## D-009: Milestone 2 shape adopted from the positioning review (owner, 2026-12-12)

From [positioning.md](positioning.md) §7, the owner adopted three changes to Milestone 2:

1. **Useful-job exit test:** M2 is not done until one genuinely useful job runs end to end under
   governance, on real files, within budget, and passes its verifier.
2. **Build order:** OpenAI-compatible adapter, then record/replay, then MCP client with approvals, then
   resume, then more verifiers.
3. **Evidence bundle:** `orbis export <run-id>` writes one folder (or zip) with everything needed to check a
   run afterwards.

Not adopted yet: moving "ORBIS as an MCP server" earlier than M6. That is an open owner decision; until it
is made, the roadmap keeps it in M6. Detailed plan: [milestone-2.md](milestone-2.md) (not yet approved for
building).

## D-008: Server-side refusal fallback enabled by default for Claude (engineering, 2026-12-11)

When a Claude model declines a request for safety reasons, Anthropic's API can re-run it on a
recommended fallback model inside the same call (`fallbacks: "default"`). The Anthropic adapter turns this
on by default so a run is not lost to a classifier false positive. Effects:

- The trace records which model actually answered each turn.
- Cost is computed per attempt from the API's per-attempt usage, at each model's own price.
- An agent genome can turn it off with `model.options.fallbacks: "off"`.

## D-001 to D-006: Plan approval (owner, 2026-12-11)

| ID | Decision | Notes |
|---|---|---|
| D-001 | **Base plan:** the planning package in `docs/` is approved, plus three ideas from the alternative package in [alt-plan-from-project-thread/](alt-plan-from-project-thread/) | See D-002 to D-004 |
| D-002 | **Planted "bad instruction" test:** the Milestone 1 examples include an input file containing a prompt-injection attempt, and tests prove the harness contains it | Adopted from the alternative plan |
| D-003 | **Tamper-evident trace:** each trace event includes the hash of the previous event (a hash chain), and `orbis trace --verify` checks it | Tamper-*evident*, not tamper-*proof*: someone with write access to the database can recompute the chain. The final hash is printed at the end of each run so it can be noted elsewhere |
| D-004 | **Read-and-write file tools:** Milestone 1 ships `read_file` and `write_file`, both confined to the run workspace | Adopted from the alternative plan; previously `read_file` was M2 |
| D-005 | **First real model provider:** Claude through Anthropic's official Python SDK. The free OpenAI-compatible adapter (Ollama and others) follows in Milestone 2 | Live runs cost roughly $0.02 to $0.05 each and only happen with the owner's approval. Tests never call a paid API |
| D-006 | **License:** Apache-2.0. **Contributions:** Developer Certificate of Origin, with a `Signed-off-by:` line on every commit | |
| D-007 | **Alternative plan folder:** kept in `docs/alt-plan-from-project-thread/` as reference, to be deleted later once nothing in it is still needed | Deleting it requires the owner's go-ahead |
