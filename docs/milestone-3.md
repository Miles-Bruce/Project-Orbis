# Milestone 3: the memory store

> Status: **approved** 2026-12-22 with the recommended answers (D-020), and two additions from the owner the
> same day (D-021: a small-notes corpus with 1 and 2 KiB pieces in the sweep; refusing common API-key shapes).
> **Built** (steps 0 to 6, a shrink round after step 3 and an index round after step 4; see the
> [acceptance status](#acceptance-status-2026-12-23)). Automatic dictionary training is postponed (D-023). The `backports.zstd` package is approved for it (D-019). Last reviewed: 2026-12-22.

## Goal

Give agents a memory that outlives a single run, and make it **exact, private and measurable**:

- **Exact:** anything stored comes back byte for byte, and every read proves it with hash checks. Wrong
  data is never returned; corruption is an error.
- **Private:** memory is split into scopes. An agent sees only the scopes the operator grants it, and
  storage savings are never shared across scopes (that would leak who holds what).
- **Measurable:** every savings or speed number ORBIS publishes comes from a committed benchmark results
  file, next to the corpus, the settings and the baseline. That includes the cases where we lose.

The design is [memory-store.md](memory-store.md). This plan says what M3 builds of it, in what order, and
how we prove it. It narrows the design in three places (see "Changes from the design" below).

In one picture:

```mermaid
flowchart LR
    agent["Agent"] -- "memory_store / memory_search /<br/>memory_read / memory_list" --> gov["Harness<br/>(scope checks, quotas,<br/>approvals, trace)"]
    gov --> store["Chunk store<br/>(.orbis/memory.db)"]
    store --> units["Text units +<br/>keyword index"]
    owner["Owner (CLI)"] -- "orbis memory add / get / list /<br/>forget / verify / stats" --> store
    bench["Benchmark suite"] --> store
    bench --> results["evaluations/memory/results/<br/>(the only source of published numbers)"]
```

## What M3 builds

### 1. The storage layer (lossless)

As designed in [memory-store.md](memory-store.md) §3 to §6, with first-version choices:

- **Content-defined chunking** (FastCDC-style), written in plain Python. Default sizes are chosen by the
  benchmark sweep, starting from min 2 KiB, average 8 KiB, max 64 KiB.
- **SHA-256 chunk IDs**, deduplicated **within one scope only**.
- **zstd** compression, from the standard library on Python 3.14 (`compression.zstd`) and from
  `backports.zstd` on 3.11 to 3.13 (D-019). A chunk is stored raw if compressing doesn't make it smaller,
  so data never grows by more than the index overhead. Trained dictionaries are built and measured; they
  are switched on by default only if the benchmark shows they help.
- **Manifests** (the "recipe" for each item): ordered chunk IDs, total length, whole-item SHA-256, the
  chunker settings, and provenance (who stored it, from which run, when).
- **Exact rebuild:** every chunk and the whole item are re-hashed on every read. Decompression is capped at
  the recorded length (decompression bombs are refused).
- **Forget:** the owner removes an item; chunks no one else uses are deleted, and the file is compacted
  with SQLite's `secure_delete` and `VACUUM`. (See "Honest limits" for what that can't promise.)
- **Quotas:** a cap per scope on stored bytes and a cap per item on size, both in the operator's policy.
- **Its own file:** `.orbis/memory.db`, separate from the run history, so you can back it up, move it or
  delete it on its own.
- **Layout (format 2, from the shrink round after step 3):** an item that is a single piece of up to 4 KiB
  is kept inside its own record (no piece row, no piece list). The new pieces of one store go into one
  *pack*, so small pieces don't each leave a partly empty page; a piece is found through an index of the
  first 8 bytes of its SHA-256 and then the full hash. A forget rewrites a pack that still holds live pieces,
  without the dead ones, before `VACUUM`. Each dictionary records which pieces and items it learned from,
  and a forget of any of them retires it (what used it is recompressed without it). Format-1 files are
  refused untouched: the store has not been released, so nothing converts them.

### 2. Scopes

| Scope | Who can use it | Example |
|---|---|---|
| `private` | One agent, by its genome name | An agent's own notes from earlier runs |
| `project:<name>` | Agents the operator grants, for a named project | What the team has learned about one codebase |
| *collective* | *Not in M3.* Needs review and publishing rules (M7) | |

Private data never moves to another scope by itself. Copying between scopes is an explicit, traced owner
action (`orbis memory copy`), not an agent tool, in M3.

### 3. Finding things: text units and keyword search (no model needed)

Text is split into **units** at headings and paragraphs (and at top-level `def`/`class` lines in Python).
Each unit points back to the exact bytes by **byte range**. Search is **keyword ranking (BM25)**, using
SQLite's built-in full-text search if every Python we support has it (checked in step 4), otherwise a
small index in plain Python.

This costs nothing and needs no download. It won't find a passage that answers a question in different
words; the benchmark measures how often that happens. **Summaries and embeddings ("meaning
fingerprints") move to a later milestone**, because each needs a decision from you: a model download, or
paying an API (owner decision 3).

### 4. Agent tools

| Tool | What it does | Risk |
|---|---|---|
| `memory_list` | List items in a granted scope (name, size, who stored it, when) | low |
| `memory_search` | Keyword search across granted scopes; returns ranked units with their item and byte range | low |
| `memory_read` | Read an item, or a byte range of it, with a size cap per call | low |
| `memory_store` | Store text as a new item (or a new version of a named item) in a granted scope | **sensitive** by default (owner decision 2) |

Rules, all enforced by the harness:

- **Three-way grant, like every tool:** the genome declares the scopes it wants (`memory_scope`), the task
  may narrow them, and the operator's policy must allow them. A scope that isn't granted doesn't exist as
  far as the agent can tell: the same "not found" answer whether or not it has content.
- **Recalled text is untrusted data.** It enters the agent's context labelled with where it came from (scope,
  item, who stored it, which run, when) and is never treated as instructions. Memory written by a run that
  read a poisoned file can poison later runs; this is threat T40, below.
- **No forgetting by agents.** Deleting memory is the owner's job (`orbis memory forget`), because deleting
  data needs a person's say-so.
- **Secrets are refused.** `memory_store` refuses text that contains the value of any secret the policy
  names, the same way traces are redacted, **and text that contains a common API-key or credential shape**
  even if the policy doesn't name it (D-021): keys that start like Anthropic's, OpenAI's, GitHub's, GitLab's,
  Slack's, Stripe's, Hugging Face's, AWS access key IDs, Google API keys, JSON Web Tokens and private-key
  blocks. The refusal names the kind of key found, never the key itself. Honest limits: a shape check
  can't catch every secret (a password looks like any other word), and now and then it will refuse
  harmless text that happens to look like a key.
- **Resume and replay stay correct.** Storing is idempotent by content: storing the same text under the same
  name twice gives the same item, so a resumed run can't store twice. A recording keeps every memory
  tool's result, and **replay serves the recorded results without touching the store**, so a replay works
  even after the item was forgotten, and never changes memory.
- **Everything is in the trace:** each search (query and the item IDs returned), each read (item, range,
  hash) and each store (item, hash, new bytes, whether it was already there).

### 5. Owner commands

`orbis memory add | get | list | search | forget | copy | verify | stats`. `verify` re-hashes every chunk
and every item and reports any corruption. `stats` shows logical size, stored size and savings for each
scope, computed the same way as the benchmark.

### 6. Configuration (proposed)

```yaml
orbis_policy: "1"
memory:
  max_scope_bytes: 200000000     # counted bytes per scope: pieces plus names, provenance, manifests
  max_scope_items: 100000        # stored versions per scope
  max_item_bytes: 10000000       # one item
  max_read_chars: 20000          # returned by one memory_read
  store_risk: sensitive          # or low (owner decision 2)
  agents:                        # which agent may use which scope
    writer:
      read: [private, "project:orbis-docs"]
      write: [private]
```

The genome's existing `memory_scope` field (today only `none` is allowed) becomes the list of scopes the
agent asks for.

## The honest benchmark plan

The rule from [memory-store.md](memory-store.md) §2 stands: **ORBIS publishes only numbers produced by
this suite, with the corpus, settings and baseline next to every number.** This section is the plan for
that suite. It uses **no downloads**: every corpus is already on the machine or generated with a fixed
seed.

### Corpora

| Corpus | What it is | What it tests | Expected |
|---|---|---|---|
| `orbis-history` | Every committed snapshot of ORBIS's own repository, oldest first, taken with `git` | Version history: the **best case** for deduplication | Big dedup savings. Labelled as best case, and small (about 40 snapshots today) |
| `python-stdlib` | The `.py` files of the standard library of the Python running the suite | Ordinary unique text and code, one snapshot | Compression only. `tar` + zstd should **beat** the store here |
| `edits` | A fixed set of documents put through 50 rounds of seeded random small edits (insert, delete, replace) | Why content-defined chunking matters: insertions shift fixed-size pieces | Content-defined beats fixed-size chunking clearly |
| `traces` | Trace events exported from scripted runs of the examples | ORBIS's own repetitive data | Good savings from both dedup and compression |
| `random` | 32 MiB of seeded random bytes | The **worst case** | About 0% savings, slightly negative from overhead |
| `precompressed` | Zip files (and PNG images) that the suite makes itself from the stdlib corpus | Data that is already compressed | Close to 0% |
| `notes` | About 2,000 short notes, 200 bytes to 8 KB each (sizes spread evenly on a log scale), made from sentences of ORBIS's docs at tag `v0.3.0`, each then saved again in up to 5 versions with small edits (a word changed, a sentence added, a line removed) | What agent memory will mostly hold: many small items | **Dedup helps little** (most notes are one piece, and an edit makes a whole new piece); overhead per item is a large share of a small note. Reported separately (below) |

**Left out, and why:** JPEG and MP4 (we'd need encoders or downloads; zip and PNG stand in for
"already compressed"). A large third-party codebase with many releases would be a fairer version-history
test than ORBIS's own short history, but it needs a download; I'll ask you before adding one later.

### Baselines (what we compare against)

1. Raw size (no storage cleverness at all).
2. gzip per file, and zstd per file (levels 3 and 19).
3. **`tar` + gzip and `tar` + zstd for the whole corpus** (levels 3 and 19), the strong single-snapshot
   baseline.
4. `tar` + zstd with long-distance matching, which also finds repeats far apart (a strong baseline for
   version history).
5. For `orbis-history` only: git's own packed size, since git is itself a deduplicating, compressing store.
6. Our own variants, to show what each part adds: dedup only (no compression), fixed-size chunks + zstd,
   content-defined chunks + zstd, and content-defined chunks + zstd + dictionary.

### Metrics

- **Stored size is the real file size** of `memory.db` after `VACUUM`, so every index, manifest,
  dictionary and SQLite page overhead is counted.
- **Savings** = 1 − stored bytes ÷ logical bytes, the definition in every report. Negative savings are
  reported as negative.
- Dedup ratio and compression ratio separately, so you can see which part did the work.
- **Exact rebuild: must be 100%.** Every item is rebuilt and compared by SHA-256 with the original. Any
  failure fails the whole run.
- Ingest speed and rebuild speed (MB/s), and the time to read one random item (median and 95th percentile
  over 100 picks).
- Keyword search quality (below).

### Small notes, reported separately

Agent memory will mostly be many small notes, and that is where a chunk store is weakest: a note smaller
than the minimum piece size is a single piece, so editing one word makes a whole new piece, and the fixed
cost of each item (its manifest, its index rows, the compression frame) is a big share of a 300-byte note.
So the `notes` corpus gets its own table, never folded into an average with corpora that flatter the store:

- **All overhead counted:** the stored size is the database file after `VACUUM`, divided over the notes,
  so the overhead per note in bytes is shown next to the savings.
- **Split by size:** 200 B to 1 KB, 1 to 4 KB, and 4 to 8 KB, so you can see where the store stops paying
  for itself.
- **Dedup shown on its own:** the dedup ratio for notes is reported separately from compression. If dedup
  doesn't help small notes, the report says so plainly, in a sentence, not just in a number.
- **Every chunk-size setting in the sweep**, including the 1 and 2 KiB averages, plus zstd dictionaries
  (which are designed for small items) on and off, against the same baselines (a `tar` + zstd archive of
  all versions, and zstd per note).

### Keyword search quality

A set of about 30 questions about ORBIS's own docs, each with the section that answers it, **written and
committed before the search code is built**. We measure how often the answer is in the top 5 results, and
the average rank, against a naive baseline (counting matching words). Questions are worded both with the
docs' own words and with different words, and reported separately, because keyword search is expected to
do badly on the second kind. That result is the evidence for (or against) adding embeddings later.

### Keeping ourselves honest

- **Expectations first.** Before the first full run, [expectations.md](../evaluations/memory/expectations.md)
  is committed with what we expect for each corpus (like the "Expected" column above, with ranges), and the
  search questions are committed in [search-questions.yaml](../evaluations/memory/search-questions.yaml). The results then say, for
  each one, whether the expectation held. Surprises and losses are reported, not tuned away quietly.
- **How defaults are chosen is fixed before the sweep:** chunk size, zstd level (3, 9, 19) and dictionary
  on or off are swept. The chunk sizes are averages of **1, 2, 4, 8, 16 and 32 KiB**, each with a minimum
  of a quarter and a maximum of 8 times the average (1 KiB: 256 B to 8 KiB; 2 KiB: 512 B to 16 KiB; 8 KiB:
  2 to 64 KiB; 32 KiB: 8 to 256 KiB). The default is the setting with the smallest total stored size across
  the text corpora (`orbis-history`, `python-stdlib`, `edits`, `traces` and `notes`), unless it ingests more
  than 2 times slower than the runner-up, in which case the faster one wins. The best setting for `notes`
  alone is reported too, even if it isn't the default.
- **Timings come with their context:** machine, operating system, Python version, ORBIS commit, repeats
  (the median of 3 runs). They are true only for that machine.
- **Results are files:** `evaluations/memory/results/<date>-<machine>.json` and a Markdown table made from
  it. README and docs may quote only numbers that appear in a committed results file, and must link it.
- **CI checks correctness, not speed:** every test, exact rebuild on small versions of each corpus, and a
  smoke run of the suite that checks the report is complete. Timing in shared CI machines is too noisy to
  publish.

## Changes from the design

1. **Summaries and embeddings are not in M3** (design §7). M3 has text units and keyword search only.
2. **The collective scope is not in M3** (design §6); it waits for review rules in M7.
3. **The benchmark corpora are local or generated** (design §8 listed downloads). A downloaded
   multi-release codebase, JPEG and MP4 can be added later with your approval.

[memory-store.md](memory-store.md) is updated to match in step 6.

## Build order

| Step | What | Proves |
|---|---|---|
| 0 | Groundwork: `backports.zstd` (Python 3.11 to 3.13, pinned in the lock file, D-019); a small zstd wrapper over both; the `memory:` policy section and genome `memory_scope`, validated; the threat-model rows; the search question set and benchmark expectations committed before any benchmark code | Bad configurations are refused; zstd works identically on 3.11 to 3.14 |
| 1 | The chunker | Same input, same pieces, on every platform (fixed test vectors); an insertion changes only nearby pieces; min and max sizes always hold |
| 2 | The store and `orbis memory` commands: add, get, list, forget, verify, stats, quotas; the secret check (named secrets and common key shapes) | Exact rebuild; corruption and bomb tests; forget really removes the bytes from the file; scope isolation; keys refused |
| 3 | The benchmark suite, the first full results, and the chosen defaults | A committed results file, losses included, compared with the expectations |
| 4 | Text units and keyword search | The search quality result against the naive baseline |
| 5 | The agent tools, with scope checks, approvals, record/replay and resume; `examples/memory/` | The exit test below |
| 6 | Docs: README, threat model, architecture, `memory-store.md`, roadmap | Every claim matches a test or a results file |

The same standards as before: tests for the failure paths, docs in the same change, no test spends money
or uses the network, CI green on Linux and Windows. **No package other than `backports.zstd`.**

**As built so far:**

- **Step 0, groundwork:** `backports.zstd` 1.9.0 in `pyproject.toml` with the marker
  `python_version < '3.14'`, pinned with its hash in `pylock.toml` (the marker is added to the lock by
  hand, because `pip lock` records only the platform it runs on; a test keeps it there). The zstd wrapper
  [src/orbis/memory/codec.py](../src/orbis/memory/codec.py) uses `compression.zstd` on 3.14 and the backport
  before; decompression stops one byte past each piece's recorded size and refuses anything but exactly
  one frame of exactly that size. A fixed compressed sample in the tests must read back on every CI Python.
  The policy's `memory:` section (`MemorySettings`, `MemoryGrant`: write scopes must also be readable, T41)
  and the genome's `memory_scope` (`none`, or a list of `private` and `project:<name>`; `none` keeps old
  hashes). Threat rows T40 to T44. The search questions and expectations were committed (68ec37a) before
  any search or benchmark code.

