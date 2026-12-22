# Milestone 2.5: ORBIS as an MCP server

> Status: **built and tested** (2026-12-22): steps 0 to 3 and exit tests 1 and 2 pass in CI. Exit test 3,
> trying it in Claude Code, is the owner's optional step. Approved 2026-12-22 with three changes (D-018). The owner chose on 2026-12-22 to
> build this before Milestone 3 (D-017). Last reviewed: 2026-12-22.

## Goal

Let other AI tools hand work to ORBIS without switching frameworks. Claude Code, an IDE assistant or
another agent starts ORBIS as an MCP server, then calls a single tool, **`run_task_contract`**. ORBIS runs
the task under the same rules as `orbis run` (the operator's policy, limits, independent verifiers, a
tamper-evident trace) and answers with the result.

Why now: ORBIS is public, and the [positioning review](positioning.md) (§7 item 4) found this the cheapest
way to lower the cost of trying it. People keep their current tools and call ORBIS when they want governed,
checked work.

In one picture:

```mermaid
sequenceDiagram
    participant C as Calling tool (e.g. Claude Code)
    participant S as orbis mcp serve
    participant H as ORBIS harness
    C->>S: tools/list
    S-->>C: run_task_contract (agents allowed by the operator)
    C->>S: tools/call run_task_contract {agent, task}
    S->>S: check the task strictly; check the session budget
    S->>H: run the task (policy, limits, verifiers, trace)
    H-->>S: status, checks, cost, run id, final hash
    S-->>C: the result (deliverables included, size-capped)
```

## Who decides what

This is the heart of the design. **The caller is untrusted.** The calling tool is usually driven by a
model, and that model may have read a malicious web page or file (prompt injection). So it is treated like
the author of a task file. It can ask, but it cannot widen anything.

