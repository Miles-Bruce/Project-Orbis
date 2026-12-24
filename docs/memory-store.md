# The "tiny pieces" memory store

> Status: **the storage layer, text units, keyword search and agent tools are built** (Milestone 3). What was
> built, how it differs from this design, and the measured results are in [milestone-3.md](milestone-3.md).
> **Not built:** summaries, embeddings and the collective scope (later milestones), and automatic dictionary
> training (measured and postponed, D-023). Those parts are marked below. Last reviewed: 2026-12-23.

## 1. What it is, in plain language

Imagine storing a library by tearing every book into small pieces, keeping **only one copy of any piece
that appears more than once**, shrinking each piece, and writing down a recipe for every book: "piece 17,
then piece 4, then piece 92 ...". To read a book you follow its recipe, and you get back **exactly** the
original, byte for byte.

On top of that, an agent can search for words and get back the passages that match best **without loading
the whole library**. Later, short summaries and "meaning fingerprints" (embeddings) could answer a question
worded differently from the text; they are designed here but not built.

Two layers, two different promises:

| Layer | Promise | Lossy? |
|---|---|---|
| **Storage layer** (chunks + recipes) | Rebuilds the original *exactly*, and proves it with a hash check | **No, lossless** |
| **Search** (text units + keyword ranking) | Finds passages by their words | No: each result is an exact byte range |
| **Semantic layer** (summaries + embeddings; *not built*) | Helps agents find and understand content cheaply | **Yes**, and always labelled as such. It points back to the exact bytes. |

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
settings, and baseline named next to the number.** Measured so far: the store is bigger than a plain `tar` +
zstd archive on every corpus, and notes of 200 to 300 bytes take more room stored than raw
([results](../evaluations/memory/results/)).

## 3. Ingest pipeline

```mermaid
flowchart TB
    in["Input bytes<br/>(file, message, tool output)"] --> scope{"Which scope?<br/>private / project"}
    scope --> cdc["Content-defined chunking<br/>(FastCDC-style rolling hash)<br/>min 512 B, avg 2 KiB, max 16 KiB (chosen by the benchmark)"]
    cdc --> h["SHA-256 of each chunk<br/>= chunk ID"]
    h --> seen{"Chunk ID already in<br/>this scope's store?"}
    seen -- yes --> inc["Increment reference count"]
    seen -- no --> z["Try zstd compression (level 19)"]
    z --> smaller{"Smaller than raw?"}
    smaller -- yes --> putz["Store compressed"]
    smaller -- no --> putr["Store raw<br/>(never expand data)"]
    inc --> man
    putz --> man
    putr --> man["Write manifest (the recipe):<br/>ordered chunk IDs, offsets,<br/>total length, whole-input SHA-256,<br/>provenance"]
    man --> sem["Text: make it searchable<br/>(units + keyword index)"]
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
on samples** to produce a shared dictionary, which recovers much of that loss. The store can hold
dictionaries and records which pieces each one learned from, so that forgetting any of them retires it. It
doesn't train one by itself: the gain was measured, along with a slower forget and a file that grows for a
while, and automatic training is postponed (D-023, [numbers](milestone-3.md)).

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

As built, an item is rebuilt in memory (items are capped at 10 MB by default). An agent or caller that needs
part of an item reads a byte range, which checks every piece it touches.

## 5. Storage format (first version)

SQLite first: one file, no server, transactional, and fast for small blobs. Pack files on disk can be
added later if benchmarks show SQLite becoming the bottleneck.

As built (format 2, [store.py](../src/orbis/memory/store.py)):

| Table | What it holds |
|---|---|
| `items` | The manifest: scope, name, version, size, whole-item SHA-256, chunker settings, time, provenance. An item that is one piece of up to 4 KiB is kept right here |
| `item_chunks` | A larger item's ordered piece list, with offsets |
| `chunks` | One row per piece: SHA-256, codec (raw or zstd), dictionary, raw and stored length, reference count, and where it is in its pack |
| `packs` | The stored bytes: the new pieces of one store, together |
| `scopes`, `settings`, `meta` | Scope names and their counted bytes; chunker settings, stored once; the format |
| `dictionaries`, `dictionary_sources` | Trained dictionaries and what each learned from (benchmark only today) |
| `index_*` | Keyword search: small scopes only list their text items and are searched by reading; from 512 KiB of latest text a scope gets a compact stored index ([index.py](../src/orbis/memory/index.py)) |

`orbis memory verify` re-checks the content of every item, but **not its date or where it came from**: no SHA-256 covers
those two. Someone who can write to `memory.db` can change them without being noticed.

Summaries and embeddings would add their own tables; there are none yet.

## 6. Scopes, privacy, and the dedup side channel

ORBIS plans three memory scopes (from the [vision](vision.md)): **private**, **project**, **collective**. The
first two are built; collective waits for review and publishing rules (M7).

**Deduplication happens only within one scope.** This is a deliberate security choice. If chunks were
shared across users, an attacker could store a guessed document and watch whether it was "already there"
(it uploads instantly or uses no new space), and so learn whether *someone else* holds that document. This
is a known attack on deduplicating storage. Keeping each scope's chunks separate removes it, at the cost of
some savings.

Rules:

- Private data never enters the project or collective scope implicitly. Copying is an explicit owner action
  (`orbis memory copy`), and the copy records where it came from.
- *(Not built)* Collective scope accepts only content that has been explicitly published, reviewed, and given
  provenance (who, when, from what source, validation status).
- **Forget** removes a manifest, decrements reference counts, deletes chunks that reach zero and the item's
  search rows, and compacts the database file (`VACUUM` with SQLite's `secure_delete` setting) so deleted
  bytes do not linger in it. Copies outside `memory.db` stay: run recordings, workspaces and history,
  exported bundles, backups (threat T44).

## 7. Finding things: units and keyword search (built), and the semantic layer (not built)

**Built:** text is split into units at headings, paragraphs, code blocks and top-level Python definitions,
each an exact byte range, and searched by keyword ranking (BM25). Of 30 questions written before the search
code, the answer was in the top 5 for 14 of 15 asked in the docs' own words and for 7 of 15 asked in
different words ([results](../evaluations/memory/results/2026-12-22-win11-laptop-index-search.md)).

**The rest of this section is design for a later milestone.** It needs a model download or a paid API, which
the owner decides.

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

**As built:** the suite is `python -m orbis.memory.bench`; its corpora, baselines and rules are in
[milestone-3.md](milestone-3.md#the-honest-benchmark-plan), and its results in
[evaluations/memory/results/](../evaluations/memory/results/). It uses only local or generated data, so the
first and last rows below were replaced (ORBIS's own history; ZIP and PNG files it makes itself). The
original plan:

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

## 10. Open questions

- ~~Default chunk sizes~~: settled by the benchmark's fixed rule, 512 B minimum, 2 KiB average, 16 KiB maximum
  for all content, with zstd level 19.
- ~~One dictionary per scope or per content type~~: per scope, so no scope's text reaches another. Training
  one automatically is postponed (D-023).
- Which embedding model to offer as the free local default (a later milestone).