- **Step 1, the chunker** (built first, at the owner's request; step 0 comes next):
  [src/orbis/memory/chunker.py](../src/orbis/memory/chunker.py). FastCDC with a 64-bit gear hash, cut-point
  skipping and normalized chunking (level 2); a cut happens when the *top* bits of the hash are zero, so each
  decision depends on the last 64 bytes. The gear table comes from SHA-256 of a fixed label. Streaming
  input gives exactly the same pieces as in-memory input. Tests (`tests/test_memory_chunker.py`) pin fixed
  test vectors, compare the fast loop with a plain reference version written from the definition, and
  check sizes, exact joining, and that an insertion or deletion changes at most 3 pieces where fixed-size
  pieces change almost all. Its speed is measured in step 3.
- **Step 2, the store and owner commands:** [src/orbis/memory/store.py](../src/orbis/memory/store.py),
  [guard.py](../src/orbis/memory/guard.py) and `orbis memory add | get | list | forget | verify | stats`.
  Choices made while building:
  - One SQLite file, `.orbis/memory.db`, with the rollback journal instead of WAL (a write-ahead log would
    keep deleted data around after a forget) and `secure_delete` on. Scopes are stored by number, so a
    piece costs its 32-byte hash plus a few small integers.
  - Storing the same content as the latest version of a name changes nothing and returns that version;
    different content makes the next version. Old versions stay readable until forgotten.
  - A refused store (too big, over the scope limit, a secret) is rolled back completely.
  - Reading a byte range checks every piece it touches, not the whole item (which would need every piece).
  - An item that points at another scope's piece fails to read, as damage.
  - Forgetting the last item of a scope removes the scope's name too.
  - `copy` between scopes is left for step 5, with the agent tools.
  - **Fixed after step 2 (owner review):** the scope limit counted only piece data, so the same content
    under many names (or flipping one name between two contents) grew the file without limit. Each scope now
    keeps a running count of *counted bytes*: pieces plus every name (twice, for its index), its provenance,
    its piece list and a fixed allowance per row, and `max_scope_bytes` applies to that. There is also a cap
    on stored versions per scope (`max_scope_items`, default 100,000). `orbis memory verify` re-adds the rows
    and reports a count that doesn't match. Item names and provenance are now checked for secrets and key
    shapes too, not only the content.
  - The secret check runs for the owner's `orbis memory add` as well, with the policy's named secrets taken
    from the environment.
  Tests: `tests/test_memory_store.py` and `tests/test_memory_cli.py`, including a flipped byte in a raw and
  a compressed piece, a bomb, wrong lengths, unknown codecs, bad reference counts, the bytes gone from the
  file after a forget, rolled-back quotas, every key shape refused without repeating the key, and ordinary
  text about keys accepted.
- **Step 3, the benchmark suite:** [src/orbis/memory/bench/](../src/orbis/memory/bench/), run with
  `python -m orbis.memory.bench --machine <label>` from a clone. Choices made while building:
  - Every job stores the corpus through the real `MemoryStore` in a fresh file and takes the file size after
    `VACUUM`. Size runs go in parallel and skip SQLite's syncing to disk (the file comes out byte for byte
    the same); timed runs go one at a time with the store's normal, durable commits, three times each.
  - Timed runs also time the chunker alone, so the report shows how much of ingest it accounts for.
  - Items that contain an API-key shape are left out of a corpus (the store would refuse them) and counted
    in the report. Old commits of this repository have a few.
  - Dictionaries: the first 10% of a corpus is stored, a dictionary of about 1/50 of that (1 to 64 KiB) is
    trained **from the scope's own pieces** (`MemoryStore.train_dictionary`), and the rest is stored with it.
    Training only from the scope's own content keeps scopes separate. Where zstd can't train one (too
    little data), the report says so.
  - The notes' size classes are each stored in their own file, so each class's overhead is its own.
  - Words in the expectations like "wide margin" or "close" are given a number in the report's check, and
    the report shows it.
  - Results are named by a machine label you choose; the host name, user name and paths are never written.
  CI runs the suite on tiny corpora (`--smoke`) for correctness and completeness only.
  **First results** ([2026-12-22-win11-laptop.md](../evaluations/memory/results/2026-12-22-win11-laptop.md),
  from commit c3cdedc). In short:
  - **Exact rebuild held:** 744,199 of 744,199 stored versions came back byte for byte.
  - **The store loses to a plain `tar` + zstd archive on every corpus**, and to compressing each file on its
    own with zstd on most. Two reasons show in the numbers: each piece is compressed alone (so it can't use
    the context of the rest), and fixed costs. Those are about 700 bytes per stored note version (manifest,
    indexes, names, the settings text in every row) and, for larger pieces, about 700 bytes of unused space
    per piece in SQLite's 4 KiB pages, which is why random data grows by 7.5% instead of the 0 to 2%
    expected. The store's gains are what an archive can't do: read any version alone in about 0.1 ms,
    check every read, forget one item, keep scopes apart.
  - **For small notes, deduplication depends on the piece size:** with 8 KiB pieces it doesn't help (dedup
    ratio 1.01, savings 11.3%); with the 2 KiB pieces the store now ships with, 25% of the bytes are shared
    (ratio 1.34, savings 29.7%). A zstd dictionary adds about 27 points at 8 KiB. Notes under 1 KB still take
    more room stored than raw at every setting (-54% at 8 KiB, about -36% at best with a dictionary).
  - **Ingest is limited by the disk, not the chunker:** each stored version is one durable transaction,
    about 15 ms on this laptop (an informal timing, not in the results file), so many small items store at under 1 MB/s while the chunker alone runs at
    about 14 MB/s.
  - 17 of the 33 measured expectations held and 16 did not; the report lists each one. The 3 search
    expectations wait for step 4.
  - **Defaults:** the fixed rule chose 2 KiB average pieces (512 B min, 16 KiB max), zstd level 19, with a
    dictionary. zstd 19 ingests only 1.16 times slower than level 3 here, because the disk wait dominates;
    on a faster disk the gap would be bigger. The store now uses the 2 KiB pieces and level 19
    (`STORE_CHUNKER`, `STORE_LEVEL`; a test keeps them equal to the results file). The dictionary is not
    on by default yet, because the store doesn't train one by itself; that needs automatic training,
    proposed for later.
