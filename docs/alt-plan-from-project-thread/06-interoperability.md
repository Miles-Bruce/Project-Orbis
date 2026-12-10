# 06 — Interoperability: External Tools (MCP) and External Agents (A2A)

Goal: ORBIS should work with **any** external agent or tool that speaks an open standard, without letting
outsiders bypass ORBIS governance.

## 1. Current standards (verified 2026-12-10)

| Standard | Current version | Steward | What it connects |
|----------|-----------------|---------|-----------------|
| **Model Context Protocol (MCP)** | spec **2026-07-28** | Agentic AI Foundation (Linux Foundation) | An agent ↔ tools, data and prompts |
| **Agent2Agent (A2A)** | **v1.0** (finalized 2026-03-12) | Agentic AI Foundation (moved there Aug 2026; originally Google, then Linux Foundation) | An agent ↔ another agent |

They complement each other: **MCP = how an agent uses tools; A2A = how agents delegate to each other.**

### MCP 2026-07-28 — what matters for ORBIS
- **Stateless core**: no initialize handshake or session id; each request carries version, client identity
  and capabilities. Easier to proxy and to put a policy gateway in front of.
- Streamable HTTP requests carry `Mcp-Method` / `Mcp-Name` headers, so a gateway can allow/deny/rate-limit
  per tool without parsing bodies.
- Server→client requests (elicitation etc.) use **Multi Round-Trip Requests** (`input_required` then retry).
  This maps neatly onto ORBIS's `INPUT_REQUIRED` state.
- Long-running work: **Tasks extension** (`io.modelcontextprotocol/tasks`).
- Auth: OAuth with mandatory issuer (`iss`) validation; **Client ID Metadata Documents** preferred over
  Dynamic Client Registration (DCR now deprecated).
- Deprecated: Roots, Sampling, Logging; legacy HTTP+SSE transport. **ORBIS will not build on deprecated parts.**

### A2A v1.0 — what matters for ORBIS
- Discovery via an **Agent Card** at `/.well-known/agent-card.json` (skills, endpoints, auth); **signed
  Agent Cards** for cryptographic identity.
- Three equivalent bindings: JSON-RPC, gRPC, HTTP+JSON. Requests send `A2A-Version: 1.0`.
- Task states: SUBMITTED, WORKING, INPUT_REQUIRED, AUTH_REQUIRED, COMPLETED, FAILED, CANCELED, REJECTED.
- Updates by polling, server-sent-event streaming, or webhooks (refuse private-IP webhook targets).
- Agents delegate without sharing internal memory (fits ORBIS privacy scopes).

## 2. How ORBIS stays "interop-ready" from Milestone 1 (no protocol code yet)

| M1 design choice | Why it pays off later |
|-----------------|----------------------|
| Tool inputs/outputs defined as **JSON Schema** | Identical to MCP tool definitions → wrap either direction with no translation. |
| Run states **named like A2A task states** | ORBIS tasks can be exposed as A2A tasks directly. |
| Task Contract has id / parent id / artifacts / messages with typed parts | Maps to A2A Task, Message, Part, Artifact. |
| Every external thing passes through the **policy engine** | MCP tools and A2A agents become just more governed capabilities. |

## 3. Target architecture (M3 and M5)

```mermaid
flowchart LR
    subgraph ORBIS
        A[ORBIS agent] --> POL[Policy engine<br/>capabilities · budgets · approvals]
        POL --> REG[Tool registry]
        POL --> AREG[Agent registry]
        REG --> LT[Local tools]
        REG --> MCPC[MCP client adapter]
        AREG --> LA[Local agents]
        AREG --> A2AC[A2A client adapter]
        MCPS[MCP server facade] --> POL
        A2AS[A2A server facade<br/>signed Agent Card] --> POL
    end
    MCPC <-->|MCP 2026-07-28| XT[(External MCP servers)]
    A2AC <-->|A2A v1.0| XA[(External agents:<br/>any framework/vendor)]
    XC[(External MCP clients<br/>e.g. IDEs, other agents)] --> MCPS
    XB[(External A2A agents)] --> A2AS
```

### Inbound vs outbound

| Direction | MCP | A2A |
|-----------|-----|-----|
| **ORBIS uses outsiders** (M3 / M5) | MCP client: each approved server's tools appear in the registry, namespaced (`mcp.<server>.<tool>`), with capabilities granted per server | A2A client: allow-listed external agents appear as delegation targets with their own budgets |
| **Outsiders use ORBIS** (M5) | MCP server facade exposes selected ORBIS tools/skills | A2A server facade publishes a signed Agent Card for selected ORBIS agents |

## 4. Interop-specific security rules
1. External tool descriptions and outputs are **untrusted data** (tool-poisoning defence).
2. MCP tool definitions are **hashed when approved**; any change requires re-approval (rug-pull defence).
3. External agents are allow-listed by domain + signing key; unsigned cards are refused by default.
4. Outbound calls go through the policy engine with per-peer budgets and timeouts; inbound requests get
   their own Task Contract and never run with the owner's private memory scope.
5. No private-network targets for webhooks/callbacks (SSRF).
6. Use the **official SDKs** (Python) to avoid re-implementing auth and framing bugs; pin versions.

## Sources
- [MCP 2026-07-28 release post](https://blog.modelcontextprotocol.io/posts/2026-07-28/)
- [MCP spec changelog](https://modelcontextprotocol.io/specification/latest/changelog)
- [A2A v1.0 builder's guide (AAIF)](https://aaif.io/blog/a2a-v1-0-a-builder-s-guide-part-1-discovery-tasks-and-clients)
- [Linux Foundation: A2A first-year announcement](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year)

Specs move fast: re-verify both versions at the start of M3 and M5.