| Who | Decides | How |
|---|---|---|
| **Operator** (you, when you add ORBIS to your tool's MCP settings) | Which agents exist, the model and endpoint each uses, ceilings, prices, project folders, MCP tools, a budget for the whole session | The policy file and the `orbis mcp serve` command line |
| **Caller** (the calling tool's model) | The task: objective, inputs, deliverables, verifiers, and which of the allowed agents runs it | The `run_task_contract` arguments, checked as strictly as a task file |
| **ORBIS** | Everything is checked in code; the run is recorded | The harness, unchanged |

## What the caller can and can't do

- It **picks an agent by name** from the operator's list. It can't send its own agent file, so it can't
  choose a model, an endpoint or tools the operator didn't allow.
- It **sends a Task Contract**, which is validated exactly like a task file (unknown fields are errors, the
  policy's ceilings apply, and a task can only narrow limits). The tool's input schema includes the Task
  Contract schema, so the calling model knows the format.
- **Sensitive tool calls are refused.** Approvals need a person at a terminal, and the server's terminal is
  the protocol itself. Asking the person through the calling tool (MCP "elicitation") is possible later,
  but the calling tool might approve automatically, so it is out of scope for now.
- **Project folders only if you list them for the server.** A caller can start from a project folder only
  if it is listed under `mcp_server.project_roots` in the policy. The default is none, because whatever a
  run reads can come back to the caller in its deliverables (T39).
- **A project-folder task never changes your real folder.** It works on a copy, as always. There is no
  `apply` tool: you review with `orbis diff` and apply yourself with `orbis apply`.
- **A whole-session budget:** besides each task's own limits, `orbis mcp serve` stops accepting runs once
  the session's total estimated cost or number of runs reaches the operator's limit. This stops a caller
  stuck in a loop (or tricked into one) from spending without end.
- **One run at a time.** A second call while one is running gets a clear "busy" answer.
- **Progress updates.** If the calling tool asks for them (an MCP progress token), ORBIS sends a short
  update as the run goes: each model step, each tool call, verification, the end.
- **Cancelling works.** If the calling tool cancels the request, ORBIS cancels the run, which ends
  `cancelled` in the trace. **A caller's timeout counts as a cancel:** when the calling tool gives up
  waiting it sends a cancel, so the run stops at its next step and is recorded as `cancelled`; if the
  calling tool simply closes the connection, ORBIS cancels the run the same way. A model call already
  under way finishes first (and is paid for), because ORBIS checks for a cancel between steps.

## What the caller gets back

- The status (`succeeded`, `failed`, `budget_exceeded`, ...) and each verifier's result. The caller wrote
  the verifiers, so it may see them; the agent doing the work still never does.
- **A plain statement that the caller wrote the verifiers**, so `succeeded` means the caller's own checks
  passed, not that ORBIS or the operator judged the work. The same statement is in the run's trace, so it
  travels with `orbis trace` and evidence bundles.
- Steps, tool calls, tokens, estimated cost, the run id and the final trace hash.
- The deliverable files' contents, capped in size and labelled as model output, and for a project task the
  list of changed files.
- Everything is also in your normal run history: `orbis trace <run-id>`, `orbis export <run-id>`, and so on.
  The trace records that the run came through the MCP server, plus the name the calling tool gave itself
  (labelled as unverified).

## Configuration (proposed)

A new optional section in the operator policy, so it is versioned and its hash is recorded in each run:

```yaml
orbis_policy: "1"
mcp_server:
  agents:                         # the only agents a caller can choose, by name
    writer: agents/writer.yaml
  max_runs: 20                    # per server session
  max_total_cost_usd: 1.00        # per server session, across all runs
  max_result_chars: 50000         # deliverables returned to the caller
  project_roots: []               # project_roots names a caller may use (default: none)
```

Started by the calling tool, for example in Claude Code:

```bash
claude mcp add orbis -- orbis mcp serve --policy /path/to/policy.yaml
```

`orbis mcp serve --script <file>` uses a scripted model instead, for free demos and tests.

## Build order

| Step | What | Proves |
|---|---|---|
| 0 | Groundwork: the `mcp_server` policy section and its validation; this plan's threat-model rows | Bad configurations are refused before anything starts |
| 1 | The protocol core: `orbis mcp serve` speaks MCP 2026-07-28 over stdio (`server/discover`, per-request version in `_meta`), with the 2025-11-25 `initialize` handshake for older clients; `ping`; `tools/list`; size limits; clean errors; nothing but protocol messages on stdout | Tested with ORBIS's own MCP client, in both protocol versions |
| 2 | `run_task_contract`: checking the input, picking the agent, running in the background, cancelling, the session budget, the busy answer, the result | Tests for each refusal and limit, and a scripted run end to end |
| 3 | Docs and an example: `examples/mcp-server/` (policy, agent, a script, setup for Claude Code); README section; threat model | The exit test below |

**As built:** step 0 `HarnessPolicy.mcp_server` (7baf34d); step 1 `src/orbis/mcp_server.py` (c9f7299); step 2
`src/orbis/serve.py` and `orbis mcp serve` (cd9b72a); step 3 [examples/mcp-server/](../examples/mcp-server/), the README and the threat
model. Tests: `tests/test_mcp_server.py` (protocol) and `tests/test_serve.py` (the tool, in-process and
as a real process with ORBIS's own client in both protocol versions). Details decided while building:

- The example agent comes from [hello-file](../examples/hello-file/agent.yaml); the example reuses its
  scripted model, so the free demo writes the FizzBuzz file whatever the task.
- A project folder the operator didn't list for callers is refused before any run, with a clear reason.
  The policy each served run records is narrowed the same way (only the listed project roots), so
  `orbis resume` of a served run needs that narrowed policy; `orbis diff` and `orbis apply` work as usual.
- A task the policy rejects counts as a run (it is recorded) but costs nothing.
- `python -m orbis` now works too, which the tests use to start the server.

The same standards as before: standard library only (**no new package**), tests for the failure paths,
docs in the same change, no test spends money or uses the network, CI green on Linux and Windows.

## Exit test

1. In CI: ORBIS's own MCP client starts `orbis mcp serve` with a scripted model and calls
   `run_task_contract` on the `hello-file` task: the run succeeds, the trace verifies, and the answer
   includes the deliverable. Done in both protocol versions.
2. In CI: each refusal works: unknown agent, invalid task, a limit above the policy ceiling, a sensitive
   tool, the session budget used up, a second call while busy, a cancelled call.
3. **Live, by you (optional, free):** add `orbis mcp serve --script ...` to Claude Code and ask it to use
   the tool. I can't click through Claude Code's settings for you, so this step is yours. I'll write exact
   instructions.

## Acceptance criteria

1. `orbis mcp serve` answers in MCP 2026-07-28 and in the 2025-11-25 handshake; anything else gets a clear
   protocol error.
2. stdout carries only protocol messages; diagnostics go to stderr.
3. A caller can choose only the operator's agents, and can't change a model, endpoint, price, project folder
   or MCP tool.
4. A task from a caller is validated exactly like a task file, and policy ceilings apply.
5. Sensitive tools are refused in served runs, and the refusal is in the trace.
6. The session's total cost and number of runs never exceed the operator's limits. The check uses each
   run's worst-case budget *before* it starts, not just what it spent.
7. One run at a time; a second call is refused, not queued.
8. Cancelling the call cancels the run.
9. Every served run is in the normal run history, with the MCP origin and the caller's self-reported
    name recorded.
10. No real folder is ever changed by the server.
11. A caller can use only the project folders listed under `mcp_server.project_roots`; none by default.
12. Every result and every served run's trace says the verifiers were written by the caller.
13. Progress updates are sent when asked for; a cancel, a caller's timeout or a closed connection cancels
    the run and the trace records it.
14. The README and the threat model describe all of this, including what isn't protected.

## Threat model additions (proposed)

| ID | Threat | Defence |
|---|---|---|
| T35 | **A prompt-injected caller** asks for something harmful | It can only send a Task Contract and pick an allowed agent; the policy bounds everything; no sensitive tools; no `apply` |
| T36 | **Spending in a loop:** a caller calls again and again | Session limits on runs and on total worst-case cost; one run at a time |
| T37 | **Protocol confusion:** stray output on stdout, huge or malformed messages | Only protocol messages on stdout; per-message size cap; strict parsing; unknown methods get standard errors |
| T38 | **A caller fakes its identity** | The caller's name is recorded but labelled unverified and never used for a decision |
| T39 | **Data leaves through returned deliverables:** a caller asks a task to read files from a project folder and copy them into a deliverable, which is sent back to it (and from there possibly to wherever the calling tool sends things) | No project folder unless the operator lists it under `mcp_server.project_roots` (none by default); files named like secrets are never copied into a workspace; returned text is capped by `max_result_chars`; every returned file is in the trace |

What it **cannot** protect: whatever the calling tool does with the answer, and anything the calling tool
can do on its own outside ORBIS. ORBIS governs only the work it is given.

## Explicitly out of scope

- Remote access (HTTP transport, sign-in). This server is local and started by your own tool. HTTP stays in
  M6, with A2A.
- A `recall_memory` tool (needs Milestone 3).
- Approvals through the calling tool (elicitation), running several tasks at once, and asynchronous "tasks".
- Applying changes to a real folder.

## Owner decisions (answered 2026-12-22, D-018)

1. **Approved,** with three changes, all included above: project folders only when listed under
   `mcp_server.project_roots` (none by default, T39); every result and trace says the caller wrote the
   verifiers; progress updates, with a caller's timeout cancelling and recording the run.
2. **Default session limits:** 20 runs and $1.00 per session. A real model can still only be used if the
   policy prices it, as today.

Sources: the protocol version was checked on 2026-12-22 against the MCP specification's changelog
(<https://modelcontextprotocol.io/specification/latest/changelog>) and the 2026-07-28 release post
(<https://blog.modelcontextprotocol.io/posts/2026-07-28/>).
