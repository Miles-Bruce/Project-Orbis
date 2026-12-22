# Memory store benchmark results: 2026-12-22, win11-laptop-index

> Made from [2026-12-22-win11-laptop-index.json](2026-12-22-win11-laptop-index.json) by `python -m orbis.memory.bench`. Plan: [milestone-3.md](../../../docs/milestone-3.md). Expectations, written before this run: [expectations.md](../expectations.md). Timings are true only for this machine.

- **Machine:** win11-laptop-index (Windows 11, Intel64 Family 6 Model 154 Stepping 3, GenuineIntel, 16 logical CPUs)
- **Python** 3.13.2, **zstd** 1.6.0, **SQLite** 3.45.3
- **ORBIS** 0.4.0.dev0, commit `ca4d028`
- **Timings:** median of 3 run(s), one at a time. Size-only runs used 8 parallel workers and skipped SQLite's syncing to disk (the file comes out the same); their timings are not shown.
- **Scale:** full

**Savings** = 1 - stored bytes / logical bytes, where stored bytes is the size of the `memory.db` file after `VACUUM` (every index, manifest, dictionary and page overhead included). Negative means the store is bigger than the input. **Dedup ratio** = logical bytes / unique piece bytes; **compression ratio** = unique piece bytes / stored piece bytes.

## Exact rebuild

**860,358 of 860,358 stored versions rebuilt exactly** (SHA-256 compared with the original) across every run below.

## Per corpus, default settings (cdc-8k-z3: pieces of 2, 8 and 64 KiB min, average and max; zstd 3)

| Corpus | Versions | Logical MB | Stored MB | Savings | Dedup | Compression | Ingest MB/s | Chunker alone MB/s | Rebuild MB/s | One read ms (median / p95) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `orbis-history` | 3,417 | 25.53 | 3.64 | **85.7%** | 4.44 | 2.24 | 0.80 | 15.03 | 45.96 | 0.15 / 0.29 |
| `python-stdlib` | 1,735 | 34.15 | 10.56 | **69.1%** | 1.00 | 3.82 | 1.71 | 13.57 | 76.24 | 0.18 / 0.65 |
| `edits` | 765 | 11.80 | 4.83 | **59.1%** | 1.39 | 2.07 | 1.36 | 13.73 | 61.39 | 0.23 / 0.42 |
| `traces` | 75 | 1.57 | 0.64 | **59.2%** | 1.15 | 2.78 | 1.80 | 14.16 | 73.49 | 0.23 / 0.42 |
| `notes` | 6,003 | 12.45 | 9.60 | **22.9%** | 1.01 | 1.81 | 0.24 | 25.61 | 20.26 | 0.09 / 0.22 |
| `random` | 32 | 33.55 | 34.04 | **-1.4%** | 1.00 | 1.00 | 4.57 | 13.38 | 132.80 | 7.37 / 8.04 |
| `precompressed` | 28 | 7.21 | 7.34 | **-1.9%** | 1.00 | 1.01 | 3.70 | 12.70 | 131.77 | 1.58 / 2.07 |

## Per corpus, the settings the store ships with (cdc-2k-z19)

These are the defaults `orbis memory` uses after this run's sweep. Where this run didn't measure a corpus or a timing at these settings, the table says so; the numbers above are unchanged.

