# The "tiny pieces" memory store

> Status: **proposed design**, scheduled for Milestone 3. Nothing here is implemented yet.
> The Milestone 3 plan, [milestone-3.md](milestone-3.md) (approved, D-020), narrows it: no summaries, embeddings or
> collective scope in M3, and local or generated benchmark corpora. Last reviewed: 2026-12-22.

## 1. What it is, in plain language

Imagine storing a library by tearing every book into small pieces, keeping **only one copy of any piece
that appears more than once**, shrinking each piece, and writing down a recipe for every book: "piece 17,
then piece 4, then piece 92 ...". To read a book you follow its recipe, and you get back **exactly** the
original, byte for byte.

On top of that, ORBIS keeps short summaries and "meaning fingerprints" (embeddings) of the pieces, so an
agent can ask *"what do we know about authentication?"* and get back the relevant parts **without loading
the whole library**.

Two layers, two different promises:

| Layer | Promise | Lossy? |
|---|---|---|
| **Storage layer** (chunks + recipes) | Rebuilds the original *exactly*, and proves it with a hash check | **No, lossless** |
| **Semantic layer** (summaries + embeddings) | Helps agents find and understand content cheaply | **Yes**, and always labelled as such. It points back to the exact bytes. |

## 2. Honest limits (read this before the marketing)

These are mathematical facts, not engineering shortcomings:

1. **No lossless method can shrink every input.** There are more possible files of length *N* than of any
   shorter length, so some inputs must stay the same size or grow (the "pigeonhole principle").
2. **Random or encrypted data does not compress.** Expect roughly 0% savings, plus a small overhead for the
   index.
3. **Already-compressed formats barely shrink**: JPEG, PNG, MP4, MP3, ZIP, DOCX, most PDFs. Expect close to
   0%.
4. **Deduplication only helps when content repeats**: many versions of the same document, copied
   boilerplate, the same file stored by several agents, repeated logs. One unique novel stored once gets
   compression savings only.
5. **Tiny pieces cost overhead.** Every piece needs a 32-byte ID and an index row. Pieces that are too small
   can make the store *bigger* than the original. Piece size is a trade-off we will measure, not guess.
6. **A compact archive format (for example `tar` + `zstd`) can beat us on raw size** for a single snapshot,
   because it compresses everything as one stream. The chunk store's advantages are different: dedup
   *across time and across sources*, random access to any part, exact rebuild of any single item, and
   cheap semantic recall. Our benchmarks will compare against that strong baseline and report when we lose.

**ORBIS will only ever publish savings numbers produced by the benchmark suite in §8, with the corpus,
settings, and baseline named next to the number.**

## 3. Ingest pipeline

```mermaid
flowchart TB
    in["Input bytes<br/>(file, message, tool output)"] --> scope{"Which scope?<br/>private / project / collective"}
    scope --> cdc["Content-defined chunking<br/>(FastCDC-style rolling hash)<br/>min 2 KiB, avg 8 KiB, max 64 KiB (tunable)"]
    cdc --> h["SHA-256 of each chunk<br/>= chunk ID"]
    h --> seen{"Chunk ID already in<br/>this scope's store?"}
    seen -- yes --> inc["Increment reference count"]
    seen -- no --> z["Try zstd compression<br/>(optionally with a trained dictionary)"]
    z --> smaller{"Smaller than raw?"}
    smaller -- yes --> putz["Store compressed"]
    smaller -- no --> putr["Store raw<br/>(never expand data)"]
    inc --> man
    putz --> man
    putr --> man["Write manifest (the recipe):<br/>ordered chunk IDs, offsets,<br/>total length, whole-input SHA-256,<br/>provenance"]
    man --> sem["Queue for semantic layer<br/>(optional, may cost money)"]
```

### Why "content-defined" chunking instead of fixed-size pieces?

With fixed 8 KiB pieces, inserting one byte at the start of a file shifts every later piece, so *nothing*
dedups against the old version. Content-defined chunking picks cut points based on the content itself
(a rolling hash hits a pattern), so an insertion only changes the pieces next to it. This is the same idea
used by mature backup tools such as restic and borg.

### Why SHA-256 for chunk IDs?

It is a standard, well-reviewed cryptographic hash, built into Python, and the chance of two different
chunks colliding is astronomically small. A faster hash (BLAKE3) can be evaluated later via the benchmark
suite; the manifest records which hash algorithm was used so the format can evolve.

### Why zstd, and why dictionaries?

zstd is fast and compresses well, and it is in the Python standard library from Python 3.14
(`compression.zstd`, PEP 784). On Python 3.11 to 3.13 we use the `backports.zstd` package. Small pieces
compress poorly on their own because each starts with no "memory" of similar text. zstd can be **trained
on samples** to produce a shared dictionary, which recovers much of that loss. Dictionaries are stored,
versioned, and referenced by ID from each chunk, so old chunks always remain readable.

## 4. Rebuild (exact restore)

```mermaid
sequenceDiagram
    participant A as Caller
    participant S as Chunk store
    A->>S: rebuild(manifest_id)
    loop each chunk ID in order
        S->>S: read + decompress (with size cap)
        S->>S: SHA-256(chunk) == chunk ID ?
    end
    S->>S: SHA-256(whole output) == manifest hash ?
    alt all hashes match
        S-->>A: exact original bytes
    else any mismatch
        S-->>A: error: corruption detected (never return wrong data)
    end
```