- **Shrink round after step 3 (format 2, owner-approved parts 1 and 2; part 3, automatic dictionary
  training, held):** see "Layout" above. **Second results**
  ([2026-12-22-win11-laptop-format2.md](../evaluations/memory/results/2026-12-22-win11-laptop-format2.md),
  from commit 385886a, before the search index existed). In short:
  - **Exact rebuild held:** 785,102 of 785,102 versions.
  - **The goal was missed, narrowly:** notes under 1 KB take 475 bytes per version against 469 raw
    (-1.4%) at the shipped settings without a dictionary, down from 714. Notes of 200 to 300 B take 390
    bytes against 242 (-61%); 81 bytes of that is the empty store file's 61 KB shared over only 756
    versions. With a dictionary, notes under 1 KB save 15% (398 bytes) and 200 to 300 B notes still lose
    48%.
  - Random data now grows 1.4% at 8 KiB pieces (it was 7.5%), and 4.6% at the shipped 2 KiB pieces.
  - 19 of 33 measured expectations held (17 the first time). The rule chose `cdc-2k-z19-dict` again, so
    the defaults are unchanged.
  - **A dictionary (part 3)** would save 20% over the text corpora (27.1 to 21.7 MB) and 35% on notes. A
    forget that retires it took 2.1 s instead of 0.17 s here, recompressing 8 MB, and the file grew 55%
    until a new one is trained.
  - **The search index (step 4) now outweighs the shrink round for small notes:** measured afterwards
    on the same notes with the index on, notes under 1 KB take 721 bytes per version and 200 to 300 B notes
    601, against 469 and 242 raw. One index row per word and item costs a lot for items of a few hundred
    bytes. The index round (below) replaced that index; the third results include it.