| Corpus | Versions | Logical MB | Stored MB | Savings | Dedup | Compression | Ingest MB/s | Chunker alone MB/s | Rebuild MB/s | One read ms (median / p95) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `orbis-history` | 3,417 | 25.53 | 2.79 | **89.1%** | 7.30 | 2.06 | 0.77 | 13.29 | 27.37 | 0.22 / 0.61 |
| `python-stdlib` | 1,735 | 34.15 | 12.91 | **62.2%** | 1.01 | 3.29 | 0.86 | 12.73 | 35.57 | 0.28 / 1.94 |
| `edits` | 765 | 11.80 | 3.06 | **74.1%** | 3.06 | 1.85 | 1.27 | 13.34 | 33.64 | 0.39 / 0.96 |
| `traces` | 75 | 1.57 | 0.62 | **60.3%** | 1.53 | 2.32 | 1.52 | 13.91 | 34.65 | 0.41 / 1.17 |
| `notes` | 6,003 | 12.45 | 7.75 | **37.7%** | 1.34 | 1.71 | 0.21 | 15.40 | 14.94 | 0.10 / 0.32 |
| `random` | 32 | 33.55 | 35.10 | **-4.6%** | 1.00 | 1.00 | 3.88 | 12.65 | 47.64 | 21.33 / 23.26 |
| `precompressed` | 28 | 7.21 | 7.57 | **-5.0%** | 1.00 | 1.01 | 3.18 | 12.46 | 48.71 | 4.70 / 6.47 |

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
| `orbis-history` | **85.7%** | 62.8% | 61.4% | 63.6% | 67.5% | 95.7% | 98.6% | 98.6% | 98.1% | tar-zstd3, tar-zstd19, tar-zstd19-long, git-pack |
| `python-stdlib` | **69.1%** | 78.9% | 77.2% | 80.6% | 80.3% | 79.8% | 85.3% | 85.5% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `edits` | **59.1%** | 56.2% | 54.9% | 57.5% | 62.2% | 96.9% | 99.0% | 99.0% |  | tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `traces` | **59.2%** | 65.9% | 66.5% | 68.5% | 74.9% | 92.9% | 94.1% | 94.1% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `notes` | **22.9%** | 45.8% | 45.0% | 46.4% | 65.1% | 90.9% | 96.9% | 96.9% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `random` | **-1.4%** | -0.0% | -0.0% | -0.0% | -0.0% | -0.1% | -0.1% | -0.1% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |
| `precompressed` | **-1.9%** | 0.9% | 0.7% | 1.1% | 0.8% | 0.9% | 1.1% | 1.1% |  | gzip-per-file, zstd3-per-file, zstd19-per-file, tar-gzip, tar-zstd3, tar-zstd19, tar-zstd19-long |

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
| `orbis-history` | 70.6% | 85.1% | 85.7% | 85.9% |
| `python-stdlib` | -5.2% | 68.5% | 69.1% | 70.6% |
| `edits` | 22.0% | 49.8% | 59.1% | 65.3% |
| `traces` | 3.6% | 65.0% | 59.2% | 59.8% |
| `notes` | -26.7% | 22.7% | 22.9% | 49.1% |
| `random` | -1.4% | -1.6% | -1.4% | -1.6% |
| `precompressed` | -2.5% | -2.1% | -1.9% | -2.0% |

## Small notes (`notes`), reported separately

**Whether deduplication helps small notes depends on the piece size.** At the default before the sweep, 8 KiB pieces (`cdc-8k-z3`), deduplication does not help small notes: the dedup ratio is 1.011, so 1.1% of the bytes were repeats the store could share, and the savings are 22.9%. At the settings the store ships with (`cdc-2k-z19`), deduplication helps small notes: the dedup ratio is 1.337, so 25.2% of the bytes were repeats the store could share, and the savings are 37.7%. A note smaller than one piece is stored whole again each time it changes; smaller pieces let the unchanged parts of an edited note be shared.

All overhead is counted: the file is 9.60 MB for 6,003 stored versions (average 2,075 bytes each); everything other than piece data (manifests, indexes, names, page slack) comes to **468 bytes per version**.

Each size class below is stored in its own file, so its overhead is its own.

