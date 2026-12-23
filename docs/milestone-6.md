# Milestone 6: working with other agents and tools (A2A and HTTP)

> Status: **proposed** 2026-12-23, waiting for the owner's review. The parts that need no new dependency, can be
> tested offline and are easy to undo may be built meanwhile on the branch `m6-interop`, with the recommended
> answer to each open decision below. Nothing is merged into `main` before the review.

## Goal

Another program's agent can hand ORBIS a task, over the A2A protocol, and get back a checked result. It gets
no more power than the operator wrote down for it. Later, an ORBIS agent can also hand work to an outside agent.

## What the specifications say

Read on 2026-12-23. ORBIS follows these versions:

- **A2A 1.0** ([specification](https://a2a-protocol.org/latest/specification/),
  [what's new](https://a2a-protocol.org/latest/whats-new-v1/)).
  - An agent describes itself in an *Agent Card* at `/.well-known/agent-card.json` (§8.2, fields in §4.4).
  - Work goes in with `SendMessage` and comes back as a *Task* with a state and artifacts. `GetTask`,
    `ListTasks` and `CancelTask` belong to the core. Streaming, push notifications and the extended card can be
    left out, and then have fixed error codes (§3.1, §5.4).
  - Every request must be authenticated (§7.4). A caller must not learn that another caller's task exists
    (§3.3.2). Real deployments must use HTTPS (§7.1).
- **MCP 2026-07-28**, [Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http).
  - One address that takes POST; no sessions any more. Headers must match the message, or the answer is 400.
  - A server must check the `Origin` header and answer 403 if it is not allowed. On one's own computer it
    should listen on 127.0.0.1 only. It should require sign-in.
- **MCP [authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)** is
  optional. If offered over HTTP, it should be OAuth 2.1. A fixed token shared in advance is not described there.

The A2A pages contradict each other in a few places (for example, what a missing version header means). Where that
happens, ORBIS takes the stricter reading.

## Who may call, and what they can never reach

This comes first, because M6 is the first time ORBIS listens for others.

**Off by default.** Without an `a2a_server` section in the operator's policy there is no server. With it, the
operator still has to start one: `orbis a2a serve`.

```yaml
a2a_server:
  port: 8650
  callers:
    laptop-helper:                          # one entry for each program that may call
      token_env: ORBIS_A2A_LAPTOP_HELPER    # the environment variable that holds its token
      agents: {writer: agents/writer.yaml}  # all it can choose from
      max_runs: 20                          # until the server is stopped
      max_total_cost_usd: 1.00
```

| Rule | How |
|---|---|
| This computer only | The address 127.0.0.1 is fixed in the code. There is no setting to change it |
| No web pages | A request with an `Origin` header (a browser sends one) is refused, and so is any `Host` other than this server's own. This stops a web page from reaching the server through the browser |
| Sign-in on every request | A token for each caller, at least 32 characters, compared in constant time. It is read from the environment, never from a file or the command line, and never logged. The server doesn't start if one is missing, short, or shared by two callers |
| Limits for each caller | Number of runs and total cost. Each run's worst case is checked before it starts. One run at a time for the whole server |
| Limits on requests | Size, number of open connections, and time to send a request |
| Own tasks only | Asking for another caller's task gives the same answer as for one that doesn't exist |
| Every run on record | The trace says which caller sent it, and that the caller wrote the checks |

**An outside caller can never:** choose a model, tool, price, address or limit above the policy's; use an agent not
listed for it; use memory or teams; get a sensitive tool call approved; change a real folder; read a trace,
another run's files or the policy; or make ORBIS open a connection to an address it names. Project folders are
not available to A2A callers at all.

## What M6 builds

1. **The A2A server** (JSON-RPC form): the Agent Card, `SendMessage`, `GetTask`, `ListTasks`, `CancelTask`. A
   message carries one Task Contract as data, the same contract as for `orbis mcp serve`, and the same code runs
   it. Free text is refused with an explanation: without checks there is no "succeeded" to report.
2. **MCP over HTTP** for `run_task_contract`, with the same sign-in and limits, for tools that can't start a
   program.
3. **Handing work to an outside agent:** a sensitive tool for each agent the operator lists, with a budget, a
   fixed address, and results treated as untrusted data (T23).

## Build order

| Step | What | Now? |
|---|---|---|
| 0 | `a2a_server` in the policy, tokens, threat rows | Yes |
| 1 | The local HTTP server: address, sign-in, `Origin`/`Host`, size and time limits | Yes |
| 2 | Agent Card and the four operations, on top of the existing task service | Yes |
| 3 | Example, docs, and a test with a separate client program | Yes |
| 4 | MCP over HTTP | After decision 4 |
| 5 | Handing work to outside agents | After decision 5 |
| 6 | Access from other computers | After decision 6; not planned in detail |

## Exit test

1. **In CI, offline:** a separate client program finds the card, sends a task over A2A 1.0, and gets the checked
   result and its files.
2. **In CI:** every rule in the table above has a test that tries to break it.
3. **With other people's software:** the official A2A client library completes a task. *(Needs a download, so the
   owner's yes)*
4. **In CI:** an MCP client completes a task over HTTP. *(Step 4)*

## Threat model additions

| ID | Threat | Defence |
|---|---|---|
| T51 | **A web page in the owner's browser calls the local server** (also by pointing its own name at 127.0.0.1) | `Origin` and `Host` checks, before anything else is read; a token a web page doesn't have; no cookies |
| T52 | **Another program on this computer calls the server** | A token on every request; long tokens only; no hint about what was wrong. **Residual:** a program running as the same user can read the environment and files of that user anyway |
| T53 | **One caller reads or cancels another's tasks** | Tasks belong to a caller; for others they don't exist |
| T54 | **The server is overloaded** by huge, slow or many requests | Limits on size, time and open connections; one run at a time, others are refused, not queued |
| T55 | **An A2A caller tricks ORBIS into calling an address** | No push notifications; file links in messages are refused, never fetched |

## Status, 2026-12-23

Steps 0 to 3 are built on the branch `m6-interop`, with the recommended answers below:
[local_http.py](../src/orbis/local_http.py), [a2a_server.py](../src/orbis/a2a_server.py) and
[the example](../examples/a2a-server/README.md).

- **Exit test 1:** met, with a client program that uses nothing from ORBIS.
- **Exit test 2:** met, in `tests/test_a2a_server.py`.
- **Exit test 3:** met on 2026-12-23, by hand and not in CI. The official A2A client (`a2a-sdk` 1.4.1, Python
  3.13) read the card, sent a task and got `TASK_STATE_COMPLETED` with its file. It also fetched and listed the
  task, and turned this server's refusals (free text, an unknown task, cancelling a finished one, no token)
  into its own matching errors. It ran in a temporary environment that has been deleted; ORBIS doesn't depend
  on it.
- **Exit test 4:** not started; it waits for decision 4.

**Known limits.** Tasks are forgotten when the server stops (the runs stay in the run history). A program without a
token can still fill the 16 connections for up to 15 seconds at a time, so it can make callers wait. While a caller
waits for its answer, its connection stays open. Stopping the server cancels the running task before its next step.

## Open decisions

| # | Question | Recommendation |
|---|---|---|
| 1 | Approve this plan? | Yes |
| 2 | The HTTP server: Python's own, or FastAPI as the roadmap says? | **Python's own, for this computer only.** It needs no new dependency. Its documentation says it isn't meant for production, which is one more reason never to open it to a network. For decision 6, choose a real web server |
| 3 | Must the Agent Card also need the token? It names the operator's agents | **Yes.** The specification expects a card that anyone can read, so a client must be able to send the token for it too. Safer first; easy to loosen |
| 4 | Offer MCP over HTTP with a fixed token, although the specification only describes OAuth? | **Not now.** `orbis mcp serve` already works for tools on this computer. Do it together with decision 6 |
| 5 | Let ORBIS agents hand work to outside agents? | **Later, as its own step.** Task data leaves the computer, and the other side may cost money. First decide which agent you would want to use |
| 6 | Access from other computers? | **Not in M6.** It needs HTTPS, real sign-in (OAuth) and a real web server, and a mistake would be serious. Hard to undo once others rely on it |
| 7 | Free text instead of a Task Contract? | **Later.** It could work with tasks the operator prepares, with checks, where the caller fills in the text |
| 8 | Download the official A2A client library for exit test 3? | **Yes, in a separate environment,** not as a dependency of ORBIS |

## Out of scope

Streaming, push notifications, the extended card, signed cards, gRPC, and agent directories.
