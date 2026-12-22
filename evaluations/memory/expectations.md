# Memory store benchmark: what we expect, written before any run

> Written and committed on 2026-12-22, **before any benchmark code or run exists** (Milestone 3 plan,
> [milestone-3.md](../../docs/milestone-3.md), "Keeping ourselves honest"). The first results file will say,
> for each line below, whether the expectation **held** or **did not hold**. These ranges are educated
> guesses, not results: none of them may be quoted as a measurement.

## Definitions

- **Savings** = 1 − (stored bytes ÷ logical bytes). **Stored bytes** is the size of the memory database
  file after `VACUUM`, so every index, manifest, dictionary and SQLite page overhead is included. Negative
  savings mean the store is bigger than the input.
- **Dedup ratio** = logical bytes ÷ bytes of unique pieces (before compression). 1.0 means no duplicates
  were found.
- "Default settings" means pieces of 2 KiB minimum, 8 KiB average, 64 KiB maximum, and zstd level 3, until
  the sweep picks the real defaults.

## Per corpus (default settings)

| Corpus | Expected savings (store) | Expected comparison with the baselines | Why |
|---|---|---|---|
| `orbis-history` | **at least 90%** | Beats zstd per file by a wide margin; **loses** to git's packed size and to `tar` + zstd with long-distance matching | Each snapshot repeats almost all of the previous one; git and long-range zstd also find repeats *inside* changed files, which whole-piece dedup can't |
| `python-stdlib` | **60% to 75%** | **Loses** to zstd per file and loses to `tar` + zstd level 19 by at least 5 points | One snapshot of unique text: no dedup, and compressing 8 KiB pieces separately loses context that a whole-file or whole-archive compressor keeps |
| `edits` | **at least 85%** | Content-defined pieces beat fixed-size pieces by **at least 30 points** | The point of content-defined chunking: an edit changes only the pieces next to it |
| `traces` | **70% to 95%** | Close to `tar` + zstd, maybe a little worse | Repetitive JSON; both dedup and compression help |
| `random` | **between −2% and 0%** (never below −5%) | All methods about 0% | Random bytes don't compress; the store adds a little overhead and stores pieces raw rather than letting them grow |
| `precompressed` | **between −3% and +5%** | All methods about 0% | Already-compressed data doesn't shrink again |
| `notes` | **between −40% and +45%** | **Loses badly** to `tar` + zstd of all versions (which we expect at 60% or more) and loses to zstd per note | See below |

## Small notes (`notes`), in detail

- **Dedup won't help much: dedup ratio at most 1.15.** Most notes are smaller than the minimum piece, so
  each version of a note is one piece, and editing one word makes a whole new piece. Only exact repeats
  (a note saved again unchanged) deduplicate.
- **Overhead dominates the smallest notes.** We expect roughly 100 to 250 bytes of overhead per stored
  version (manifest row, index rows, compression frame, page slack), so notes of **200 B to 1 KB will
  likely show negative or near-zero savings**; 4 to 8 KB notes should do better (20% to 50%).
- **1 and 2 KiB average pieces won't rescue small notes.** Notes below the minimum piece size are one piece
  whatever the setting; smaller pieces help only the 4 to 8 KB notes a little, and add per-piece overhead.
- **zstd dictionaries are the most likely help:** we expect them to add **10 to 25 points** of savings on
  notes, because a dictionary gives each small note the "memory" of typical text that it lacks on its own.
- If dedup doesn't help small notes, the results will say so in a plain sentence.

## Chunk-size sweep

- The 1 and 2 KiB averages will be **worse in total stored size** on every corpus except possibly `edits`
  (slightly better dedup), because each extra piece costs index and frame overhead.
- The chosen default will most likely be the **8 or 16 KiB** average.
- zstd level 19 will save a few more points than level 3 and ingest several times slower; the 2× speed rule
  will likely keep level 3 or 9.

## Correctness and speed

- **Exact rebuild: 100%** of items on every corpus. Anything less fails the run.
- **Ingest:** limited by the plain-Python chunker, about **5 to 10 MB/s** on this laptop.
- **Rebuild:** no chunking needed (decompress and hash only), so **at least 50 MB/s**.
- **Reading one note:** median **under 5 ms**.

## Keyword search ([search-questions.yaml](search-questions.yaml))

- **Same-words questions:** the answer is in the top 5 for **at least 70%** of them.
- **Different-words questions:** **at most 40%**. This is the expected weakness of keyword search, and the
  evidence for or against adding embeddings later.
- Keyword ranking (BM25) beats the naive word-count baseline on both kinds.