| Setting | All notes | Dedup | Overhead per version (bytes) | 200 B to 1 KB | 1 to 4 KB | 4 to 8 KB | 200 to 300 B |
|---|---:|---:|---:|---:|---:|---:|---:|
| `cdc-1k-z3` | 39.9% | 1.579 | 414 | -5.2% | 32.9% | 53.5% | -70.4% |
| `cdc-1k-z3-dict` | 57.9% | 1.579 | 348 | 10.2% | 48.0% | 61.4% | -59.2% |
| `cdc-1k-z9` | 40.8% | 1.579 | 408 | -4.6% | 34.0% | 54.0% | -70.4% |
| `cdc-1k-z9-dict` | 58.8% | 1.579 | 345 | 13.1% | 50.3% | 63.4% | -56.9% |
| `cdc-1k-z19` | 41.1% | 1.579 | 404 | -3.6% | 34.1% | 54.1% | -68.1% |
| `cdc-1k-z19-dict` | 59.9% | 1.579 | 340 | 13.8% | 50.9% | 63.8% | -56.9% |
| `cdc-2k-z3` | 36.8% | 1.337 | 389 | -3.6% | 28.4% | 49.7% | -70.4% |
| `cdc-2k-z3-dict` | 56.8% | 1.337 | 303 | 11.5% | 45.9% | 59.9% | -59.2% |
| `cdc-2k-z9` | 37.5% | 1.337 | 385 | -3.3% | 29.6% | 50.0% | -70.4% |
| `cdc-2k-z9-dict` | 58.5% | 1.337 | 291 | 13.1% | 48.8% | 61.9% | -56.9% |
| `cdc-2k-z19` | 37.7% | 1.337 | 385 | -2.7% | 29.9% | 50.0% | -70.4% |
| `cdc-2k-z19-dict` | 59.7% | 1.337 | 285 | 13.8% | 49.4% | 62.8% | -56.9% |
| `cdc-4k-z3` | 26.6% | 1.116 | 471 | -3.9% | 23.5% | 32.9% | -70.4% |
| `cdc-4k-z3-dict` | 52.9% | 1.116 | 300 | 10.9% | 42.8% | 51.3% | -59.2% |
| `cdc-4k-z9` | 27.5% | 1.116 | 469 | -3.9% | 25.0% | 33.5% | -70.4% |
| `cdc-4k-z9-dict` | 54.9% | 1.116 | 288 | 13.4% | 46.4% | 54.2% | -56.9% |
| `cdc-4k-z19` | 27.7% | 1.116 | 470 | -3.3% | 25.2% | 33.9% | -70.4% |
| `cdc-4k-z19-dict` | 56.3% | 1.116 | 282 | 13.8% | 47.1% | 55.3% | -56.9% |
| `cdc-8k-raw` | -26.7% | 1.011 | 576 | -41.3% | -44.2% | -15.1% | -97.3% |
| `cdc-8k-z3` | 22.9% | 1.011 | 468 | -3.9% | 22.9% | 26.2% | -70.4% |
| `cdc-8k-z3-dict` | 49.1% | 1.011 | 323 | 10.9% | 42.2% | 35.1% | -59.2% |
| `cdc-8k-z9` | 23.5% | 1.011 | 475 | -3.9% | 24.1% | 26.2% | -70.4% |
| `cdc-8k-z9-dict` | 51.7% | 1.011 | 303 | 13.4% | 45.8% | 44.2% | -56.9% |
| `cdc-8k-z19` | 23.7% | 1.011 | 479 | -3.3% | 24.2% | 26.2% | -70.4% |
| `cdc-8k-z19-dict` | 53.1% | 1.011 | 298 | 13.8% | 46.8% | 46.0% | -56.9% |
| `cdc-16k-z3` | 22.7% | 1.002 | 464 | -3.9% | 22.4% | 25.7% | -70.4% |
| `cdc-16k-z3-dict` | 48.2% | 1.002 | 334 | 10.9% | 42.2% | 33.9% | -59.2% |
| `cdc-16k-z9` | 23.3% | 1.002 | 472 | -3.9% | 23.6% | 25.7% | -70.4% |
| `cdc-16k-z9-dict` | 51.1% | 1.002 | 311 | 13.4% | 46.1% | 43.1% | -56.9% |
| `cdc-16k-z19` | 23.5% | 1.002 | 476 | -3.3% | 23.8% | 25.7% | -70.4% |
| `cdc-16k-z19-dict` | 52.5% | 1.002 | 305 | 13.8% | 46.8% | 45.1% | -56.9% |
| `cdc-32k-z3` | 22.7% | 1.001 | 463 | -3.9% | 22.4% | 25.7% | -70.4% |
| `cdc-32k-z3-dict` | 48.1% | 1.001 | 336 | 10.9% | 42.2% | 33.7% | -59.2% |
| `cdc-32k-z9` | 23.3% | 1.001 | 472 | -3.9% | 23.6% | 25.7% | -70.4% |
| `cdc-32k-z9-dict` | 51.1% | 1.001 | 310 | 13.4% | 46.1% | 42.9% | -56.9% |
| `cdc-32k-z19` | 23.5% | 1.001 | 475 | -3.3% | 23.8% | 25.7% | -70.4% |
| `cdc-32k-z19-dict` | 52.5% | 1.001 | 304 | 13.8% | 46.8% | 43.9% | -56.9% |
| `fixed-8k-z3` | 22.7% | 1.001 | 463 | -3.9% | 22.4% | 25.7% | -70.4% |
| baseline `zstd3-per-file` | 45.0% |  |  | 31.3% | 43.1% | 49.1% | 24.0% |
| baseline `zstd19-per-file` | 46.4% |  |  | 32.4% | 44.1% | 50.7% | 25.4% |
| baseline `tar-zstd3` | 90.9% |  |  | 86.3% | 92.6% | 93.5% | 76.0% |
| baseline `tar-zstd19` | 96.9% |  |  | 90.6% | 96.4% | 97.3% | 79.4% |