Rebuild is streamed, so restoring a large file does not need it all in memory.

## 5. Storage format (first version)

SQLite first: one file, no server, transactional, and fast for small blobs. Pack files on disk can be
added later if benchmarks show SQLite becoming the bottleneck.

| Table | Key columns |
|---|---|
| `chunks` | `scope`, `chunk_id` (SHA-256), `codec` (raw / zstd), `dict_id`, `raw_len`, `stored_len`, `data`, `refcount` |
| `manifests` | `manifest_id`, `scope`, `name`, `total_len`, `sha256`, `hash_algo`, `chunker_params`, `created_at`, `source`, `owner` |
| `manifest_chunks` | `manifest_id`, `seq`, `chunk_id`, `offset` |
| `dictionaries` | `dict_id`, `scope`, `data`, `trained_at` |
| `semantic_units` | `unit_id`, `manifest_id`, `byte_start`, `byte_end`, `kind`, `summary`, `summary_model`, `source_sha256`, `status` |
| `embeddings` | `unit_id`, `model`, `dim`, `vector` |

## 6. Scopes, privacy, and the dedup side channel

ORBIS has three memory scopes (from the [vision](vision.md)): **private**, **project**, **collective**.

**Deduplication happens only within one scope.** This is a deliberate security choice. If chunks were
shared across users, an attacker could store a guessed document and watch whether it was "already there"
(it uploads instantly or uses no new space), and so learn whether *someone else* holds that document. This
is a known attack on deduplicating storage. Keeping each scope's chunks separate removes it, at the cost of
some savings.

Rules:

- Private data never enters the project or collective scope implicitly. Copying requires an explicit,
  traced action.
- Collective scope accepts only content that has been explicitly published, reviewed, and given
  provenance (who, when, from what source, validation status).
- **Forget** removes a manifest, decrements reference counts, deletes chunks that reach zero, deletes the
  linked semantic units and embeddings, and compacts the database file (`VACUUM` with SQLite's
  `secure_delete` setting) so deleted bytes do not linger.

## 7. Semantic layer

The storage layer cuts where the rolling hash says. The semantic layer cuts where *meaning* changes:
paragraphs, headings, functions. The two are separate and linked by **byte ranges** into the manifest, so
a summary can always point at the exact original text.

```mermaid
flowchart LR
    m["Manifest<br/>(exact bytes)"] --> units["Semantic units<br/>(sections, paragraphs,<br/>code symbols)"]
    units --> sum["Unit summaries"]
    sum --> doc["Document summary"]
    doc --> coll["Collection summary"]
    units --> emb["Embeddings"]
    q["Agent query"] --> emb
    emb -- "top matches" --> res["Return: summaries +<br/>byte-range pointers"]
    res -- "need detail?" --> m
```

- **Summaries** are produced by a model through the same provider-agnostic adapter interface, so they cost
  tokens. They are optional and budgeted. Each one records the model, prompt version, and source hash; if
  the source changes, the summary is marked stale.
- **Embeddings** come from an embedding adapter (a local open model or a provider API). The first version
  stores vectors in SQLite and searches by brute force, which is fine up to roughly 100k units. A vector
  index (`sqlite-vec`, or `pgvector` if we move to PostgreSQL) is added only when benchmarks show a need.
- **Retrieved content is untrusted.** Anything recalled is placed in the agent's context as data, never as
  instructions (see [threat-model.md](threat-model.md), prompt injection).

## 8. Benchmark plan (how savings will be measured)

The suite will live in `evaluations/memory/` and be runnable with one command.

**Corpora** (all reproducible, downloadable or generated with a fixed seed):

| Corpus | Why |
|---|---|
| 20 successive releases of an open-source codebase | Realistic version-history dedup (best case) |
| A collection of Markdown and text documentation | Ordinary text compression |
| Repetitive agent logs and traces | ORBIS's own data |
| Random bytes | Worst case: should show ~0% savings and measure overhead |
| JPEG / MP4 / ZIP files | Already compressed: should show ~0% |

**Metrics:** logical bytes in; bytes stored *including index and dictionary overhead*; dedup ratio;
compression ratio; ingest MB/s; rebuild MB/s; rebuild correctness (must be 100%); semantic recall quality
on a small labelled question set.

**Baselines:** raw size; zstd per file; `tar` + zstd for the whole corpus (strong single-snapshot
baseline).

**Definition used in every report:**
`savings = 1 - (total stored bytes including all overhead) / (logical input bytes)`.

## 9. Security notes specific to the store

- **Decompression bombs:** every chunk records its raw length; decompression is capped at that length and
  rejected if exceeded.
- **Corruption and tampering:** every read re-hashes the chunk and the whole output.
- **Resource limits:** per-scope quotas on stored bytes and ingest size.
- **No code execution on ingest:** the store treats input as opaque bytes. Parsers used by the semantic
  layer (for example, to split Markdown) run on untrusted input and must be robust to malformed data.

## 10. Open questions (to settle during M3)

- Default chunk sizes for text versus binary (decided by benchmark, not guesswork).
- Whether to train one dictionary per scope or per content type.
- Which embedding model to offer as the free local default.