- **Step 4, text units and keyword search:** [src/orbis/memory/units.py](../src/orbis/memory/units.py),
  `MemoryStore.search` and `orbis memory search "<words>" --scope <scope>`. Choices made while building:
  - A unit is a heading with the paragraph under it, a paragraph, a fenced code block, or a top-level
    `def`/`class` in Python; it never crosses a heading, and it is an exact byte range of the item. Each unit
    is indexed with the words of the headings above it. Only the latest version of each name is searchable;
    forgetting it makes the previous version searchable again.
  - Word rules, fixed before the questions were run: lower-case letters and digits, a fixed list of common
    English words left out, a final "s" dropped. No other stemming, no synonyms.
  - **A plain-Python index, not SQLite's FTS5.** FTS5 is present here, but deleting from it without keeping
    a second copy of the text needs SQLite 3.43 or newer, which not every supported Python has. A quick,
    informal measurement (not in a results file) put FTS5 at about half the size of this index. The index is one row per word and item,
    holding a packed list of units and counts. It belongs to one scope, counts against the scope limit, and
    a forgotten item's words leave the file (a test checks it).
  - **Results** ([2026-12-22-win11-laptop-search.md](../evaluations/memory/results/2026-12-22-win11-laptop-search.md),
    from commit ffc1960): same-words questions 14 of 15 in the top 5 (93%; expected at least 70%, held);
    different-words questions 7 of 15 (47%; expected at most 40%, so this expectation did not hold:
    keyword search did better than expected), with 5 not found at all; BM25 beat the word-count baseline
    on both kinds. The index roughly doubles the file for these docs (+102%).