Best setting for notes alone: `cdc-1k-z19-dict`.

## Shrink round: small notes against their raw size

Goal, set before this run: notes under 1 KB take no more space than raw, at the settings the store ships with (`cdc-2k-z19`, no dictionary). The test is the whole file: stored bytes per version must be at most raw bytes per version. Each class is stored in a file of its own. A store file holding nothing is 77,824 bytes (the schema and empty indexes); it is part of every file, and the column without it shows the cost per note once a store holds anything else.

| Notes | Versions | Raw bytes per version | `cdc-2k-z19` per version | Without the empty file | Savings | Goal | `cdc-2k-z19-dict` per version | Savings |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| all notes | 6,003 | 2,075 | 1,292 | 1,279 | 37.7% |  | 835 | 59.7% |
| 200 B to 1 KB | 2,714 | 469 | 481 | 453 | -2.7% | missed | 404 | 13.8% |
| 1 to 4 KB | 2,170 | 2,139 | 1,499 | 1,463 | 29.9% |  | 1,082 | 49.4% |
| 4 to 8 KB | 1,119 | 5,844 | 2,921 | 2,851 | 50.0% |  | 2,174 | 62.8% |
| 200 to 300 B | 756 | 242 | 412 | 309 | -70.4% | missed | 379 | -56.9% |

**What a dictionary adds to the cost of forget.** All notes (6,003 versions) stored with `cdc-2k-z19-dict`, the dictionary (25,586 bytes) trained on the first 10%. Forgetting a note stored after training took 125 ms. Forgetting a note the dictionary learned from took 1,212 ms: the dictionary was retired and 6,293 pieces and notes (8.03 MB before compression) were recompressed without it, and the file grew from 5,013,504 to 7,753,728 bytes (+54.7%) until a new dictionary is trained. Both times include the `VACUUM` every forget runs; median of 3 run(s).

## Search: what it costs

The shipped settings three ways: search off (`cdc-2k-z19`), search as shipped (`cdc-2k-z19-search`), and a stored index forced at any size (`cdc-2k-z19-search-index`). As shipped, a scope is searched by reading its text until it holds 512 KiB of latest text; above that it gets a stored index, which is dropped again below 256 KiB. Each line is one scope in a file of its own. Sizes are whole files after `VACUUM`, per stored version, against search off. Search times are the median of 20 two-word searches (top 10) from timed runs.

Goal, written down before this run: with search on, notes under 1 KB take no more than 10% above their raw size (whole file per version against raw bytes per version). The other half of the goal, an index of at most 50% on the docs, is checked in the search results file.

