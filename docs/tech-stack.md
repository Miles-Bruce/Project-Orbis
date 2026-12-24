# Technology stack proposal

> Status: **approved** 2026-12-11 ([decisions.md](decisions.md)). Last reviewed: 2026-12-11.

The guiding rule: **add a technology only when the current milestone needs it.** Each choice below says
what it is, why we picked it, what we gave up, and when it enters the project.

## 1. Language: Python (recommended) vs TypeScript

| Criterion | Python | TypeScript |
|---|---|---|
| AI and agent ecosystem | Largest: official SDKs from every major model provider, MCP and A2A SDKs, evaluation and data tooling | Strong and growing; official SDKs exist for most providers, MCP and A2A too |
| Data and benchmark work (chunk store, embeddings, evaluation) | Excellent (standard library has hashing, SQLite, compression; numpy and friends when needed) | Weaker; more hand-rolling |
| Readability for a learning owner | Very readable, few symbols | Readable, but the type system and build tooling add concepts |
| Build tooling | None needed to run | Needs a compiler step and bundler choices |
| Web dashboard later | Possible, but not its strength | Excellent |
| Raw speed | Slower; hot paths (chunking) may need a native helper later | Faster for some workloads |
| Already on your machine | Python 3.13.2 ✔ | Node 22 ✔ |

**Recommendation: Python for the core runtime, library, and CLI.** It has the deepest agent and data
ecosystem, it is the language the original vision brief proposed, it is very readable, and the chunk store and
benchmarks benefit from it. If we build a web dashboard later (Milestone 5 or after), that part can use
TypeScript; it would talk to the Python core over an API, so the two never tangle.

**Trade-off accepted:** content-defined chunking in pure Python is slow (roughly tens of MB/s). If
benchmarks show this matters, we can add a small compiled helper later without changing the design.

**Minimum Python version: 3.11.** Python 3.10 reached end of life in October 2026. Supporting 3.11, 3.12,
3.13 and 3.14 covers almost every current installation, which serves "usable anywhere".

## 2. Milestone 1 dependencies (deliberately tiny)

| Dependency | Purpose | Why this one | Alternative considered |
|---|---|---|---|
| **pydantic** (v2) | Validate Task Contracts, Agent Genomes, tool arguments; export JSON Schema | The standard for typed validation in Python; generated JSON Schemas let *other languages* validate ORBIS files too (portability) | Hand-written validation: more code, more bugs |
| **PyYAML** | Read `.yaml` genome and task files | YAML is the most human-friendly format for these files, and the original vision brief used it. We use `safe_load` only, which cannot construct arbitrary objects | TOML (stdlib reader, but awkward for nested lists); JSON (no comments) |
| **backports.zstd** (added in M3, D-019; Python 3.11 to 3.13 only) | zstd compression for the memory store | The same API as Python 3.14's standard-library `compression.zstd` (PEP 784), so the code is identical on every version and the package disappears once 3.13 is dropped | `zstandard` (a different API); zlib (stdlib, but compresses worse and has no trained dictionaries) |
| **anthropic** (optional extra) | Talk to Claude | Official SDK (D-005); installed only with `pip install project-orbis[anthropic]` | Raw HTTP: more code to maintain |
| **Standard library** | `sqlite3` (state), `argparse` (CLI), `hashlib`, `json`, `pathlib`, `logging` | Zero install cost, stable for decades | |

Development-only tools (not shipped to users): **pytest** (tests), **ruff** (lint and formatting),
**mypy** (type checking).

