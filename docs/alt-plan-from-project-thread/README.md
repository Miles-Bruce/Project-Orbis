# Project ORBIS — Planning Package

**OPEN-SOURCE AGENT UNIVERSE** · *One world. Infinite possibilities.*

Status: **plan only, nothing implemented yet.** Written 2026-12-10 from the Master Context brief.
Every technology choice here is a recommendation waiting for owner approval, not a decision.

## Repository baseline (what exists today)

The folder `Project-Orbis` was inspected on 2026-12-10:

- It was **empty**: no source files, no README, no LICENSE, no dependency files.
- It is **not a git repository** yet, so there is no history to preserve.
- Nothing conflicts with the plan below. Everything in Milestone 1 is new work.

Missing relative to Milestone 1: everything (package, contract, runtime, tool, adapter, storage,
traces, verifier, tests, CI, README, LICENSE).

## Documents in this package

| # | Document | What it answers |
|---|----------|-----------------|
| 1 | [01-architecture.md](01-architecture.md) | How the pieces fit, with diagrams |
| 2 | [02-tech-stack.md](02-tech-stack.md) | Which tools/libraries, and why, in plain language |
| 3 | [03-threat-model.md](03-threat-model.md) | What can go wrong security-wise and how we stop it |
| 4 | [04-roadmap.md](04-roadmap.md) | The phased order of work |
| 5 | [05-milestone-1.md](05-milestone-1.md) | Exact scope and acceptance criteria for the first build |
| 6 | [06-interoperability.md](06-interoperability.md) | Working with outside tools (MCP) and outside agents (A2A) |
| 7 | [07-tiny-pieces-memory.md](07-tiny-pieces-memory.md) | The signature lossless "tiny pieces" memory design |

## Decisions the owner needs to make before code starts

1. **Approve the plan** (or tell us what to change).
2. **First real model provider.** Recommended: a *fake scripted model* for all tests (free, deterministic)
   plus **one real adapter for any OpenAI-compatible endpoint**, which covers free local models through
   Ollama or LM Studio. Paid providers (Anthropic, OpenAI, Google) come next as small adapters, and
   only with your approval because they cost money.
3. **Git and GitHub.** Recommended: `git init` this folder now and create a private GitHub repo
   `project-orbis`; make it public later once Milestone 1 is solid.
4. **Python on your Windows machine.** Milestone 1 targets Python 3.12+, installed and managed by `uv`.

## Principles carried from the brief (non-negotiable)

Harness before multiplication · bounded autonomy · verification before completion · observable by
default · privacy by design · provider-agnostic · security enforced in code, not prompts ·
incremental engineering · never claim a capability that is only planned.
