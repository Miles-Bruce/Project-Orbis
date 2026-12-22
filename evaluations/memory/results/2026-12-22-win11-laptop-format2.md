# Memory store benchmark results: 2026-12-22, win11-laptop-format2

> Made from [2026-12-22-win11-laptop-format2.json](2026-12-22-win11-laptop-format2.json) by `python -m orbis.memory.bench`. Plan: [milestone-3.md](../../../docs/milestone-3.md). Expectations, written before this run: [expectations.md](../expectations.md). Timings are true only for this machine.

> **Note:** Re-rendered from the unchanged JSON to fix one sentence: the file growth after a dictionary is retired was printed as -35.4%; it grew by 54.8%.

- **Machine:** win11-laptop-format2 (Windows 11, Intel64 Family 6 Model 154 Stepping 3, GenuineIntel, 16 logical CPUs)
- **Python** 3.13.2, **zstd** 1.6.0, **SQLite** 3.45.3
- **ORBIS** 0.4.0.dev0, commit `385886a`
- **Timings:** median of 3 run(s), one at a time. Size-only runs used 8 parallel workers and skipped SQLite's syncing to disk (the file comes out the same); their timings are not shown.
- **Scale:** full

**Savings** = 1 - stored bytes / logical bytes, where stored bytes is the size of the `memory.db` file after `VACUUM` (every index, manifest, dictionary and page overhead included). Negative means the store is bigger than the input. **Dedup ratio** = logical bytes / unique piece bytes; **compression ratio** = unique piece bytes / stored piece bytes.

## Exact rebuild

**785,102 of 785,102 stored versions rebuilt exactly** (SHA-256 compared with the original) across every run below.

## Per corpus, default settings (cdc-8k-z3: pieces of 2, 8 and 64 KiB min, average and max; zstd 3)

| Corpus | Versions | Logical MB | Stored MB | Savings | Dedup | Compression | Ingest MB/s | Chunker alone MB/s | Rebuild MB/s | One read ms (median / p95) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `orbis-history` | 3,417 | 25.53 | 3.62 | **85.8%** | 4.44 | 2.24 | 0.63 | 7.99 | 17.76 | 0.31 / 0.83 |
| `python-stdlib` | 1,735 | 34.15 | 10.55 | **69.1%** | 1.00 | 3.82 | 1.11 | 6.97 | 28.86 | 0.28 / 1.81 |
| `edits` | 765 | 11.80 | 4.81 | **59.2%** | 1.39 | 2.07 | 0.91 | 13.74 | 58.38 | 0.25 / 0.47 |
| `traces` | 75 | 1.52 | 0.62 | **59.3%** | 1.16 | 2.76 | 1.15 | 7.38 | 25.05 | 0.70 / 1.26 |
| `notes` | 6,003 | 12.45 | 9.58 | **23.0%** | 1.01 | 1.81 | 0.17 | 12.95 | 7.51 | 0.28 / 0.60 |
| `random` | 32 | 33.55 | 34.02 | **-1.4%** | 1.00 | 1.00 | 2.66 | 6.61 | 58.30 | 17.65 / 20.19 |
| `precompressed` | 28 | 7.21 | 7.33 | **-1.7%** | 1.00 | 1.01 | 2.48 | 6.76 | 59.97 | 3.62 / 5.31 |

## Per corpus, the settings the store ships with (cdc-2k-z19)

These are the defaults `orbis memory` uses after this run's sweep. Where this run didn't measure a corpus or a timing at these settings, the table says so; the numbers above are unchanged.