Packaging: a standard `pyproject.toml` with the **hatchling** build backend. Works with plain
`pip install -e .` inside a virtual environment. [uv](https://docs.astral.sh/uv/) is a faster optional
tool that we will document but not require.

## 3. Which real model adapter comes first? (decided: A, see D-005)

Milestone 1 ships the **adapter interface**, a **scripted adapter** (replays pre-written responses; used by
tests and by a free offline demo; it is a second implementation of the interface from day one, which
keeps the interface honest), and **one real adapter**. Two good candidates:

| | A. Anthropic (Claude) native adapter | B. OpenAI-compatible adapter |
|---|---|---|
| Client library | Official `anthropic` Python SDK, installed as an optional extra | `httpx` HTTP client calling the widely copied `/chat/completions` format |
| Works with | Claude models | Ollama (free, local), LM Studio, vLLM, llama.cpp server, OpenAI, and many hosted providers |
| Tool-calling reliability | Very high | Varies a lot by model; small local models often call tools badly |
| Cost to try it | Paid API usage. A Milestone 1 example run is a few thousand tokens: roughly **$0.02 to $0.05 per run** at Claude Opus 5.5 list prices ($4 input / $20 output per million tokens) | **Free** with a local model, but needs Ollama installed and a capable machine; hosted providers are paid |
| Setup for you | An Anthropic account; sign in with `ant auth login` or set `ANTHROPIC_API_KEY` | Install Ollama and download a model (several GB) |

**Recommendation: A (Anthropic native) for Milestone 1**, because the first milestone is about proving a
*reliable* end-to-end loop, and a model that calls tools reliably removes a source of noise. **B follows
in Milestone 2**, proving provider independence with a completely different provider family and giving a
free local option. No real model is called by the test suite; tests use the scripted adapter and mocked
network traffic, so **no money is spent unless you explicitly run a live example.**

Either way, provider-specific code lives only in `src/orbis/models/<provider>.py`. The harness sees one
normalized shape: messages in; text, tool calls, token usage and stop reason out.

## 4. Persistence: SQLite now, PostgreSQL only when needed

| Option | Verdict |
|---|---|
| **SQLite** (Python standard library) | **Chosen for M1 to M5.** A single file, no server to install, transactional (state survives a crash), fast. Meets "simplest appropriate persistence layer". |
| PostgreSQL | Later, when ORBIS runs as a shared multi-user service or needs concurrent writers. The store module is the only code that touches SQL, so the move is contained. |
| JSON files | Rejected: no transactions, so a crash mid-write can corrupt state. |

Traces are stored as events in SQLite and can be exported to JSON Lines (one event per line) for
sharing and analysis.

## 5. Technologies deferred (and the milestone that would bring them in)

| Technology | Purpose | Earliest |
|---|---|---|
| MCP Python SDK | Remote MCP servers with sign-in (OAuth). Local stdio servers use ORBIS's own standard-library client (M2) | When remote servers are added (D-012) |
| `jsonschema` | Full checks of MCP tool arguments | **Added in M2** (D-012); versions pinned in `pylock.toml` |
| ~~`httpx`~~ | OpenAI-compatible adapter | Not needed: the M2 adapter uses Python's standard library (`urllib`), so it adds no dependency |
| `backports.zstd` (Python < 3.14) / `compression.zstd` (3.14+) | Chunk compression | M3 |
| Embedding model (local or API) | Semantic recall | M3 |
| `rich` | Live terminal trace view for the demo | M5 |
| Container sandbox (Docker or similar) | Running other languages, packages or commands (Python programs: [the sandbox](sandbox.md), M9) | Later, with extra hardening (containers alone are not a security boundary against hostile code) |
| FastAPI | HTTP API, A2A server endpoint | M6 |
| A2A Python SDK | Agent-to-agent interoperability (A2A v1.0) | M6 |
| OpenTelemetry | Export traces to standard observability tools | After M5 |
| Next.js dashboard | Web UI | Only if the terminal view proves insufficient |
| PostgreSQL + pgvector | Multi-user deployment, large vector search | Only when measured need appears |
| Queues, microservices, Kubernetes | Distributed execution | Not planned until real use demands it |

## 6. Quality tooling and CI

- **pytest** for unit and integration tests; failure paths are tested, not just the happy path.
- **ruff** for linting and formatting; **mypy** for type checks on `src/`.
- **GitHub Actions** workflow: run lint, types and tests on Python 3.11 to 3.14, on Linux, Windows and
  macOS. It is committed with Milestone 1 and starts running once the repository is pushed to GitHub.
  (We will not create or push to any remote without your go-ahead.)

## 7. License: Apache-2.0 (recommended) vs MIT

| | Apache-2.0 | MIT |
|---|---|---|
| Permissive (anyone can use, modify, sell) | Yes | Yes |
| **Explicit patent grant** from contributors | **Yes**, and it ends for anyone who sues over patents | No, silent on patents |
| Contribution terms | Built in (section 5: contributions are under the same license) | Not addressed |
| Length | Long | Very short |
| Common in AI infrastructure | Very (Kubernetes, TensorFlow, many agent frameworks; MCP and A2A ecosystems) | Very |

**Recommendation: Apache-2.0.** For a project that hopes for many outside contributors and company
adoption, the patent grant protects users and contributors. The original vision brief already named Apache-2.0
as the selected license, so this confirms that choice rather than changing it.

**Contributions:** we propose the lightweight **Developer Certificate of Origin (DCO)**: contributors add a
`Signed-off-by:` line to each commit to state they have the right to submit it. This avoids the friction
of a Contributor License Agreement (CLA).

**Copyright line:** "Copyright 2026 The Project ORBIS Authors", so no individual's name is required.

## 8. Naming

- Official name (D-015): written out in full only at the top of the [README](../README.md); everywhere else
  says "ORBIS". A test checks this.
- Python import name: `orbis`. CLI command: `orbis`.
- Distribution name (what `pip install` uses): `project-orbis`.
- **Checked on 2026-12-16:** `project-orbis` has no project on the Python Package Index (PyPI), and nor do
  `orbis-agents`, `orbis-harness` or `orbis-ai`. Plain `orbis` is taken by an unrelated package. A name
  is only certain once it is registered, and nothing has been registered. That unrelated `orbis` package
  may also install a module named `orbis`; if it does, the two can't be installed side by side.
- **Not checked:** domains and trademarks. Not affiliated with Orbis International or the FDA's Project
  Orbis (README).
