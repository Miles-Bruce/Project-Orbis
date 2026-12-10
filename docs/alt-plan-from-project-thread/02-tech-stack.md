# 02 — Recommended Tech Stack

Rule from the brief: **fewest dependencies possible.** Each choice below says what it is, why, what we give
up, and when we would change it.

## Milestone 1 (what gets installed now)

| Need | Recommendation | Why (plain language) | Trade-off | Revisit when |
|------|----------------|----------------------|-----------|--------------|
| Language | **Python 3.12+** | Largest ecosystem for AI agents, model SDKs, MCP/A2A SDKs and evaluation tools. Readable for a learner. | Slower than Go/Rust; packaging can be messy. | A hot path (e.g. memory chunking) proves too slow → write that one piece in Rust later. |
| Env & packages | **uv** | One fast tool installs Python, creates the environment, and writes a lock file with exact versions + hashes. | Newer than pip/poetry. | Unlikely. |
| Data shapes | **Pydantic v2** | Turns the Task Contract and tool inputs into strict, validated objects and produces **JSON Schema** automatically, the same format MCP uses for tools. | One dependency. | Never; it's the backbone. |
| Persistence | **SQLite** (built into Python) | A single file, zero setup, survives restarts, supports transactions. Perfect for one machine. | One writer at a time; not for many servers. | Many concurrent agents or a hosted service → **PostgreSQL**, with the same table design. |
| Traces | **SQLite events table + JSONL export**, field names compatible with **OpenTelemetry** | Readable, queryable, no extra servers. OTel-style names mean we can later stream to standard tools (Jaeger, Grafana, Langfuse). | No fancy UI yet. | Dashboard phase. |
| HTTP to models | **httpx** | One small, well-known library; we talk to providers directly so no vendor SDK becomes part of the core. | We write a bit more adapter code ourselves. | If a provider feature is only practical via its SDK, that SDK goes *inside that one adapter* only. |
| CLI | **Typer** (or stdlib argparse) | Friendly `orbis run / status / trace / cancel / resume` commands with help text. | Small dependency. | — |
| Config & secrets | **Environment variables + `.env` (git-ignored)**, `.env.example` committed | Keys never enter code or git. | Manual setup per machine. | OS keychain / secret manager later. |
| Tests & quality | **pytest, ruff, mypy** (strict on core) | Tests prove behaviour; ruff catches mistakes and formats; mypy catches type errors. | A little setup. | — |
| CI | **GitHub Actions** (Linux + Windows) | Every change is tested automatically; Windows matters because you develop on Windows. | Free minutes are limited for private repos. | — |
| License | **Apache-2.0** | Already chosen in the brief. | — | — |

Total runtime dependencies for M1: **pydantic, httpx, typer** (plus dev tools). That's it.

## Model providers

| Option | Cost | Role in M1 |
|--------|------|-----------|
| **FakeModel** (scripted responses) | Free | All automated tests. Deterministic, offline. |
| **OpenAI-compatible adapter** | Free with local models (Ollama, LM Studio, llama.cpp server); paid if pointed at a hosted API | The one real adapter in M1. One adapter covers many providers. |
| Anthropic / Google / others | Paid | Small separate adapters in Phase 2, only with approval. |

The adapter interface is tiny: `generate(messages, tools, limits) -> ModelTurn` where `ModelTurn` holds
text, tool-call requests, and token usage. Provider quirks stay inside the adapter.

## Deliberately NOT in Milestone 1

| Technology | Why not yet |
|-----------|-------------|
| FastAPI / web server | No one needs a network API until there is a dashboard or remote client. A server also adds attack surface. |
| PostgreSQL, pgvector | SQLite does the job for one machine. Same schema migrates later. |
| Docker sandbox | M1 has no tool that executes code. The only tool writes text inside one folder. Docker arrives with the first code-running tool (Phase 2), and even then it is one layer of defence, not a guarantee. |
| Vector DB, embeddings | Belongs to the memory milestone. |
| Agent frameworks (LangChain, LangGraph, CrewAI, AutoGen, etc.) | They would make *their* harness our harness. ORBIS's value is the harness itself, so we keep it small and owned. We can interoperate with them later via MCP/A2A. |
| Queues, Kubernetes, microservices | No evidence of need. |
| Next.js dashboard | Phase 3, once there are traces worth looking at. |

## Later phases (direction, not commitments)

- **Memory (M2):** BLAKE3 hashing, zstandard compression, FastCDC-style chunking, SQLite + file blobs;
  embeddings via the same provider-adapter idea; sqlite-vec or pgvector for search.
- **Interop (M3/M5):** official MCP Python SDK (spec 2026-07-28) and official A2A Python SDK (spec v1.0).
- **Isolation (Phase 2+):** rootless containers with no network by default, read-only base image,
  CPU/memory/time limits; consider gVisor or Firecracker-style microVMs for untrusted code.
- **Service (Phase 3):** FastAPI + server-sent events, Postgres, Next.js dashboard.