| Data | Versions | Raw per version | Search off | As shipped | Searched by | Stored index forced | Search ms as shipped / forced | Goal (as shipped / forced) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `orbis-history` | 3,417 | 7,471 | 816 | 2,279 (+179.1%) | stored index | 2,279 (+179.1%) | 18.7 / 19.5 |  |
| `python-stdlib` | 1,735 | 19,684 | 7,439 | 10,010 (+34.6%) | stored index | 10,010 (+34.6%) | 20.0 / 20.5 |  |
| `edits` | 765 | 15,421 | 4,000 | 4,000 (+0.0%) | reading | 4,171 (+4.3%) | 24.0 / 0.5 |  |
| `traces` | 75 | 20,898 | 8,301 | 12,834 (+54.6%) | stored index | 12,834 (+54.6%) | 0.9 / 0.9 |  |
| `notes` | 6,003 | 2,075 | 1,292 | 1,430 (+10.7%) | stored index | 1,430 (+10.7%) | 3.3 / 3.4 |  |
| `random` | 32 | 1,048,576 | 1,096,832 | 1,096,832 (+0.0%) | reading | 1,096,832 (+0.0%) | 0.1 / 0.1 |  |
| `precompressed` | 28 | 257,404 | 270,190 | 270,190 (+0.0%) | reading | 270,190 (+0.0%) | 0.1 / 0.1 |  |
| `notes` 200 B to 1 KB | 2,714 | 469 | 481 | 484 (+0.6%) | reading | 525 (+9.1%) | 162.7 / 1.5 | met / **missed** |
| `notes` 1 to 4 KB | 2,170 | 2,139 | 1,499 | 1,629 (+8.7%) | stored index | 1,629 (+8.7%) | 1.7 / 1.4 |  |
| `notes` 4 to 8 KB | 1,119 | 5,844 | 2,921 | 3,346 (+14.5%) | stored index | 3,346 (+14.5%) | 1.8 / 1.8 |  |
| `notes` 200 to 300 B | 756 | 242 | 412 | 412 (+0.0%) | reading | 461 (+11.8%) | 38.7 / 0.3 | **missed** / **missed** |

Ingest MB/s, search off → as shipped (timed): `orbis-history` 0.77 → 0.32; `python-stdlib` 0.86 → 0.65; `edits` 1.27 → 1.13; `traces` 1.52 → 1.07; `notes` 0.21 → 0.05.

## Chunk size, zstd level and dictionary sweep (total over the text corpora)

Rule, fixed before the sweep: the setting with the smallest total stored size across the text corpora (orbis-history, python-stdlib, edits, traces, notes), unless it ingests more than 2 times slower than the runner-up, in which case the faster one wins.

