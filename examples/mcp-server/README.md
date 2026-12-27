# ORBIS as an MCP server

`orbis mcp serve` lets another AI tool, such as Claude Code, an IDE assistant or another agent, hand a task
to ORBIS. The calling tool starts ORBIS in the background and calls one tool, `run_task_contract`, with an
agent name and a Task Contract. ORBIS runs it under [policy.yaml](policy.yaml), checks the result with the
verifiers in the task, and answers.

| Rule | How |
|---|---|
| The caller picks only your agents | `mcp_server.agents` in the policy; it can't send its own agent file, model or endpoint |
| Its task is checked like a task file | Unknown fields are errors; the policy's ceilings apply |
| No project folders unless you list them | `mcp_server.project_roots` (none here), because what a run reads can come back in its deliverables |
| Nobody can approve sensitive tools through it | They are refused, and the trace says why |
| A whole-session budget | At most 20 runs and $1.00 per session here; each run's worst case is checked first |
| Your real folders never change | Project tasks work on a copy; there is no apply tool |
| "succeeded" means the caller's checks passed | The caller writes the verifiers; every answer and trace says so |

## Try it with ORBIS's own client (free, offline)

The tests do this: [tests/test_serve.py](../../tests/test_serve.py) starts `orbis mcp serve` with a
scripted model and calls `run_task_contract` with the [hello-file](../hello-file/task.yaml) task, in both
MCP protocol versions.

## Try it in Claude Code (free, offline)

Run these from the repository's top folder, in a terminal where ORBIS is installed (see the main
[README](../../docs/guide.md#install)). Use full paths: Claude Code starts the server from its own folder.

1. Add the server to Claude Code, using the scripted model so nothing is spent:

   ```bash
   # macOS/Linux:
   claude mcp add orbis -- "$PWD/.venv/bin/python" -m orbis --state-dir "$PWD/.orbis" mcp serve \
     --policy "$PWD/examples/mcp-server/policy.yaml" --script "$PWD/examples/hello-file/script.yaml"
   ```

   ```powershell
   # Windows (PowerShell):
   claude mcp add orbis -- "$PWD\.venv\Scripts\python.exe" -m orbis --state-dir "$PWD\.orbis" mcp serve `
     --policy "$PWD\examples\mcp-server\policy.yaml" --script "$PWD\examples\hello-file\script.yaml"
   ```

2. Start Claude Code and ask it, for example: *"Use the ORBIS run_task_contract tool with the writer agent
   to run the task in examples/hello-file/task.yaml."* Claude Code normally asks you before it uses a new tool.
3. ORBIS answers with the status, the verifier results, the cost, the run id and `fizzbuzz.txt`. Look at
   the run with `orbis trace <run-id>`. Its first line says the task came through the MCP server and that
   the caller wrote the verifiers.
4. To remove it: `claude mcp remove orbis`.

The scripted model always gives the same replies (it writes the FizzBuzz file), so any other task will
fail its own checks. That's the honest result. To use a real model, leave out `--script`. The agent's
model must then be allowed and priced by your policy, as for `orbis run`, and every run is limited by the
session budget.

## Good to know

- **Progress:** if the calling tool asks for progress updates, ORBIS sends one for each model step, each
  tool call, verification and the end.
- **Cancelling and timeouts:** if the calling tool cancels, or gives up waiting (its timeout), or closes
  the connection, ORBIS cancels the run before its next step and records it as `cancelled`. A model call
  that's already under way finishes first, and is paid for. A cancel that arrives after the run ended is
  recorded too.
- **One task at a time** per session; a second call while one runs gets a "busy" answer.
- **Runs are in your normal history** (`--state-dir`), so `orbis status`, `orbis trace`, `orbis diff` and
  `orbis export` all work on them.
- **The name the caller gives itself is recorded but unverified.** ORBIS never uses it for a decision.