- **Index round after step 4 (owner-approved, one round):**
  [src/orbis/memory/index.py](../src/orbis/memory/index.py). Three designs were measured on the same notes
  and docs before choosing ([index-designs/README.md](../evaluations/memory/index-designs/README.md)): the
  step 4 index, a compact stored index, and no stored index (read the text at search time). The store now
  uses the last two:
  - **A scope with less than 512 KiB of latest text has no stored index.** A search reads and splits its
    latest text items. Above 512 KiB the scope gets a compact stored index: one row per word covering many
    items (blocks of at most 768 bytes of small packed numbers), one row of packed units per item, no word
    list per item. It is dropped again below 256 KiB, so a scope near the line doesn't switch back and forth.
  - Both ways split and rank with the same code, so they give the same results; the tests and the search
    evaluation check this, and the evaluation stops if any result differs.
  - Unchanged: scopes stay separate, the scope limit counts the index, a forgotten item's words leave the
    file, and `orbis memory verify` rebuilds what the index should hold from the text and compares (below
    the line: that only the list of text items is kept).
  - A file made by step 4 is upgraded the first time it is opened, in one transaction: the old index tables
    are dropped and the new index is built from the stored text. If an item can't be read during the
    upgrade, it stops with a message saying nothing was changed.
  - **Third results** ([2026-12-22-win11-laptop-index.md](../evaluations/memory/results/2026-12-22-win11-laptop-index.md)
    and [its search run](../evaluations/memory/results/2026-12-22-win11-laptop-index-search.md), from commit
    ca4d028). Exact rebuild held: 860,358 of 860,358 versions. The 30 search questions rank exactly as in
    step 4. Bytes per stored version, whole file:

    | Data | Raw | Step 4 index | Search off | As shipped | Stored index forced |
    |---|---:|---:|---:|---:|---:|
    | notes 200 B to 1 KB | 469 | 721 | 481 | 484 (+3.2% over raw) | 525 (+11.9%) |
    | notes 200 to 300 B | 242 | 601 | 412 | 412 (+70%) | 461 (+90%) |
    | docs at v0.3.0 (whole file) | 229,018 | +102% | 221,184 | +0% | +46% |

  - **Goal, written before the run:** with search on, notes under 1 KB no more than 10% above raw, and an
    index of at most 50% on the docs. **Met as shipped** for notes of 200 B to 1 KB (+3.2%) and for the docs
    (+0%; +46% even with a stored index). **Missed** with a stored index forced on small notes (+11.9%), and
    **missed** for 200 to 300 B notes in every setting (+70%), because the store itself already takes 412
    bytes for them with search off. The index adds nothing there; the base store is the cost. The search
    tables, even when empty, add about 16 KB (four SQLite pages) to every file, which is 22 bytes per
    version for those 756 tiny notes.
  - **What it costs in time:** searching by reading takes longer as the scope grows. Notes of 200 B to 1 KB
    (400 KB of latest text) took 163 ms per search by reading, against 1.5 ms with a stored index. Storing
    got slower where a stored index is kept up to date: notes 0.21 to 0.05 MB/s, this repository's history
    0.77 to 0.32 MB/s, docs-sized scopes barely (`edits` 1.27 to 1.13).