| Setting | Total stored MB | Total savings | `orbis-history` | `python-stdlib` | `edits` | `traces` | `notes` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `cdc-2k-z19-dict` | 21.76 | 74.6% | 89.2% | 67.3% | 80.7% | 66.5% | 59.7% |
| `cdc-4k-z19-dict` | 22.10 | 74.1% | 87.2% | 71.4% | 73.9% | 63.9% | 56.3% |
| `cdc-2k-z9-dict` | 22.34 | 73.9% | 89.1% | 66.3% | 80.1% | 66.5% | 58.5% |
| `cdc-8k-z19-dict` | 22.60 | 73.6% | 86.3% | 74.2% | 66.9% | 63.7% | 53.1% |
| `cdc-32k-z19-dict` | 22.68 | 73.5% | 86.1% | 77.1% | 59.6% | 60.3% | 52.5% |
| `cdc-4k-z9-dict` | 22.69 | 73.5% | 87.2% | 70.4% | 73.5% | 63.9% | 54.9% |
| `cdc-16k-z19-dict` | 22.79 | 73.3% | 86.1% | 75.9% | 62.3% | 60.3% | 52.5% |
| `cdc-8k-z9-dict` | 23.24 | 72.8% | 86.2% | 73.1% | 66.4% | 63.4% | 51.7% |
| `cdc-32k-z9-dict` | 23.33 | 72.7% | 86.0% | 75.9% | 59.1% | 59.8% | 51.1% |
| `cdc-16k-z9-dict` | 23.51 | 72.5% | 86.0% | 74.6% | 61.4% | 59.8% | 51.1% |
| `cdc-1k-z19-dict` | 23.56 | 72.4% | 90.2% | 59.6% | 85.5% | 64.2% | 59.9% |
| `cdc-2k-z3-dict` | 23.63 | 72.4% | 89.1% | 63.5% | 79.1% | 65.5% | 56.8% |
| `cdc-4k-z3-dict` | 23.99 | 71.9% | 87.1% | 67.8% | 72.2% | 63.9% | 52.9% |
| `cdc-1k-z9-dict` | 24.20 | 71.7% | 90.2% | 58.3% | 85.1% | 63.9% | 58.8% |
| `cdc-8k-z3-dict` | 24.70 | 71.1% | 85.9% | 70.6% | 65.3% | 59.8% | 49.1% |
| `cdc-32k-z3-dict` | 25.06 | 70.7% | 85.7% | 73.1% | 56.8% | 57.9% | 48.1% |
| `cdc-16k-z3-dict` | 25.15 | 70.6% | 85.7% | 71.9% | 59.5% | 57.1% | 48.2% |
| `cdc-1k-z3-dict` | 25.27 | 70.4% | 90.2% | 55.8% | 84.3% | 63.7% | 57.9% |
| `cdc-2k-z19` | 27.13 | 68.3% | 89.1% | 62.2% | 74.1% | 60.3% | 37.7% |
| `cdc-2k-z9` | 27.39 | 68.0% | 89.0% | 61.7% | 73.8% | 59.8% | 37.5% |
| `cdc-4k-z19` | 27.75 | 67.5% | 87.0% | 67.9% | 67.1% | 63.2% | 27.7% |
| `cdc-4k-z9` | 27.98 | 67.3% | 87.0% | 67.5% | 66.8% | 62.9% | 27.5% |
| `cdc-32k-z19` | 28.09 | 67.1% | 85.8% | 75.1% | 50.7% | 60.0% | 23.5% |
| `cdc-2k-z3` | 28.12 | 67.1% | 88.9% | 60.0% | 73.6% | 58.7% | 36.8% |
| `cdc-8k-z19` | 28.16 | 67.1% | 86.0% | 71.6% | 59.9% | 60.0% | 23.7% |
| `cdc-16k-z19` | 28.34 | 66.9% | 85.7% | 73.6% | 53.5% | 58.2% | 23.5% |
| `cdc-8k-z9` | 28.41 | 66.8% | 85.9% | 71.0% | 59.7% | 59.8% | 23.5% |
| `cdc-32k-z9` | 28.61 | 66.5% | 85.7% | 74.3% | 49.5% | 57.7% | 23.3% |
| `cdc-16k-z9` | 28.66 | 66.5% | 85.7% | 73.0% | 53.1% | 56.9% | 23.3% |
| `cdc-4k-z3` | 28.82 | 66.3% | 86.7% | 65.7% | 66.2% | 61.8% | 26.6% |
| `cdc-1k-z19` | 29.22 | 65.8% | 90.1% | 52.3% | 80.1% | 54.0% | 41.1% |
| `cdc-8k-z3` | 29.27 | 65.8% | 85.7% | 69.1% | 59.1% | 59.2% | 22.9% |
| `cdc-1k-z9` | 29.41 | 65.6% | 90.1% | 51.8% | 80.1% | 54.0% | 40.8% |
| `cdc-32k-z3` | 29.60 | 65.4% | 85.4% | 72.0% | 48.9% | 57.7% | 22.7% |
| `cdc-16k-z3` | 29.67 | 65.3% | 85.3% | 70.9% | 51.8% | 56.9% | 22.7% |
| `cdc-1k-z3` | 30.06 | 64.8% | 90.1% | 50.4% | 79.7% | 54.0% | 39.9% |
| `fixed-8k-z3` | 30.65 | 64.2% | 85.1% | 68.5% | 49.8% | 65.0% | 22.7% |
| `cdc-8k-raw` | 69.91 | 18.2% | 70.6% | -5.2% | 22.0% | 3.6% | -26.7% |

Ingest speed of the two smallest (text corpora, timed): `cdc-2k-z19-dict` 0.47 MB/s, `cdc-4k-z19-dict` 0.57 MB/s.

**Chosen default: `cdc-2k-z19-dict`** (smallest total stored size across the text corpora; the runner-up (cdc-4k-z19-dict) is 1.20 times as fast, within 2x).

zstd level at 8 KiB pieces, timed (text corpora):

| Setting | Total savings | Ingest MB/s | Rebuild MB/s |
|---|---:|---:|---:|
| `cdc-8k-z19` | 67.1% | 0.69 | 46.81 |
| `cdc-8k-z3` | 65.8% | 0.75 | 46.68 |
| `cdc-8k-z9` | 66.8% | 0.73 | 46.43 |

## Expectations, checked