| Corpus | Versions | Logical MB | Stored MB | Savings | Dedup | Compression | Ingest MB/s | Chunker alone MB/s | Rebuild MB/s | One read ms (median / p95) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `orbis-history` | 3,417 | 25.53 | 2.77 | **89.1%** | 7.30 | 2.06 | 0.54 | 7.02 | 10.70 | 0.57 / 1.73 |
| `python-stdlib` | 1,735 | 34.15 | 12.89 | **62.3%** | 1.01 | 3.29 | 0.80 | 6.65 | 14.48 | 0.71 / 5.07 |
| `edits` | 765 | 11.80 | 3.04 | **74.2%** | 3.06 | 1.85 | 1.25 | 13.27 | 31.90 | 0.39 / 0.78 |
| `traces` | 75 | 1.52 | 0.62 | **59.3%** | 1.48 | 2.31 | 0.93 | 6.66 | 12.05 | 1.27 / 3.48 |
| `notes` | 6,003 | 12.45 | 7.74 | **37.9%** | 1.34 | 1.71 | 0.17 | 15.18 | 13.21 | 0.11 / 0.33 |
| `random` | 32 | 33.55 | 35.08 | **-4.6%** | 1.00 | 1.00 | 2.16 | 6.54 | 18.88 | 55.77 / 64.33 |
| `precompressed` | 28 | 7.21 | 7.55 | **-4.7%** | 1.00 | 1.01 | 2.12 | 6.75 | 18.32 | 11.80 / 17.17 |

Ingest is the whole store, as an agent or the owner would see it: the secret check, chunking, hashing, compression and one durable SQLite transaction per stored version (it waits for the disk). "Chunker alone" is cutting the same data into pieces and nothing else.

What each corpus is:

- `orbis-history`: Every committed snapshot of this repository up to v0.3.0 (first-parent history), oldest first; each file of each snapshot is one item. The best case for deduplication. 34 item(s) were left out because they contain an API-key shape, which the store refuses.
- `python-stdlib`: The .py files of the standard library of the Python running the suite, one snapshot: ordinary unique text and code.
- `edits`: 15 documents (this repository's docs at v0.3.0), each put through 50 rounds of 1 to 3 seeded random edits (insert, delete or replace up to 80 bytes); every version is stored.
- `traces`: Trace events (JSON Lines) of scripted runs of the examples (hello-file x25, injection-guard x25, changelog x25), made fresh for each benchmark run, so timestamps and run IDs differ from run to run.
- `notes`: 2000 short notes of 200 B to 8 KB (sizes spread evenly on a log scale) made from sentences of this repository's docs at v0.3.0, each saved in 1 to 5 versions with a small edit between versions (a word changed, a sentence added, a line removed).
- `random`: 32 MiB of seeded random bytes in items of 1 MiB: the worst case.
- `precompressed`: Zip files (deflate) and greyscale PNG images that the suite makes from the stdlib corpus, alternating, 64 source files each: data that is already compressed.

## Against the baselines (savings; the store at default settings)

| Corpus | Store | gzip-per-file | zstd3-per-file | zstd19-per-file | tar-gzip | tar-zstd3 | tar-zstd19 | tar-zstd19-long | git-pack | Store loses to |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `orbis-history` | **85.8%** | 62.8% | 61.4% | 63.6% | 67.5% | 95.7% | 98.6% | 98.6% | 98.1% | tar-zstd3, tar-zstd19, tar-zstd19-long, git-pack |
| `python-stdlib` | **69.1%** | 78.9% | 77.2% | 80.6% | 80.3% | 79.8% | 85.3% | 85.5% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `edits` | **59.2%** | 56.2% | 54.9% | 57.5% | 62.2% | 96.9% | 99.0% | 99.0% |  | tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `traces` | **59.3%** | 66.0% | 66.5% | 68.5% | 75.4% | 92.7% | 94.0% | 94.0% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `notes` | **23.0%** | 45.8% | 45.0% | 46.4% | 65.1% | 90.9% | 96.9% | 96.9% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `random` | **-1.4%** | -0.0% | -0.0% | -0.0% | -0.0% | -0.1% | -0.1% | -0.1% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `precompressed` | **-1.7%** | 0.9% | 0.7% | 1.1% | 0.8% | 0.9% | 1.1% | 1.1% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |

Baselines:

- `gzip-per-file`: Each item gzipped on its own (level 6)
- `zstd3-per-file`: Each item compressed with zstd level 3 on its own
- `zstd19-per-file`: Each item compressed with zstd level 19 on its own
- `tar-gzip`: One tar archive of every item, gzipped (level 6)
- `tar-zstd3`: One tar archive of every item, zstd level 3
- `tar-zstd19`: One tar archive of every item, zstd level 19
- `tar-zstd19-long`: One tar archive, zstd level 19 with long-distance matching (128 MiB window)
- `git-pack`: git's own packed size of the commits up to v0.3.0 (git pack-objects, defaults)

## What each part adds (savings)

| Corpus | Dedup only (no compression) | Fixed-size 8 KiB pieces + zstd 3 | Content-defined pieces + zstd 3 | Content-defined + zstd 3 + dictionary |
|---|---:|---:|---:|---:|
| `orbis-history` | 70.7% | 85.1% | 85.8% | 86.0% |
| `python-stdlib` | -5.1% | 68.6% | 69.1% | 70.7% |
| `edits` | 22.1% | 50.0% | 59.2% | 65.4% |
| `traces` | 2.2% | 64.2% | 59.3% | 62.8% |
| `notes` | -26.6% | 22.9% | 23.0% | 49.2% |
| `random` | -1.4% | -1.5% | -1.4% | -1.6% |
| `precompressed` | -2.3% | -1.8% | -1.7% | -1.7% |

## Small notes (`notes`), reported separately

**Whether deduplication helps small notes depends on the piece size.** At the default before the sweep, 8 KiB pieces (`cdc-8k-z3`), deduplication does not help small notes: the dedup ratio is 1.011, so 1.1% of the bytes were repeats the store could share, and the savings are 23.0%. At the settings the store ships with (`cdc-2k-z19`), deduplication helps small notes: the dedup ratio is 1.337, so 25.2% of the bytes were repeats the store could share, and the savings are 37.9%. A note smaller than one piece is stored whole again each time it changes; smaller pieces let the unchanged parts of an edited note be shared.

All overhead is counted: the file is 9.58 MB for 6,003 stored versions (average 2,075 bytes each); everything other than piece data (manifests, indexes, names, page slack) comes to **466 bytes per version**.

Each size class below is stored in its own file, so its overhead is its own.

| Setting | All notes | Dedup | Overhead per version (bytes) | 200 B to 1 KB | 1 to 4 KB | 4 to 8 KB | 200 to 300 B |
|---|---:|---:|---:|---:|---:|---:|---:|
| `cdc-1k-z3` | 40.1% | 1.579 | 411 | -3.9% | 33.3% | 53.8% | -61.4% |
| `cdc-1k-z3-dict` | 58.0% | 1.579 | 345 | 11.5% | 48.4% | 61.7% | -50.2% |
| `cdc-1k-z9` | 40.9% | 1.579 | 405 | -3.3% | 34.4% | 54.3% | -61.4% |
| `cdc-1k-z9-dict` | 58.9% | 1.579 | 342 | 14.4% | 50.7% | 63.7% | -47.9% |
| `cdc-1k-z19` | 41.3% | 1.579 | 401 | -2.3% | 34.4% | 54.3% | -59.2% |
| `cdc-1k-z19-dict` | 60.0% | 1.579 | 338 | 15.0% | 51.2% | 64.0% | -47.9% |
| `cdc-2k-z3` | 37.0% | 1.337 | 386 | -2.3% | 28.8% | 50.0% | -61.4% |
| `cdc-2k-z3-dict` | 56.9% | 1.337 | 300 | 12.8% | 46.3% | 60.2% | -50.2% |
| `cdc-2k-z9` | 37.7% | 1.337 | 382 | -2.0% | 29.9% | 50.3% | -61.4% |
| `cdc-2k-z9-dict` | 58.7% | 1.337 | 288 | 14.4% | 49.2% | 62.1% | -47.9% |
| `cdc-2k-z19` | 37.9% | 1.337 | 382 | -1.4% | 30.3% | 50.3% | -61.4% |
| `cdc-2k-z19-dict` | 59.9% | 1.337 | 283 | 15.0% | 49.8% | 63.0% | -47.9% |
| `cdc-4k-z3` | 26.8% | 1.116 | 468 | -2.7% | 23.9% | 33.1% | -61.4% |
| `cdc-4k-z3-dict` | 53.1% | 1.116 | 297 | 12.1% | 43.2% | 51.6% | -50.2% |
| `cdc-4k-z9` | 27.6% | 1.116 | 467 | -2.7% | 25.4% | 33.7% | -61.4% |
| `cdc-4k-z9-dict` | 55.1% | 1.116 | 285 | 14.7% | 46.8% | 54.4% | -47.9% |
| `cdc-4k-z19` | 27.9% | 1.116 | 467 | -2.0% | 25.5% | 34.1% | -61.4% |
| `cdc-4k-z19-dict` | 56.4% | 1.116 | 279 | 15.0% | 47.5% | 55.5% | -47.9% |
| `cdc-8k-raw` | -26.6% | 1.011 | 573 | -40.0% | -43.8% | -14.9% | -88.3% |
| `cdc-8k-z3` | 23.0% | 1.011 | 466 | -2.7% | 23.2% | 26.5% | -61.4% |
| `cdc-8k-z3-dict` | 49.2% | 1.011 | 320 | 12.1% | 42.6% | 35.3% | -50.2% |
| `cdc-8k-z9` | 23.6% | 1.011 | 473 | -2.7% | 24.5% | 26.5% | -61.4% |
| `cdc-8k-z9-dict` | 51.9% | 1.011 | 300 | 14.7% | 46.2% | 44.4% | -47.9% |
| `cdc-8k-z19` | 23.8% | 1.011 | 476 | -2.0% | 24.6% | 26.5% | -61.4% |
| `cdc-8k-z19-dict` | 53.2% | 1.011 | 295 | 15.0% | 47.1% | 46.3% | -47.9% |
| `cdc-16k-z3` | 22.9% | 1.002 | 461 | -2.7% | 22.8% | 26.0% | -61.4% |
| `cdc-16k-z3-dict` | 48.4% | 1.002 | 331 | 12.1% | 42.6% | 34.2% | -50.2% |
| `cdc-16k-z9` | 23.4% | 1.002 | 469 | -2.7% | 23.9% | 26.0% | -61.4% |
| `cdc-16k-z9-dict` | 51.3% | 1.002 | 308 | 14.7% | 46.4% | 43.3% | -47.9% |
| `cdc-16k-z19` | 23.6% | 1.002 | 473 | -2.0% | 24.1% | 26.0% | -61.4% |
| `cdc-16k-z19-dict` | 52.6% | 1.002 | 302 | 15.0% | 47.1% | 45.3% | -47.9% |
| `cdc-32k-z3` | 22.9% | 1.001 | 461 | -2.7% | 22.8% | 26.0% | -61.4% |
| `cdc-32k-z3-dict` | 48.3% | 1.001 | 333 | 12.1% | 42.6% | 34.0% | -50.2% |
| `cdc-32k-z9` | 23.4% | 1.001 | 469 | -2.7% | 23.9% | 26.0% | -61.4% |
| `cdc-32k-z9-dict` | 51.3% | 1.001 | 308 | 14.7% | 46.4% | 43.1% | -47.9% |
| `cdc-32k-z19` | 23.6% | 1.001 | 473 | -2.0% | 24.1% | 26.0% | -61.4% |
| `cdc-32k-z19-dict` | 52.6% | 1.001 | 302 | 15.0% | 47.1% | 44.2% | -47.9% |
| `fixed-8k-z3` | 22.9% | 1.001 | 461 | -2.7% | 22.8% | 26.0% | -61.4% |
| baseline `zstd3-per-file` | 45.0% |  |  | 31.3% | 43.1% | 49.1% | 24.0% |
| baseline `zstd19-per-file` | 46.4% |  |  | 32.4% | 44.1% | 50.7% | 25.4% |
| baseline `tar-zstd3` | 90.9% |  |  | 86.3% | 92.6% | 93.5% | 76.0% |
| baseline `tar-zstd19` | 96.9% |  |  | 90.6% | 96.4% | 97.3% | 79.4% |

Best setting for notes alone: `cdc-1k-z19-dict`.

## Shrink round: small notes against their raw size

Goal, set before this run: notes under 1 KB take no more space than raw, at the settings the store ships with (`cdc-2k-z19`, no dictionary). The test is the whole file: stored bytes per version must be at most raw bytes per version. Each class is stored in a file of its own. A store file holding nothing is 61,440 bytes (the schema and empty indexes); it is part of every file, and the column without it shows the cost per note once a store holds anything else.

| Notes | Versions | Raw bytes per version | `cdc-2k-z19` per version | Without the empty file | Savings | Goal | `cdc-2k-z19-dict` per version | Savings |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| all notes | 6,003 | 2,075 | 1,289 | 1,279 | 37.9% |  | 832 | 59.9% |
| 200 B to 1 KB | 2,714 | 469 | 475 | 453 | -1.4% | missed | 398 | 15.0% |
| 1 to 4 KB | 2,170 | 2,139 | 1,491 | 1,463 | 30.3% |  | 1,074 | 49.8% |
| 4 to 8 KB | 1,119 | 5,844 | 2,906 | 2,851 | 50.3% |  | 2,160 | 63.0% |
| 200 to 300 B | 756 | 242 | 390 | 309 | -61.4% | missed | 358 | -47.9% |

**What a dictionary adds to the cost of forget.** All notes (6,003 versions) stored with `cdc-2k-z19-dict`, the dictionary (25,586 bytes) trained on the first 10%. Forgetting a note stored after training took 167 ms. Forgetting a note the dictionary learned from took 2,126 ms: the dictionary was retired and 6,293 pieces and notes (8.03 MB before compression) were recompressed without it, and the file grew from 4,997,120 to 7,737,344 bytes (+54.8%) until a new dictionary is trained. Both times include the `VACUUM` every forget runs; median of 3 run(s).

## Chunk size, zstd level and dictionary sweep (total over the text corpora)

Rule, fixed before the sweep: the setting with the smallest total stored size across the text corpora (orbis-history, python-stdlib, edits, traces, notes), unless it ingests more than 2 times slower than the runner-up, in which case the faster one wins.

| Setting | Total stored MB | Total savings | `orbis-history` | `python-stdlib` | `edits` | `traces` | `notes` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `cdc-2k-z19-dict` | 21.68 | 74.6% | 89.2% | 67.3% | 80.8% | 66.3% | 59.9% |
| `cdc-4k-z19-dict` | 22.03 | 74.2% | 87.3% | 71.5% | 74.1% | 63.4% | 56.4% |
| `cdc-2k-z9-dict` | 22.26 | 74.0% | 89.2% | 66.3% | 80.2% | 66.3% | 58.7% |
| `cdc-8k-z19-dict` | 22.50 | 73.7% | 86.4% | 74.3% | 67.1% | 65.0% | 53.2% |
| `cdc-32k-z19-dict` | 22.59 | 73.6% | 86.2% | 77.1% | 59.7% | 60.7% | 52.6% |
| `cdc-4k-z9-dict` | 22.62 | 73.5% | 87.3% | 70.4% | 73.6% | 63.4% | 55.1% |
| `cdc-16k-z19-dict` | 22.70 | 73.4% | 86.1% | 75.9% | 62.4% | 60.1% | 52.6% |
| `cdc-8k-z9-dict` | 23.14 | 72.9% | 86.3% | 73.2% | 66.6% | 64.7% | 51.9% |
| `cdc-32k-z9-dict` | 23.24 | 72.8% | 86.1% | 75.9% | 59.3% | 60.1% | 51.3% |
| `cdc-16k-z9-dict` | 23.42 | 72.6% | 86.1% | 74.7% | 61.6% | 60.1% | 51.3% |
| `cdc-1k-z19-dict` | 23.49 | 72.5% | 90.3% | 59.6% | 85.7% | 63.4% | 60.0% |
| `cdc-2k-z3-dict` | 23.55 | 72.4% | 89.1% | 63.6% | 79.3% | 65.3% | 56.9% |
| `cdc-4k-z3-dict` | 23.92 | 72.0% | 87.2% | 67.9% | 72.3% | 63.1% | 53.1% |
| `cdc-1k-z9-dict` | 24.13 | 71.8% | 90.3% | 58.3% | 85.3% | 63.1% | 58.9% |
| `cdc-8k-z3-dict` | 24.57 | 71.2% | 86.0% | 70.7% | 65.4% | 62.8% | 49.2% |
| `cdc-32k-z3-dict` | 24.96 | 70.8% | 85.8% | 73.1% | 56.9% | 59.1% | 48.3% |
| `cdc-16k-z3-dict` | 25.05 | 70.7% | 85.7% | 72.0% | 59.6% | 58.5% | 48.4% |
| `cdc-1k-z3-dict` | 25.20 | 70.5% | 90.3% | 55.8% | 84.5% | 62.8% | 58.0% |
| `cdc-2k-z19` | 27.06 | 68.3% | 89.1% | 62.3% | 74.2% | 59.3% | 37.9% |
| `cdc-2k-z9` | 27.31 | 68.0% | 89.1% | 61.7% | 74.0% | 59.3% | 37.7% |
| `cdc-4k-z19` | 27.68 | 67.6% | 87.1% | 67.9% | 67.2% | 61.8% | 27.9% |
| `cdc-4k-z9` | 27.92 | 67.3% | 87.0% | 67.5% | 66.9% | 61.2% | 27.6% |
| `cdc-32k-z19` | 28.01 | 67.2% | 85.9% | 75.1% | 50.9% | 59.3% | 23.6% |
| `cdc-8k-z19` | 28.03 | 67.2% | 86.0% | 71.6% | 60.1% | 62.6% | 23.8% |
| `cdc-2k-z3` | 28.05 | 67.2% | 89.0% | 60.1% | 73.7% | 58.3% | 37.0% |
| `cdc-16k-z19` | 28.25 | 66.9% | 85.8% | 73.6% | 53.6% | 58.5% | 23.6% |
| `cdc-8k-z9` | 28.29 | 66.9% | 86.0% | 71.0% | 59.8% | 62.3% | 23.6% |
| `cdc-32k-z9` | 28.51 | 66.6% | 85.8% | 74.3% | 49.7% | 58.3% | 23.4% |
| `cdc-16k-z9` | 28.56 | 66.6% | 85.7% | 73.0% | 53.2% | 57.7% | 23.4% |
| `cdc-4k-z3` | 28.76 | 66.3% | 86.8% | 65.8% | 66.3% | 60.4% | 26.8% |
| `cdc-1k-z19` | 29.15 | 65.9% | 90.2% | 52.3% | 80.2% | 52.9% | 41.3% |
| `cdc-8k-z3` | 29.19 | 65.8% | 85.8% | 69.1% | 59.2% | 59.3% | 23.0% |
| `cdc-1k-z9` | 29.34 | 65.7% | 90.2% | 51.9% | 80.2% | 52.9% | 40.9% |
| `cdc-32k-z3` | 29.50 | 65.5% | 85.5% | 72.0% | 49.1% | 59.1% | 22.9% |
| `cdc-16k-z3` | 29.57 | 65.4% | 85.4% | 71.0% | 51.9% | 57.7% | 22.9% |
| `cdc-1k-z3` | 30.00 | 64.9% | 90.1% | 50.5% | 79.9% | 52.3% | 40.1% |
| `fixed-8k-z3` | 30.58 | 64.2% | 85.1% | 68.6% | 50.0% | 64.2% | 22.9% |
| `cdc-8k-raw` | 69.82 | 18.3% | 70.7% | -5.1% | 22.1% | 2.2% | -26.6% |

Ingest speed of the two smallest (text corpora, timed): `cdc-2k-z19-dict` 0.37 MB/s, `cdc-4k-z19-dict` 0.42 MB/s.

**Chosen default: `cdc-2k-z19-dict`** (smallest total stored size across the text corpora; the runner-up (cdc-4k-z19-dict) is 1.11 times as fast, within 2x).

zstd level at 8 KiB pieces, timed (text corpora):

| Setting | Total savings | Ingest MB/s | Rebuild MB/s |
|---|---:|---:|---:|
| `cdc-8k-z19` | 67.2% | 0.48 | 19.10 |
| `cdc-8k-z3` | 65.8% | 0.53 | 18.82 |
| `cdc-8k-z9` | 66.9% | 0.52 | 18.69 |

## Expectations, checked

| Expectation (from expectations.md) | Measured | Result |
|---|---:|---:|
| `orbis-history`: savings at least 90% | 85.8% | **did not hold** |
| `orbis-history`: beats zstd per file by a wide margin (read as: at least 20 points) | 24.4 points ahead of zstd 3 per file | **held** |
| `orbis-history`: loses to git's packed size | store 85.8%, git's packed size 98.1% | **held** |
| `orbis-history`: loses to tar + zstd 19 long-distance | store 85.8%, tar + zstd 19 long-distance 98.6% | **held** |
| `python-stdlib`: savings 60% to 75% | 69.1% | **held** |
| `python-stdlib`: loses to zstd per file (level 3) | store 69.1%, zstd 3 per file 77.2% | **held** |
| `python-stdlib`: loses to tar + zstd 19 by at least 5 points | 16.2 points behind | **held** |
| `edits`: savings at least 85% | 59.2% | **did not hold** |
| `edits`: content-defined pieces beat fixed-size pieces by at least 30 points | 9.2 points | **did not hold** |
| `traces`: savings 70% to 95% | 59.3% | **did not hold** |
| `traces`: close to tar + zstd, maybe a little worse (read as: at most 10 points worse than tar + zstd 3) | 33.4 points behind tar + zstd 3 | **did not hold** |
| `random`: savings between -2% and 0% | -1.39% | **held** |
| `random`: never below -5% | -1.39% | **held** |
| `precompressed`: savings between -3% and +5% | -1.67% | **held** |
| `notes`: savings between -40% and +45% | 23.0% | **held** |
| `notes`: tar + zstd of all versions saves 60% or more | 90.9% | **held** |
| `notes`: the store loses to tar + zstd of all versions | store 23.0%, tar + zstd 3 90.9% | **held** |
| `notes`: the store loses to zstd per note | store 23.0%, zstd 3 per note 45.0% | **held** |
| `notes`: dedup ratio at most 1.15 | 1.011 | **held** |
| `notes` 200 B to 1 KB: negative or near-zero savings (read as: at most +5%) | -2.7% | **held** |
| `notes` 4 to 8 KB: savings 20% to 50% | 26.5% | **held** |
| `notes`: about 100 to 250 bytes of overhead per stored version | 466 bytes | **did not hold** |
| `notes`: 1 and 2 KiB pieces don't rescue small notes (read as: no more than 2 points better than 8 KiB) | best of 1 and 2 KiB 40.1%, 8 KiB 23.0% | **did not hold** |
| `notes`: a zstd dictionary adds 10 to 25 points | 26.1 points | **did not hold** |
| Sweep: 1 and 2 KiB pieces are worse in total stored size than 8 KiB on every text corpus except possibly `edits` (zstd 3, no dictionary) | worse in 4 of 8 comparisons | **did not hold** |
| Sweep: the chosen default is the 8 or 16 KiB average | cdc-2k-z19-dict | **did not hold** |
| Sweep: zstd 19 saves a few more points than zstd 3 (read as: 1 to 10 points, text corpora, 8 KiB) | 1.4 points | **held** |
| Sweep: zstd 19 ingests several times slower than zstd 3 (read as: at least 2 times) | 1.11 times slower | **did not hold** |
| Sweep: the 2x speed rule keeps level 3 or 9 | level 19 | **did not hold** |
| Exact rebuild: 100% of items on every corpus | 785,102 of 785,102 versions | **held** |
| Ingest: about 5 to 10 MB/s (text corpora, default settings) | 0.53 MB/s | **did not hold** |
| Rebuild: at least 50 MB/s (text corpora, default settings) | 18.82 MB/s | **did not hold** |
| Reading one note: median under 5 ms | 0.275 ms | **held** |
| Keyword search, same-words questions: answer in the top 5 for at least 70% | measured in step 4 (search is not built yet) | not measured |
| Keyword search, different-words questions: at most 40% | measured in step 4 (search is not built yet) | not measured |
| Keyword ranking (BM25) beats the naive word-count baseline on both kinds | measured in step 4 (search is not built yet) | not measured |

## Limits of these numbers

- Timings are for this one machine and change with load, power settings and temperature.
- The `traces` corpus is made fresh for each run, so its timestamps and run IDs (and so its sizes) differ slightly from run to run.
- `orbis-history` is small (one repository's short history) and is the best case for deduplication; a larger multi-release codebase would be a fairer test but needs a download.
- With a dictionary, the first 10% of each corpus is stored first, the dictionary is trained on those pieces (about 1/50 of their size, 1 to 64 KiB), and the rest is stored with it. Its bytes are in the file size.
- `python-stdlib` and `precompressed` depend on the Python version running the suite.