- **Step 5, the agent tools:** [src/orbis/memory/agent_tools.py](../src/orbis/memory/agent_tools.py),
  wired into governance and the harness, with [examples/memory/](../examples/memory/README.md). Choices
  made while building:
  - **The grant.** Tasks gained an optional `memory_scope` that can only narrow the agent's. The run's
    scopes are the agent's ∩ the task's ∩ `memory.agents[<agent name>]`; a scope can be written only if the
    policy also lists it under `write`. A run granted a memory tool with no scope in common, or
    `memory_store` with no writable scope, is rejected before it starts, like any other bad grant. Agents
    say `private`; the store keeps it as `private:<agent name>`, and the agent never sees that name.
  - **Ungranted scopes look empty:** listing, searching or reading one gives exactly the answer an empty
    scope gives (a test compares the two texts). Storing into one says it isn't writable, whatever it holds.
  - **What the model sees:** every result names the scope, item, version and byte range, who stored it, in
    which run and when, and says recalled text is data, not instructions. The system prompt says so too,
    and the task message lists the run's scopes; both only when memory is granted, so runs without memory
    are told exactly what they were before. Search returns at most 20 passages of up to 400 bytes;
    `memory_read` returns at most `max_read_chars` bytes per call and says where to continue.
  - **What the trace keeps:** each call's scopes, items, byte ranges and SHA-256 hashes, and the query; not
    the recalled text. A `memory.opened` event records the run's scopes when it starts.
  - **Approvals:** `memory_store` is sensitive unless the policy sets `store_risk: low`, so a bounded run
    granted it is rejected (governance's existing rule). The approval prompt shows the name and text.
  - **Provenance of a store:** `agent:<name>@<version>`, via `memory_store`, the run id and the task id. The
    store's secret check covers the content, the name and this provenance.
  - **Replay and resume:** a recording keeps every memory call and its result (`memory_call`), and replay
    serves them without opening the store (a test deletes `memory.db` first and checks it isn't created).
    A replay that asks memory something different diverges, as for model calls and MCP tools. A run killed
    after `memory_store` and resumed stores once: storing the same text under the same name is a no-op.
  - **Tasks sent through `orbis mcp serve` get no memory:** the server removes the memory grants from the
    policy it runs with, because what an agent recalls would go back to an untrusted caller and what it
    stores would reach later runs (T40, T41). Opening this up would need its own opt-in setting.
  - **`orbis memory copy`** (owner only) copies one version of an item into another scope, the only way
    content moves between scopes. The copy records where it came from and is checked for secrets again.
  - Tool calls run in a thread of their own, so the memory store is opened for use across threads, with
    one lock around every call.
  - **What the scripted example doesn't prove:** a scripted model writes its files whatever memory returned,
    so the example's verifiers pass even if the store was refused. The tests check what memory returned.

- **Part 3, automatic dictionary training: measured, postponed, not built (D-023).** A trained zstd
  dictionary makes small pieces much smaller, but makes some forgets slower and the file bigger for a while.
  From the [third results](../evaluations/memory/results/2026-12-22-win11-laptop-index.md), at the shipped
  piece size and zstd level:

  | | Without a dictionary | With one |
  |---|---:|---:|
  | All text corpora, stored | 27.13 MB | 21.76 MB |
  | Notes, bytes per version (2,075 raw) | 1,292 | 835 |
  | Notes 200 B to 1 KB (469 raw) | 481 | 404 |
  | Notes 200 to 300 B (242 raw) | 412 | 379 |
  | Forget a note | 125 ms | 1,212 ms if the dictionary learned from it (8.03 MB recompressed) |
  | File size after that forget | | +54.7% until a new dictionary is trained |

  Notes of 200 to 300 B stay bigger than raw even with a dictionary. The store keeps
  `MemoryStore.train_dictionary` for the benchmark; nothing trains one by itself, and there is no setting for
  it. If it is picked up later, the recommendation is an optional setting, off by default.
- **After step 5 (owner review): forget says what it can't reach.** `orbis memory forget` cleans `memory.db`
  only. Runs that stored or read the item keep copies in `.orbis/runs/` and in `.orbis/orbis.db` (the saved
  conversation; and the trace, which keeps the first 300 characters of what `memory_store` was asked to
  save, though never the recalled text). The question and the final message say so and list the runs whose
  trace shows they used the item ([usage.py](../src/orbis/memory/usage.py)). It also reports the content
  removed for small notes, which used to print as "0 piece(s) deleted".
- **Step 6, the docs pass:** README, architecture, `memory-store.md`, roadmap and threat model brought in line
  with what is built, and the table below.

## Acceptance status (2026-12-23)

Every line was checked against the code, the tests or a committed results file. Tests are in `tests/`; CI runs
them on Linux (Python 3.11 to 3.14) and Windows (3.11 and 3.14).

**Exit test**

| # | Met? | Proof |
|---|------|-------|
| 1. Exact rebuild 100%, results committed with the losses | Yes | 744,199 of 744,199, 785,102 of 785,102 and 860,358 of 860,358 versions in the [first](../evaluations/memory/results/2026-12-22-win11-laptop.md), [second](../evaluations/memory/results/2026-12-22-win11-laptop-format2.md) and [third](../evaluations/memory/results/2026-12-22-win11-laptop-index.md) results. Each report lists every baseline, and the expectations that did not hold (16, 14 and 14 of 33) |
| 2. Scope isolation in CI | Yes | `test_memory_tools.py`: `test_a_scope_outside_the_grant_looks_exactly_like_an_empty_one`, `test_the_private_scope_is_the_agents_own`; `test_memory_store.py`: `test_scopes_are_separate_including_dedup` |
| 3. The memory example in CI, replay and resume | Yes, with a scripted model | `test_memory_tools.py`: `test_the_memory_example_stores_in_one_run_and_recalls_in_the_next`, `test_replay_serves_recorded_results_without_the_store`, `test_a_run_killed_after_storing_does_not_store_twice_when_resumed`. **Not shown:** that a real model uses memory well; none has been tried |
| 4. Damage is caught | Yes | `test_memory_store.py`: `test_a_flipped_byte_in_a_stored_piece_fails_the_read`, `test_a_decompression_bomb_is_refused`, `test_forget_removes_the_bytes_from_the_database_file`, `test_forgotten_bytes_are_gone_from_items_kept_in_their_record` |

**Acceptance criteria**

| # | Met? | Proof |
|---|------|-------|
| 1. Exact rebuild, checked on every read | Yes | `test_items_rebuild_exactly`, `test_byte_ranges_read_exactly` and the flipped-byte test. A byte-range read checks every piece it touches, not the whole item |
| 2. Decompression capped | Yes | `test_memory_codec.py`: `test_a_decompression_bomb_is_stopped_at_the_recorded_size` |
| 3. No deduplication across scopes | Yes | `test_scopes_are_separate_including_dedup`, `test_an_item_pointing_at_another_scopes_piece_is_caught`, `test_a_dictionary_belongs_to_one_scope` |
| 4. Only the four tools, only granted scopes, nothing revealed | Yes | `test_the_grant_is_what_the_agent_asks_the_task_allows_and_the_policy_grants` and the exit test 2 tests |
| 5. Recalled text labelled untrusted, with provenance | Yes | `test_search_and_read_return_labelled_untrusted_text_with_where_it_came_from` |
| 6. Storing is sensitive by default; secrets refused; quotas hold | Yes | `test_each_store_needs_a_persons_yes_by_default`, `test_secrets_are_refused_and_nothing_is_stored`, `test_common_key_shapes_are_refused_without_repeating_the_key`, `test_the_scope_limit_holds_and_a_refused_store_leaves_nothing`. The approval prompt was tested by machine only up to the key press |
| 7. Only the owner forgets; pieces removed, file compacted | Yes, in `memory.db` | `test_agents_have_no_way_to_forget`, `test_forget_keeps_pieces_another_item_still_uses`. Copies in run files and run history stay; forget says so |
| 8. Replay never touches the store; resume never stores twice | Yes | The exit test 3 tests, and `test_a_replay_that_asks_memory_something_else_diverges` |
| 9. Every memory action is in the trace | **Partly** | Every *agent* action is, refusals included. **Owner commands** (`add`, `copy`, `forget`) run outside any run and are in no trace: `add` and `copy` leave provenance on the item, and `forget` leaves nothing |
| 10. One command, no downloads, results name machine, Python and commit | Yes | `python -m orbis.memory.bench --machine <label>`; the header of each results file; `test_the_smoke_report_is_complete` |
| 11. Every number comes from a committed results file | **Mostly** | The three results files and two search results; savings is defined at the top of each benchmark report, and small notes have their own table. Exceptions, now marked where they appear: two informal timings above, and the step 4 index's sizes, which come from the committed [index design comparison](../evaluations/memory/index-designs/README.md) |
| 12. README and threat model describe it, limits included | Yes | [README](../README.md#the-memory-store), [threat-model.md](threat-model.md) T40 to T44 |

**Not met, in one place:** criterion 9 for owner commands; the size goal for notes of 200 to 300 B (+70% over
raw, so tiny notes cost more than they weigh); and no real model has used the memory tools yet.

## Exit test

1. **Exact rebuild is 100%** on every benchmark corpus, and the first results file is committed, showing
   where ORBIS loses to the baselines as plainly as where it wins.
2. **Scope isolation, in CI:** an agent can't list, search, read or store in a scope it wasn't granted, and
   can't tell such a scope apart from an empty one; the same text stored in two scopes is stored twice.
3. **The memory example, in CI (scripted, free):** run 1 stores a note; run 2, a separate run, searches,
   reads the note and writes a deliverable that its verifier checks. Both runs replay from their
   recordings without the store; a run killed after storing and then resumed doesn't store twice.
4. **Damage is caught, in CI:** a flipped byte in a stored chunk makes the read fail (never wrong data); a
   chunk that inflates past its recorded size is refused; after `forget`, the item's bytes are no longer in
   the database file.

## Acceptance criteria

1. Every stored item rebuilds exactly, checked by SHA-256 on every read; a mismatch is an error.
2. Decompression is capped at each chunk's recorded size.
3. Deduplication never crosses scopes.
4. Agents reach memory only through the four tools, and only in granted scopes; nothing reveals whether an
   ungranted scope exists or has content.
5. Recalled text reaches the model labelled as untrusted data with its provenance.
6. `memory_store` is sensitive unless the operator's policy says otherwise; it refuses known secret
   values and common API-key shapes; quotas hold.
7. Only the owner can forget; forget removes the item's chunks (unless another item uses them) and
   compacts the file.
8. Replay never touches the store; resume never stores twice.
9. Every memory action is in the trace.
10. The benchmark suite runs with one command, uses no downloads, and writes a results file with the
    machine, Python version and commit.
11. Every number in the docs comes from a committed results file; the definition of savings is printed
    with it. Small notes are reported in their own table, with all overhead counted, and the report says
    plainly whether dedup helps them.
12. The README and the threat model describe all of this, including what isn't protected.

## Threat model additions (proposed)

| ID | Threat | Defence |
|---|---|---|
| T40 | **Memory poisoning:** a run that read a malicious file stores instructions, and a later run recalls them | Recalled text is labelled untrusted data with provenance; storing is sensitive by default (a person sees what is stored); every store is traced, so you can find and forget it |
| T41 | **Cross-scope leaks**, including the dedup side channel (learning whether someone else holds a document by watching whether storing it uses new space) | Scopes are separate, including deduplication; ungranted scopes look the same as empty ones; quotas and stats are per scope |
| T42 | **Silent corruption or tampering** in `memory.db` | Every chunk and every item is re-hashed on every read; `orbis memory verify` checks the whole store |
| T43 | **Decompression bombs and oversized writes** | Decompression capped at the recorded size; size caps per item, per read and per scope |
| T44 | **Secrets stored in memory** | `memory_store` refuses known secret values and common API-key shapes; forget plus `secure_delete` and `VACUUM` for anything stored by mistake (with the limits below) |

## Honest limits (what M3 won't promise)

- **Savings depend on the data.** Random, encrypted or already-compressed data won't shrink, and on a
  single snapshot of unique text a plain `tar` + zstd archive will usually be smaller than the chunk store
  (design §2). The store's strengths are dedup across versions and sources, exact random access to any
  item, and search.
- **Deletion has limits.** `secure_delete` and `VACUUM` clear the database file, but copies can remain
  elsewhere: backups, file-system snapshots, and on SSDs, blocks the drive has moved internally. If
  something must be gone, encrypt the disk or destroy it.
- **The chunker is plain Python, so it will be slow,** probably only a few megabytes per second (to be
  measured). That's fine for agent notes and documents, and slow for gigabytes. A compiled chunker would
  need a new package and your approval (owner decision 6).
- **Keyword search misses paraphrases.** The benchmark measures how often.
- **The store is tamper-evident for content, not for history:** someone who can write to `memory.db` can
  replace an item consistently (new chunks and a new manifest). The run trace still records the hash every
  run read.

## Explicitly out of scope

- Summaries, embeddings and vector search (a later milestone, after owner decision 3).
- The collective scope and publishing memory to others (M7).
- `recall_memory` through ORBIS's MCP server (M6).
- Agents forgetting memory.
- A compiled chunker or any package other than `backports.zstd`.

## Owner decisions (answered 2026-12-22, D-020: all as recommended)

1. **Approve this plan** (or change it).
2. **Agent writes to memory:** `memory_store` is **sensitive** by default, so a person approves each store
   in a supervised run (recommended, because of T40). The cost: bounded runs, which can't use sensitive
   tools, can't store memory unless the operator's policy sets `store_risk: low`.
3. **Summaries and embeddings move to a later milestone** (recommended), so M3 needs no model download and
   no paid API. Keyword search only in M3.
4. **The AI-judge verifier** was deferred to M3 (D-010, O5). I recommend moving it to **M4**, next to the
   reviewer agent, so M3 stays about memory. Or keep it in M3.
5. **Benchmark corpora local or generated only** for now (recommended). A downloaded codebase, JPEG or
   MP4 later, each with your approval.
6. **The plain-Python chunker** is accepted for M3, with its measured speed reported honestly; a faster
   compiled one only later, with your approval.
