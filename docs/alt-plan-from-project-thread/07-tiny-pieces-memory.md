# 07 — Signature Memory: "Tiny Pieces" (lossless, deduplicated, rebuildable)

Status: design proposal for Milestone 2. Nothing built yet. No performance numbers exist yet; the ones
we eventually publish must come from the benchmark plan in §6.

## 1. The idea in plain language

Everything an agent remembers is cut into **small pieces**. Each piece is named by a fingerprint of its
own content (a hash). If two documents share a paragraph, that paragraph is stored **once**. Pieces are
**compressed**. A small "recipe" (manifest) lists which pieces, in which order, rebuild the original, and
the rebuilt file is checked against its original fingerprint, so rebuilding is **exact, byte for byte**.

On top of that sits a **meaning layer**: short summaries and search vectors that help agents find the
right pieces quickly. The meaning layer is allowed to be approximate; the pieces underneath are always
the exact truth, and every summary points back to the exact pieces it came from.

## 2. Honest positioning

Content-defined chunking, content addressing, and dedup are **proven, well-known techniques** (used by
backup tools like restic and borg, by casync, and in spirit by git). ORBIS does not claim to invent them.
The signature contribution is the **combination for agents**:
1. exact, verifiable recall (no "the summary said so"),
2. a semantic layer that is always traceable to source bytes,
3. provenance, scopes, and validation status on every item,
4. privacy-safe deletion,
5. published, reproducible benchmarks including where it loses.

## 3. Architecture

```mermaid
flowchart TB
    IN[Input: file, trace, message, artifact] --> N[Normalize metadata<br/>keep raw bytes untouched]
    N --> CDC[Content-defined chunking<br/>FastCDC-style, avg ~4 KiB]
    CDC --> H[Hash each chunk<br/>BLAKE3 → chunk id]
    H --> D{Already stored<br/>in this scope?}
    D -->|yes| REF[Add reference only]
    D -->|no| Z[Compress<br/>zstd, optional trained dictionary]
    Z --> ENC[Encrypt with scope key<br/>private/project scopes]
    ENC --> CS[(Chunk store)]
    REF --> MAN
    CS --> MAN[Manifest = ordered chunk ids<br/>+ Merkle root + provenance]
    MAN --> MS[(Manifest store)]

    MAN --> SEM[Semantic layer]
    SEM --> SUM[Summaries per doc/section<br/>each cites chunk ids]
    SEM --> EMB[Embeddings per chunk/section]
    SUM & EMB --> IDX[(Search index)]

    Q[Agent query] --> IDX --> HIT[Ranked hits → chunk ids]
    HIT --> RB[Rebuild exact text from chunks<br/>verify hashes]
    RB --> CTX[Into agent context]
```

### Layers
| Layer | Lossless? | Content | Purpose |
|-------|-----------|---------|---------|
| L0 Chunk store | **Yes** | Compressed, hashed pieces | Single source of truth |
| L1 Manifests | **Yes** | Ordered chunk lists, Merkle root, size, media type | Exact rebuild + integrity proof |
| L2 Provenance | Yes | Source, author/agent, time, scope, validation status, version | Trust & governance |
| L3 Semantic | **No (by design)** | Summaries, keywords, embeddings, each citing chunk ids | Fast finding, small context |

### Key mechanisms
- **Content-defined chunking**: boundaries are chosen by a rolling hash of the content, so inserting a
  sentence changes only nearby pieces instead of shifting every piece after it. This is what makes
  dedup work across *edited versions*, not just identical copies.
- **Exact rebuild check**: rebuild → hash → compare to the manifest's root. Any mismatch is an error,
  never silently returned.
- **Text-aware option**: for prose and code, also try boundaries at paragraph/function edges; benchmark
  whether it beats plain CDC.
- **Deletion**: reference counting + garbage collection; for private data, each scope has its own
  encryption key, and deleting the key makes its pieces unreadable everywhere (crypto-shredding).
- **Privacy**: dedup happens **only within one scope**, never across users or into collective memory, so
  dedup cannot leak "someone else stored this file" (threat T17).
- **Storage**: SQLite for manifests/provenance/index; packed blob files for chunks. No new servers.

## 4. Interface sketch (for M2)

```text
put(bytes, scope, provenance) -> manifest_id
get(manifest_id) -> exact bytes (hash-verified)
search(query, scope, k) -> [hits with chunk ids + summary + score]
expand(hit) -> exact source text
forget(manifest_id | scope) -> deletion report
stats(scope) -> logical bytes, stored bytes, dedup ratio, compression ratio
```

## 5. Correctness guarantees and tests
- Property-based tests (Hypothesis): for random bytes and random edits, `get(put(x)) == x` always.
- Corruption tests: flip a byte in a stored chunk → `get` fails loudly.
- Empty files, 1-byte files, huge files, binary data, Unicode edge cases, Windows/Unix line endings
  (bytes preserved exactly, never "normalized").
- Deletion tests: after `forget`, data is unrecoverable and other manifests sharing chunks still rebuild.

## 6. Honest benchmark plan

**Datasets** (public, versioned, reproducible): (a) a git repository's history checked out at many
commits, (b) a public chat/conversation corpus, (c) documentation sites with many versions, (d) ORBIS's own
run traces, (e) random/incompressible data as a worst case.

**Baselines**: raw size; whole-file zstd (same level); gzip; fixed-size chunking + dedup; git's packfiles
where applicable; for retrieval, naive fixed-size chunk RAG.

**Metrics**
| Metric | Meaning |
|--------|---------|
| Rebuild exactness | % of objects rebuilt byte-identical. Must be **100%**; anything less is a bug. |
| Storage ratio | stored bytes ÷ raw bytes, split into dedup gain and compression gain |
| Ingest / rebuild throughput | MB/s on a stated machine |
| Rebuild latency | p50/p95 per object size |
| Retrieval quality | recall@k and MRR on a labelled question set vs baseline RAG |
| Context efficiency | tokens sent to the model for the same answer quality |
| Summary faithfulness | share of summary claims supported by the cited chunks |

**Honesty rules**
1. Publish the scripts, dataset versions, machine specs and raw results.
2. Report losses: on unique, already-compressed or random data, dedup gives ~nothing and overhead may make
   it *worse* than plain zstd. Say so.
3. Never describe L3 (semantic) as lossless.
4. Never mix "compression ratio" and "dedup ratio" into one flattering number without the breakdown.
5. Every published claim links to the benchmark run that produced it.

## 7. Open questions for M2
- BLAKE3 (faster, needs a dependency) vs SHA-256 (built in). Benchmark both.
- Target chunk size per data type (smaller = better dedup, more overhead).
- Embedding model choice must go through the provider adapter (local option for zero cost).