| Expectation (from expectations.md) | Measured | Result |
|---|---:|---:|
| `orbis-history`: savings at least 90% | 85.7% | **did not hold** |
| `orbis-history`: beats zstd per file by a wide margin (read as: at least 20 points) | 24.3 points ahead of zstd 3 per file | **held** |
| `orbis-history`: loses to git's packed size | store 85.7%, git's packed size 98.1% | **held** |
| `orbis-history`: loses to tar + zstd 19 long-distance | store 85.7%, tar + zstd 19 long-distance 98.6% | **held** |
| `python-stdlib`: savings 60% to 75% | 69.1% | **held** |
| `python-stdlib`: loses to zstd per file (level 3) | store 69.1%, zstd 3 per file 77.2% | **held** |
| `python-stdlib`: loses to tar + zstd 19 by at least 5 points | 16.3 points behind | **held** |
| `edits`: savings at least 85% | 59.1% | **did not hold** |
| `edits`: content-defined pieces beat fixed-size pieces by at least 30 points | 9.2 points | **did not hold** |
| `traces`: savings 70% to 95% | 59.2% | **did not hold** |
| `traces`: close to tar + zstd, maybe a little worse (read as: at most 10 points worse than tar + zstd 3) | 33.7 points behind tar + zstd 3 | **did not hold** |
| `random`: savings between -2% and 0% | -1.44% | **held** |
| `random`: never below -5% | -1.44% | **held** |
| `precompressed`: savings between -3% and +5% | -1.90% | **held** |
| `notes`: savings between -40% and +45% | 22.9% | **held** |
| `notes`: tar + zstd of all versions saves 60% or more | 90.9% | **held** |
| `notes`: the store loses to tar + zstd of all versions | store 22.9%, tar + zstd 3 90.9% | **held** |
| `notes`: the store loses to zstd per note | store 22.9%, zstd 3 per note 45.0% | **held** |
| `notes`: dedup ratio at most 1.15 | 1.011 | **held** |
| `notes` 200 B to 1 KB: negative or near-zero savings (read as: at most +5%) | -3.9% | **held** |
| `notes` 4 to 8 KB: savings 20% to 50% | 26.2% | **held** |
| `notes`: about 100 to 250 bytes of overhead per stored version | 468 bytes | **did not hold** |
| `notes`: 1 and 2 KiB pieces don't rescue small notes (read as: no more than 2 points better than 8 KiB) | best of 1 and 2 KiB 39.9%, 8 KiB 22.9% | **did not hold** |
| `notes`: a zstd dictionary adds 10 to 25 points | 26.1 points | **did not hold** |
| Sweep: 1 and 2 KiB pieces are worse in total stored size than 8 KiB on every text corpus except possibly `edits` (zstd 3, no dictionary) | worse in 4 of 8 comparisons | **did not hold** |
| Sweep: the chosen default is the 8 or 16 KiB average | cdc-2k-z19-dict | **did not hold** |
| Sweep: zstd 19 saves a few more points than zstd 3 (read as: 1 to 10 points, text corpora, 8 KiB) | 1.3 points | **held** |
| Sweep: zstd 19 ingests several times slower than zstd 3 (read as: at least 2 times) | 1.09 times slower | **did not hold** |
| Sweep: the 2x speed rule keeps level 3 or 9 | level 19 | **did not hold** |
| Exact rebuild: 100% of items on every corpus | 860,358 of 860,358 versions | **held** |
| Ingest: about 5 to 10 MB/s (text corpora, default settings) | 0.75 MB/s | **did not hold** |
| Rebuild: at least 50 MB/s (text corpora, default settings) | 46.68 MB/s | **did not hold** |
| Reading one note: median under 5 ms | 0.086 ms | **held** |
| Keyword search, same-words questions: answer in the top 5 for at least 70% | measured in step 4 (search is not built yet) | not measured |
| Keyword search, different-words questions: at most 40% | measured in step 4 (search is not built yet) | not measured |
| Keyword ranking (BM25) beats the naive word-count baseline on both kinds | measured in step 4 (search is not built yet) | not measured |

## Limits of these numbers

- Timings are for this one machine and change with load, power settings and temperature.
- The `traces` corpus is made fresh for each run, so its timestamps and run IDs (and so its sizes) differ slightly from run to run.
- `orbis-history` is small (one repository's short history) and is the best case for deduplication; a larger multi-release codebase would be a fairer test but needs a download.
- With a dictionary, the first 10% of each corpus is stored first, the dictionary is trained on those pieces (about 1/50 of their size, 1 to 64 KiB), and the rest is stored with it. Its bytes are in the file size.
- `python-stdlib` and `precompressed` depend on the Python version running the suite.
